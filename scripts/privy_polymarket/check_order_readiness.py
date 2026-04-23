from __future__ import annotations

import os


def _apply_clob_proxy_env() -> None:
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


_apply_clob_proxy_env()

from py_clob_client.client import ClobClient
from py_clob_client.clob_types import OrderArgs
from py_clob_client.order_builder.builder import OrderBuilder

from scripts.privy_polymarket.adapter import PrivyRemoteSignerAdapter
from scripts.privy_polymarket.common import get_config, info, section, success, warn


def main() -> None:
    cfg = get_config()
    section('步骤 9：验证 first-order readiness')

    info('wallet_id_configured', bool(cfg.privy_wallet_id))
    info('wallet_address_configured', bool(cfg.privy_wallet_address))
    info('funder_configured', bool(cfg.polymarket_funder_address))
    info('market_id_configured', bool(cfg.polymarket_market_id))
    info('token_id_configured', bool(cfg.polymarket_token_id))

    if not (cfg.privy_wallet_id and cfg.privy_wallet_address and cfg.polymarket_funder_address):
        warn('缺少 signer 或 funder 基础配置，无法进入 first-order readiness')
        return

    host = cfg.polymarket_clob_url.rstrip('/')
    signer = PrivyRemoteSignerAdapter(wallet_id=cfg.privy_wallet_id, wallet_address=cfg.privy_wallet_address)
    client = ClobClient(
        host=host,
        chain_id=int(os.getenv('POLYGON_CHAIN_ID', '137')),
        signature_type=int(cfg.polymarket_signature_type),
        funder=cfg.polymarket_funder_address,
    )
    client.signer = signer
    client.builder = OrderBuilder(signer, sig_type=int(cfg.polymarket_signature_type), funder=cfg.polymarket_funder_address)

    if not cfg.polymarket_token_id:
        warn('未配置 POLYMARKET_TOKEN_ID，跳过本地订单对象生成，仅完成 readiness 检查')
        success('first-order readiness 基础条件已完成')
        return

    try:
        order_args = OrderArgs(
            token_id=cfg.polymarket_token_id,
            price=0.1,
            size=1.0,
            side='BUY',
        )
        order = client.create_order(order_args)
        info('order_type', type(order).__name__)
        info('order_preview', str(order)[:300])
        success('已成功生成本地订单对象（未提交）')
    except Exception as exc:
        warn(f'本地订单对象生成失败: {exc}')
        warn('这通常意味着还缺 token、市场、tick_size 或其他订单上下文')
        return

    success('first-order readiness 验证完成')


if __name__ == '__main__':
    main()
