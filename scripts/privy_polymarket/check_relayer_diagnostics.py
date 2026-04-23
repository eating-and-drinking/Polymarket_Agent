from __future__ import annotations

import os
import time
from typing import Optional

import requests
from py_builder_signing_sdk.config import BuilderConfig
from py_builder_signing_sdk.sdk_types import BuilderApiKeyCreds

from scripts.privy_polymarket.adapter import PrivyRemoteSignerAdapter
from scripts.privy_polymarket.common import get_config, info, require, section, success, warn

TIMEOUT = 15


def _session(use_env: bool, proxies: Optional[dict[str, str]] = None) -> requests.Session:
    s = requests.Session()
    s.trust_env = use_env
    if proxies:
        s.proxies.update(proxies)
    return s


def _request(label: str, session: requests.Session, method: str, url: str, headers: dict | None = None) -> None:
    start = time.time()
    try:
        response = session.request(method=method, url=url, headers=headers, timeout=TIMEOUT)
        duration = round(time.time() - start, 3)
        info(f'{label}_status', response.status_code)
        info(f'{label}_duration_sec', duration)
        preview = response.text[:300].replace('\n', ' ')
        info(f'{label}_body_preview', preview)
    except requests.exceptions.ProxyError as exc:
        duration = round(time.time() - start, 3)
        warn(f'{label} 代理错误: {exc}')
        info(f'{label}_duration_sec', duration)
    except requests.exceptions.SSLError as exc:
        duration = round(time.time() - start, 3)
        warn(f'{label} TLS 错误: {exc}')
        info(f'{label}_duration_sec', duration)
    except requests.exceptions.ConnectionError as exc:
        duration = round(time.time() - start, 3)
        warn(f'{label} 连接错误: {exc}')
        info(f'{label}_duration_sec', duration)
    except requests.exceptions.Timeout as exc:
        duration = round(time.time() - start, 3)
        warn(f'{label} 超时: {exc}')
        info(f'{label}_duration_sec', duration)
    except Exception as exc:
        duration = round(time.time() - start, 3)
        warn(f'{label} 未知错误: {exc}')
        info(f'{label}_duration_sec', duration)


def main() -> None:
    cfg = get_config()
    section('步骤 6：Relayer 诊断')

    relayer = os.getenv('POLYMARKET_RELAYER_HOST', 'https://relayer-v2.polymarket.com').rstrip('/')
    wallet_id = require(cfg.privy_wallet_id, 'PRIVY_WALLET_ID')
    wallet_address = require(cfg.privy_wallet_address, 'PRIVY_WALLET_ADDRESS')
    builder_key = require(os.getenv('POLYMARKET_BUILDER_API_KEY', ''), 'POLYMARKET_BUILDER_API_KEY')
    builder_secret = require(os.getenv('POLYMARKET_BUILDER_API_SECRET', ''), 'POLYMARKET_BUILDER_API_SECRET')
    builder_passphrase = require(os.getenv('POLYMARKET_BUILDER_API_PASSPHRASE', ''), 'POLYMARKET_BUILDER_API_PASSPHRASE')

    signer = PrivyRemoteSignerAdapter(wallet_id=wallet_id, wallet_address=wallet_address)
    builder_config = BuilderConfig(
        local_builder_creds=BuilderApiKeyCreds(
            key=builder_key,
            secret=builder_secret,
            passphrase=builder_passphrase,
        )
    )
    safe_address = os.getenv('POLYMARKET_FUNDER_ADDRESS', '').strip() or signer.address()

    env_http = os.getenv('RELAYER_HTTP_PROXY', '').strip()
    env_https = os.getenv('RELAYER_HTTPS_PROXY', '').strip()
    explicit_proxies = None
    if env_http or env_https:
        explicit_proxies = {}
        if env_http:
            explicit_proxies['http'] = env_http
        if env_https:
            explicit_proxies['https'] = env_https

    headers_obj = builder_config.generate_builder_headers('GET', '/transactions', None)
    header_dict = headers_obj.to_dict() if headers_obj else None

    info('relayer_host', relayer)
    info('signer_address', signer.address())
    info('diagnostic_safe_address', safe_address)
    info('relayer_http_proxy', env_http or '(none)')
    info('relayer_https_proxy', env_https or '(none)')
    info('builder_headers_ready', bool(header_dict))
    if header_dict:
        info('builder_header_keys', list(header_dict.keys()))

    direct_session = _session(use_env=False)
    _request('direct_transactions', direct_session, 'GET', relayer + '/transactions')
    _request('direct_deployed', direct_session, 'GET', relayer + f'/deployed?address={safe_address}')

    if explicit_proxies:
        proxy_session = _session(use_env=False, proxies=explicit_proxies)
        _request('proxy_transactions', proxy_session, 'GET', relayer + '/transactions')
        _request('proxy_auth_transactions', proxy_session, 'GET', relayer + '/transactions', headers=header_dict)
        _request('proxy_deployed', proxy_session, 'GET', relayer + f'/deployed?address={safe_address}')
    else:
        warn('未设置 RELAYER_HTTP_PROXY / RELAYER_HTTPS_PROXY，跳过显式代理诊断')

    success('Relayer 诊断执行完成，请根据 direct/proxy 输出判断阻塞位置')


if __name__ == '__main__':
    main()
