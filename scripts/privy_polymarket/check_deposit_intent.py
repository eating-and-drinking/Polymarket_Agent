from __future__ import annotations

import asyncio

import httpx

from scripts.privy_polymarket.common import get_config, info, require, section, success


async def main() -> None:
    cfg = get_config()
    section('步骤 3：验证 Polymarket 充值入口生成')

    funder = require(cfg.polymarket_funder_address, 'POLYMARKET_FUNDER_ADDRESS')
    url = cfg.polymarket_bridge_url.rstrip('/') + '/deposit'
    info('bridge_url', url)
    info('target_funder', funder)

    async with httpx.AsyncClient(timeout=20.0) as client:
        response = await client.post(url, json={'address': funder})
        response.raise_for_status()
        data = response.json()

    info('response_keys', list(data.keys()) if isinstance(data, dict) else type(data).__name__)
    if isinstance(data, dict):
        info('deposit_evm', data.get('evm'))
        info('deposit_svm', data.get('svm'))
        info('deposit_btc', data.get('btc'))

    success('Bridge deposit intent 生成成功')


if __name__ == '__main__':
    asyncio.run(main())
