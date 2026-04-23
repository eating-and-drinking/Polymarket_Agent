from __future__ import annotations

import os

from py_builder_relayer_client.client import RelayClient
from py_builder_signing_sdk.config import BuilderConfig
from py_builder_signing_sdk.sdk_types import BuilderApiKeyCreds

from scripts.privy_polymarket.adapter import PrivyRemoteSignerAdapter
from scripts.privy_polymarket.common import get_config, info, require, section, success, warn


def main() -> None:
    cfg = get_config()
    section('步骤 5：验证官方 SDK 是否支持 Privy 远程 signer 适配')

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

    signer = PrivyRemoteSignerAdapter(wallet_id=wallet_id, wallet_address=wallet_address)
    client.signer = signer

    expected_safe = client.get_expected_safe()
    info('wallet_id', wallet_id)
    info('signer_address', wallet_address)
    info('derived_safe_address', expected_safe)

    sample_sig = signer.sign_eip712_struct_hash('0x' + '11' * 32)
    info('sample_signature_prefix', sample_sig[:18] + '...')
    success('Privy 远程 signer 已能完成 EIP-191 前缀后的 struct hash 签名')

    headers = client._generate_builder_headers('POST', '/submit', {'hello': 'world'})
    info('builder_headers_generated', bool(headers))
    if headers:
        info('builder_header_keys', list(headers.keys()))
        success('Builder headers 已成功生成')

    warn('当前已证明：Privy signer 可以适配官方 Relayer SDK 的 signer 结构')
    warn('下一步即可进入真实 Safe deploy 验证')
    success('Privy signer 适配验证完成')


if __name__ == '__main__':
    main()
