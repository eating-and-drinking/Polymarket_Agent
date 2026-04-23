from __future__ import annotations

from web3 import Web3

from scripts.privy_polymarket.common import get_config, info, require, section, success, warn

ERC20_ABI = [
    {
        'constant': True,
        'inputs': [{'name': '_owner', 'type': 'address'}],
        'name': 'balanceOf',
        'outputs': [{'name': 'balance', 'type': 'uint256'}],
        'type': 'function',
    },
    {
        'constant': True,
        'inputs': [
            {'name': '_owner', 'type': 'address'},
            {'name': '_spender', 'type': 'address'},
        ],
        'name': 'allowance',
        'outputs': [{'name': 'remaining', 'type': 'uint256'}],
        'type': 'function',
    },
    {
        'constant': True,
        'inputs': [],
        'name': 'decimals',
        'outputs': [{'name': '', 'type': 'uint8'}],
        'type': 'function',
    },
]


def main() -> None:
    cfg = get_config()
    section('步骤 4：验证 funder 余额与 allowance 前置条件')

    rpc_url = require(cfg.polygon_rpc_url, 'POLYGON_RPC_URL')
    funder = require(cfg.polymarket_funder_address, 'POLYMARKET_FUNDER_ADDRESS')
    collateral = require(cfg.polymarket_collateral_address, 'POLYMARKET_COLLATERAL_ADDRESS')

    w3 = Web3(Web3.HTTPProvider(rpc_url))
    if not w3.is_connected():
        raise SystemExit('[FAIL] Polygon RPC 无法连接')

    token = w3.eth.contract(address=Web3.to_checksum_address(collateral), abi=ERC20_ABI)
    decimals = token.functions.decimals().call()
    balance = token.functions.balanceOf(Web3.to_checksum_address(funder)).call()
    human_balance = balance / (10 ** decimals)

    info('funder_address', funder)
    info('collateral_address', collateral)
    info('usdc_e_balance', human_balance)

    if cfg.polymarket_allowance_spender:
        spender = Web3.to_checksum_address(cfg.polymarket_allowance_spender)
        allowance = token.functions.allowance(Web3.to_checksum_address(funder), spender).call()
        human_allowance = allowance / (10 ** decimals)
        info('allowance_spender', cfg.polymarket_allowance_spender)
        info('allowance', human_allowance)
        success('allowance 查询成功')
    else:
        warn('未配置 POLYMARKET_ALLOWANCE_SPENDER，跳过 allowance 查询，仅验证余额')

    success('余额 / allowance 前置条件校验完成')


if __name__ == '__main__':
    main()
