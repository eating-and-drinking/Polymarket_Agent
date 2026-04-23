from __future__ import annotations

import os

from py_builder_relayer_client.client import RelayClient
from py_builder_signing_sdk.config import BuilderConfig
from py_builder_signing_sdk.sdk_types import BuilderApiKeyCreds

from scripts.privy_polymarket.adapter import PrivyRemoteSignerAdapter
from scripts.privy_polymarket.common import get_config, info, require, section, success, warn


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


def build_client() -> tuple[RelayClient, str]:
    cfg = get_config()
    wallet_id = require(cfg.privy_wallet_id, 'PRIVY_WALLET_ID')
    wallet_address = require(cfg.privy_wallet_address, 'PRIVY_WALLET_ADDRESS')
    builder_key = require(os.getenv('POLYMARKET_BUILDER_API_KEY', ''), 'POLYMARKET_BUILDER_API_KEY')
    builder_secret = require(os.getenv('POLYMARKET_BUILDER_API_SECRET', ''), 'POLYMARKET_BUILDER_API_SECRET')
    builder_passphrase = require(os.getenv('POLYMARKET_BUILDER_API_PASSPHRASE', ''), 'POLYMARKET_BUILDER_API_PASSPHRASE')

    builder_config = BuilderConfig(
        local_builder_creds=BuilderApiKeyCreds(
            key=builder_key,
            secret=builder_secret,
            passphrase=builder_passphrase,
        )
    )
    client = RelayClient(
        relayer_url=os.getenv('POLYMARKET_RELAYER_HOST', 'https://relayer-v2.polymarket.com'),
        chain_id=int(os.getenv('POLYGON_CHAIN_ID', '137')),
        builder_config=builder_config,
    )
    client.signer = PrivyRemoteSignerAdapter(wallet_id=wallet_id, wallet_address=wallet_address)
    return client, client.get_expected_safe()


def main() -> None:
    section('步骤 7：真实 Safe deploy 验证')
    _apply_relayer_proxy_env()
    execute = os.getenv('EXECUTE_SAFE_DEPLOY', '') == '1'

    client, expected_safe = build_client()
    info('expected_safe_address', expected_safe)
    deployed = client.get_deployed(expected_safe)
    info('safe_already_deployed', deployed)

    if deployed:
        success('Safe 已经部署，无需再次 deploy')
        return

    if not execute:
        warn('当前未设置 EXECUTE_SAFE_DEPLOY=1，脚本只检查 deploy 前状态，不发起真实部署')
        warn('真实部署会调用 Polymarket Relayer，可能消耗 Builder 配额并创建链上/Relayer 记录')
        success('真实 Safe deploy 前状态检查完成')
        return

    warn('即将发起真实 Safe deploy，这会产生外部副作用')
    result = client.deploy()
    info('transaction_id', result.transaction_id)
    info('transaction_hash', result.transaction_hash)

    wait_result = result.wait()
    info('wait_result', wait_result)
    success('真实 Safe deploy 调用已完成，请结合 relayer 状态与链上结果进一步确认')


if __name__ == '__main__':
    main()
