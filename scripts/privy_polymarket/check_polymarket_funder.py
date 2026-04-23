from __future__ import annotations

from scripts.privy_polymarket.common import get_config, info, require, section, success, warn


def main() -> None:
    cfg = get_config()
    section('步骤 2：验证 Polymarket funder / proxy wallet 配置')

    funder = require(cfg.polymarket_funder_address, 'POLYMARKET_FUNDER_ADDRESS').lower()
    info('funder_address', funder)
    info('signature_type', cfg.polymarket_signature_type)

    if cfg.polymarket_signature_type != '2':
        warn('当前 signature type 不是 2；对 Privy embedded wallet 场景通常应为 2 (GNOSIS_SAFE)')
    else:
        success('signature type 已设置为 2')

    if cfg.privy_wallet_address and cfg.privy_wallet_address.lower() == funder:
        warn('funder 地址与 signer 地址相同；需要进一步确认该地址是否真的是 Polymarket proxy / funder wallet')
    else:
        success('funder 地址已独立提供')

    success('Polymarket funder / proxy wallet 配置校验完成')


if __name__ == '__main__':
    main()
