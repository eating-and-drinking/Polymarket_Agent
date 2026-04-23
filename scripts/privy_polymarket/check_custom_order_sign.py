from __future__ import annotations

import json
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
from py_clob_client.clob_types import OrderArgs, PartialCreateOrderOptions, CreateOrderOptions
from py_clob_client.order_builder.builder import OrderBuilder as ClobOrderBuilder, ROUNDING_CONFIG
from py_order_utils.builders.order_builder import OrderBuilder as UtilsOrderBuilder
from py_order_utils.model.order import OrderData

from scripts.privy_polymarket.adapter import PrivyRemoteSignerAdapter
from scripts.privy_polymarket.common import get_config, info, require, section, success, warn

_transport_proxy = HTTPS_PROXY_VALUE or HTTP_PROXY_VALUE or None
clob_helpers._http_client = httpx.Client(http2=False, proxy=_transport_proxy, timeout=20.0, trust_env=False)


def build_client() -> ClobClient:
    cfg = get_config()
    signer = PrivyRemoteSignerAdapter(
        wallet_id=require(cfg.privy_wallet_id, 'PRIVY_WALLET_ID'),
        wallet_address=require(cfg.privy_wallet_address, 'PRIVY_WALLET_ADDRESS'),
    )
    client = ClobClient(
        host=cfg.polymarket_clob_url.rstrip('/'),
        chain_id=int(os.getenv('POLYGON_CHAIN_ID', '137')),
        signature_type=int(cfg.polymarket_signature_type),
        funder=require(cfg.polymarket_funder_address, 'POLYMARKET_FUNDER_ADDRESS'),
    )
    client.signer = signer
    client.mode = client._get_client_mode()
    client.builder = ClobOrderBuilder(signer, sig_type=int(cfg.polymarket_signature_type), funder=require(cfg.polymarket_funder_address, 'POLYMARKET_FUNDER_ADDRESS'))
    return client


def build_signed_order(client: ClobClient, order_args: OrderArgs):
    tick_size = client.get_tick_size(order_args.token_id)
    neg_risk = client.get_neg_risk(order_args.token_id)
    fee_rate_bps = client.get_fee_rate_bps(order_args.token_id)
    order_args.fee_rate_bps = fee_rate_bps

    side, maker_amount, taker_amount = client.builder.get_order_amounts(
        order_args.side,
        order_args.size,
        order_args.price,
        ROUNDING_CONFIG[tick_size],
    )

    data = OrderData(
        maker=client.builder.funder,
        taker=order_args.taker,
        tokenId=order_args.token_id,
        makerAmount=str(maker_amount),
        takerAmount=str(taker_amount),
        side=side,
        feeRateBps=str(order_args.fee_rate_bps),
        nonce=str(order_args.nonce),
        signer=client.signer.address(),
        expiration=str(order_args.expiration),
        signatureType=int(client.builder.sig_type),
    )

    contract_config = client.get_exchange_address(neg_risk)
    utils_builder = UtilsOrderBuilder(contract_config, client.signer.get_chain_id(), client.signer)
    signed = utils_builder.build_signed_order(data)
    return signed, tick_size, neg_risk, fee_rate_bps


def main() -> None:
    cfg = get_config()
    section('步骤 12：验证自定义订单签名链')

    token_id = require(cfg.polymarket_token_id, 'POLYMARKET_TOKEN_ID')
    client = build_client()

    # 先确保 L2 credentials 可用
    creds = client.create_or_derive_api_creds()
    client.set_api_creds(creds)
    client.mode = client._get_client_mode()

    market_price = float(os.getenv('ORDER_PRICE', '0.07'))
    order_size = float(os.getenv('ORDER_SIZE', '10'))
    order_side = os.getenv('ORDER_SIDE', 'BUY')

    order_args = OrderArgs(
        token_id=token_id,
        price=market_price,
        size=order_size,
        side=order_side,
    )

    signed, tick_size, neg_risk, fee_rate_bps = build_signed_order(client, order_args)
    info('tick_size', tick_size)
    info('neg_risk', neg_risk)
    info('fee_rate_bps', fee_rate_bps)
    info('signed_order_preview', json.dumps(signed.dict(), ensure_ascii=False)[:1200])
    success('已成功生成自定义签名订单对象（未提交）')

    if os.getenv('EXECUTE_REAL_FIRST_ORDER', '') != '1':
        warn('当前未设置 EXECUTE_REAL_FIRST_ORDER=1，仅完成订单签名验证，不提交真实订单')
        return

    result = client.post_order(signed)
    info('post_order_result', result)

    order_id = None
    if isinstance(result, dict):
        order_id = result.get('orderID') or result.get('orderId') or result.get('id')
    info('order_id', order_id)

    if order_id:
        try:
            order_detail = client.get_order(order_id)
            info('order_detail', order_detail)
        except Exception as exc:
            warn(f'提交成功后查询订单详情失败: {exc}')

    success('真实 first order 已提交，请继续检查订单状态 / 成交状态')


if __name__ == '__main__':
    main()
