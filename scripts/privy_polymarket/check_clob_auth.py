from __future__ import annotations

import os


def _apply_clob_proxy_env() -> tuple[str, str]:
    http_proxy = os.getenv('CLOB_HTTP_PROXY', '').strip() or os.getenv('RELAYER_HTTP_PROXY', '').strip()
    https_proxy = os.getenv('CLOB_HTTPS_PROXY', '').strip() or os.getenv('RELAYER_HTTPS_PROXY', '').strip()
    if http_proxy:
        os.environ['HTTP_PROXY'] = http_proxy
        os.environ['http_proxy'] = http_proxy
    if https_proxy:
        os.environ['HTTPS_PROXY'] = https_proxy
        os.environ['https_proxy'] = https_proxy
    os.environ.pop('ALL_PROXY', None)
    os.environ.pop('all_proxy', None)
    return http_proxy, https_proxy


HTTP_PROXY_VALUE, HTTPS_PROXY_VALUE = _apply_clob_proxy_env()

import httpx
import py_clob_client.http_helpers.helpers as clob_helpers
from py_clob_client.client import ClobClient
from py_clob_client.clob_types import AssetType, BalanceAllowanceParams

from scripts.privy_polymarket.adapter import PrivyRemoteSignerAdapter
from scripts.privy_polymarket.common import get_config, info, require, section, success


# 用更稳的 HTTP/1.1 + 显式代理配置替换 SDK 默认的 http2 client，避免当前代理链路下 TLS 握手超时。
_transport_proxy = HTTPS_PROXY_VALUE or HTTP_PROXY_VALUE or None
clob_helpers._http_client = httpx.Client(http2=False, proxy=_transport_proxy, timeout=20.0, trust_env=False)


def main() -> None:
    cfg = get_config()
    section('步骤 8：验证 CLOB 认证与余额/allowance 查询')

    wallet_id = require(cfg.privy_wallet_id, 'PRIVY_WALLET_ID')
    wallet_address = require(cfg.privy_wallet_address, 'PRIVY_WALLET_ADDRESS')
    funder = require(cfg.polymarket_funder_address, 'POLYMARKET_FUNDER_ADDRESS')
    host = cfg.polymarket_clob_url.rstrip('/')

    signer = PrivyRemoteSignerAdapter(wallet_id=wallet_id, wallet_address=wallet_address)
    client = ClobClient(
        host=host,
        chain_id=int(os.getenv('POLYGON_CHAIN_ID', '137')),
        signature_type=int(cfg.polymarket_signature_type),
        funder=funder,
    )
    client.signer = signer
    client.mode = client._get_client_mode()

    info('clob_host', host)
    info('signer_address', wallet_address)
    info('funder_address', funder)
    info('sdk_http_proxy', _transport_proxy or '(none)')

    ok = client.get_ok()
    info('clob_ok', ok)
    server_time = client.get_server_time()
    info('clob_server_time', server_time)

    creds = client.create_or_derive_api_creds()
    info('api_key_prefix', creds.api_key[:12] + '...')
    info('api_passphrase_prefix', creds.api_passphrase[:8] + '...')
    success('CLOB API credentials 已成功创建或派生')

    client.set_api_creds(creds)

    params = BalanceAllowanceParams(
        asset_type=AssetType.COLLATERAL,
        signature_type=int(cfg.polymarket_signature_type),
    )
    balance_allowance = client.get_balance_allowance(params)
    info('balance_allowance', balance_allowance)
    success('CLOB 余额 / allowance 查询成功')


if __name__ == '__main__':
    main()
