from __future__ import annotations

import os
from urllib.parse import quote

from scripts.privy_polymarket.common import get_config, info, require, section, success, warn


def main() -> None:
    cfg = get_config()
    section('步骤 2：发现 / 确认 Polymarket funder / proxy wallet')

    signer = require(cfg.privy_wallet_address, 'PRIVY_WALLET_ADDRESS').lower()
    funder = cfg.polymarket_funder_address.lower() if cfg.polymarket_funder_address else ''

    info('signer_address', signer)
    info('signature_type', cfg.polymarket_signature_type)

    if funder:
        info('configured_funder', funder)
        if funder == signer:
            warn('当前 funder 与 signer 相同，请确认该地址是否真的是 Polymarket proxy / funder wallet')
        else:
            success('已配置独立的 funder / proxy wallet 地址')
        return

    warn('当前未配置 POLYMARKET_FUNDER_ADDRESS')
    warn('这通常意味着还没有完成 Polymarket 账户初始化，或 Kelly 尚未记录 proxy wallet 地址')

    info('建议动作_1', '使用该 signer 登录一次 Polymarket.com，观察是否自动生成 proxy wallet')
    info('建议动作_2', '检查后端或前端是否已有 Polymarket account / profile / funder address 的记录')
    info('建议动作_3', '如果产品要求无外部前台依赖，再验证 builder / relayer 路线是否能代表用户部署 proxy wallet')

    suggested_url = f'https://polymarket.com/'
    info('手动验证入口', suggested_url)
    info('签名钱包地址', signer)

    if cfg.polymarket_signature_type != '2':
        warn('对 Privy embedded wallet 场景，建议使用 signature type = 2 (GNOSIS_SAFE)')
    else:
        success('signature type 已设置为 2，符合 embedded wallet 常见接入模式')

    success('funder / proxy wallet 发现步骤已完成，当前需要先拿到或初始化 funder 地址')


if __name__ == '__main__':
    main()
