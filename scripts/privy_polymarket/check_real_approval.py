from __future__ import annotations

import os
import requests
from eth_utils import to_checksum_address
from py_builder_relayer_client.client import RelayClient
from py_builder_relayer_client.models import OperationType, SafeTransaction
from py_builder_signing_sdk.config import BuilderConfig
from py_builder_signing_sdk.sdk_types import BuilderApiKeyCreds

from scripts.privy_polymarket.adapter import PrivyRemoteSignerAdapter
from scripts.privy_polymarket.common import get_config, info, require, section, success, warn

MAX_UINT256 = 2**256 - 1
APPROVE_SELECTOR = '095ea7b3'




def _patch_relayer_requests() -> None:
    import py_builder_relayer_client.http_helpers.helpers as relayer_helpers

    http_proxy = os.getenv('RELAYER_HTTP_PROXY', '').strip()
    https_proxy = os.getenv('RELAYER_HTTPS_PROXY', '').strip()
    proxies = {}
    if http_proxy:
        proxies['http'] = http_proxy
    if https_proxy:
        proxies['https'] = https_proxy

    def _request(endpoint: str, method: str, headers=None, data=None):
        try:
            resp = requests.request(
                method=method,
                url=endpoint,
                headers=headers,
                json=data if data else None,
                proxies=proxies or None,
                timeout=20,
            )
            if resp.status_code != 200:
                raise relayer_helpers.RelayerApiException(resp)
            try:
                return resp.json()
            except requests.JSONDecodeError:
                return resp.text
        except requests.RequestException:
            raise relayer_helpers.RelayerApiException(error_msg='Request exception!')

    relayer_helpers.request = _request

def _apply_relayer_proxy_env() -> None:
    http_proxy = os.getenv('RELAYER_HTTP_PROXY', '').strip()
    https_proxy = os.getenv('RELAYER_HTTPS_PROXY', '').strip()
    if http_proxy:
        os.environ['HTTP_PROXY'] = http_proxy
        os.environ['http_proxy'] = http_proxy
    if https_proxy:
        os.environ['HTTPS_PROXY'] = https_proxy
        os.environ['https_proxy'] = https_proxy
    os.environ.pop('ALL_PROXY', None)
    os.environ.pop('all_proxy', None)


def _encode_approve(spender: str, amount: int) -> str:
    spender_hex = spender.lower().replace('0x', '').rjust(64, '0')
    amount_hex = hex(amount)[2:].rjust(64, '0')
    return '0x' + APPROVE_SELECTOR + spender_hex + amount_hex


def build_client() -> RelayClient:
    cfg = get_config()
    builder_config = BuilderConfig(
        local_builder_creds=BuilderApiKeyCreds(
            key=require(os.getenv('POLYMARKET_BUILDER_API_KEY', ''), 'POLYMARKET_BUILDER_API_KEY'),
            secret=require(os.getenv('POLYMARKET_BUILDER_API_SECRET', ''), 'POLYMARKET_BUILDER_API_SECRET'),
            passphrase=require(os.getenv('POLYMARKET_BUILDER_API_PASSPHRASE', ''), 'POLYMARKET_BUILDER_API_PASSPHRASE'),
        )
    )
    client = RelayClient(
        relayer_url=os.getenv('POLYMARKET_RELAYER_HOST', 'https://relayer-v2.polymarket.com'),
        chain_id=int(os.getenv('POLYGON_CHAIN_ID', '137')),
        builder_config=builder_config,
    )
    client.signer = PrivyRemoteSignerAdapter(
        wallet_id=require(cfg.privy_wallet_id, 'PRIVY_WALLET_ID'),
        wallet_address=require(cfg.privy_wallet_address, 'PRIVY_WALLET_ADDRESS'),
    )
    return client


def main() -> None:
    _apply_relayer_proxy_env()
    _patch_relayer_requests()
    cfg = get_config()
    section('步骤 11：真实 approval 交易验证')

    funder = require(cfg.polymarket_funder_address, 'POLYMARKET_FUNDER_ADDRESS')
    collateral = require(cfg.polymarket_collateral_address, 'POLYMARKET_COLLATERAL_ADDRESS')
    spender = os.getenv('ORDER_ALLOWANCE_SPENDER', '').strip() or require(cfg.polymarket_allowance_spender, 'POLYMARKET_ALLOWANCE_SPENDER')

    client = build_client()
    expected_safe = client.get_expected_safe()
    deployed = client.get_deployed(expected_safe)
    info('expected_safe', expected_safe)
    info('safe_deployed', deployed)
    info('funder_address', funder)
    info('collateral_address', collateral)
    info('spender', spender)

    if expected_safe.lower() != funder.lower():
        warn('当前 funder 与 signer 推导的 safe 地址不一致，请确认是否仍要继续 approval')

    if not deployed:
        raise SystemExit('[FAIL] Safe 尚未部署，不能继续 approval')

    execute = os.getenv('EXECUTE_REAL_APPROVAL', '') == '1'
    tx = SafeTransaction(
        to=to_checksum_address(collateral),
        operation=OperationType.Call,
        data=_encode_approve(to_checksum_address(spender), MAX_UINT256),
        value='0',
    )
    info('approve_data_prefix', tx.data[:18] + '...')

    if not execute:
        warn('当前未设置 EXECUTE_REAL_APPROVAL=1，只完成 approval 交易构造检查，不执行真实交易')
        success('真实 approval 前状态检查完成')
        return

    warn('即将发起真实 approval 交易，这会产生真实外部副作用')
    result = client.execute([tx], metadata='kelly-approval')
    info('transaction_id', result.transaction_id)
    info('transaction_hash', result.transaction_hash)
    wait_result = result.wait()
    info('wait_result', wait_result)
    success('真实 approval 交易已执行，请继续重新检查 allowance')


if __name__ == '__main__':
    main()
