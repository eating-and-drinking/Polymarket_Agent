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
from scripts.privy_polymarket.common import get_config, info, require, section, success, warn

_transport_proxy = HTTPS_PROXY_VALUE or HTTP_PROXY_VALUE or None
clob_helpers._http_client = httpx.Client(http2=False, proxy=_transport_proxy, timeout=20.0, trust_env=False)


def build_client() -> ClobClient:
    cfg = get_config()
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
    return client


def main() -> None:
    cfg = get_config()
    section('步骤 10：验证 approval / allowance 更新')

    client = build_client()
    creds = client.create_or_derive_api_creds()
    client.set_api_creds(creds)
    client.mode = client._get_client_mode()

    params = BalanceAllowanceParams(
        asset_type=AssetType.COLLATERAL,
        signature_type=int(cfg.polymarket_signature_type),
    )

    before = client.get_balance_allowance(params)
    info('before_balance_allowance', before)

    balance = before.get('balance') if isinstance(before, dict) else None
    allowances = before.get('allowances') if isinstance(before, dict) else None
    if balance in (None, '0', 0):
        warn('当前 funder 余额不足或未到账，不建议继续 approval')
        return

    if isinstance(allowances, dict) and any(v not in ('0', 0, None) for v in allowances.values()):
        success('当前 allowance 已经存在，无需再次 approval')
        return

    warn('即将发起真实 approval / allowance 更新，这会产生真实外部副作用')
    updated = client.update_balance_allowance(params)
    info('update_balance_allowance_result', updated)

    after = client.get_balance_allowance(params)
    info('after_balance_allowance', after)
    success('approval / allowance 更新流程已执行，请根据 after_balance_allowance 判断是否已可下单')


if __name__ == '__main__':
    main()
