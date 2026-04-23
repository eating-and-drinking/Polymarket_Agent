from __future__ import annotations

import asyncio

from app.services.privy.wallet_service import PrivyWalletService

from scripts.privy_polymarket.common import get_config, info, require, section, success, warn


SAMPLE_TYPED_DATA = {
    'domain': {
        'name': 'Kelly Verification',
        'version': '1',
        'chainId': 137,
    },
    'types': {
        'EIP712Domain': [
            {'name': 'name', 'type': 'string'},
            {'name': 'version', 'type': 'string'},
            {'name': 'chainId', 'type': 'uint256'},
        ],
        'Verify': [
            {'name': 'message', 'type': 'string'},
        ],
    },
    'primary_type': 'Verify',
    'message': {
        'message': 'kelly privy verification',
    },
}


async def main() -> None:
    cfg = get_config()
    section('步骤 1：验证 Privy 钱包与签名能力')
    wallet_id = require(cfg.privy_wallet_id, 'PRIVY_WALLET_ID')

    service = PrivyWalletService()
    wallet = await service.get_wallet(wallet_id)
    address = str(wallet.get('address') or '').lower()

    info('wallet_id', wallet.get('id'))
    info('wallet_address', address)
    info('chain_type', wallet.get('chain_type'))
    info('wallet_type', wallet.get('wallet_client_type') or wallet.get('wallet_type'))

    if cfg.privy_wallet_address:
        expected = cfg.privy_wallet_address.lower()
        if expected != address:
            warn(f'返回地址与预期不一致: expected={expected} actual={address}')
        else:
            success('钱包地址与预期一致')

    if cfg.privy_authorization_private_key:
        signature = await service.sign_typed_data(wallet_id=wallet_id, typed_data=SAMPLE_TYPED_DATA)
        info('typed_data_signature_prefix', signature[:18] + '...')
        success('服务端 signTypedData 验证通过')
    else:
        warn('未配置 PRIVY_AUTHORIZATION_PRIVATE_KEY，跳过服务端 signTypedData 验证')

    success('Privy 钱包基础校验完成')


if __name__ == '__main__':
    asyncio.run(main())
