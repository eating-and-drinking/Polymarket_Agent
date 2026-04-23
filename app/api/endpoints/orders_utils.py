"""
订单处理工具函数
"""

from typing import Dict, Tuple


def parse_fills_from_response(result: Dict) -> Tuple[float, str, float]:
    """从币安API响应中解析订单信息"""
    fills = result.get("fills", [])

    if not fills:
        # 对于未立即成交的订单（如限价单），可能没有 fills
        commission = result.get("commission", 0.0)
        commission_asset = result.get("commissionAsset")
        avg_price = result.get("avgPrice")

        return (float(commission) if commission else 0.0, commission_asset, float(avg_price) if avg_price else None)

    total_commission = 0.0
    commission_asset = None
    total_qty = 0.0
    weighted_price_sum = 0.0

    for fill in fills:
        fill_commission = float(fill.get("commission", 0))
        total_commission += fill_commission

        if commission_asset is None and fill.get("commissionAsset"):
            commission_asset = fill["commissionAsset"]

        fill_price = float(fill.get("price", 0))
        fill_qty = float(fill.get("qty", 0))
        total_qty += fill_qty
        weighted_price_sum += fill_price * fill_qty

    avg_price = None
    if total_qty > 0:
        avg_price = weighted_price_sum / total_qty

    api_avg_price = result.get("avgPrice")
    if api_avg_price:
        avg_price = float(api_avg_price)

    return (total_commission, commission_asset, avg_price)


def extract_order_info_from_response(result: Dict) -> Dict:
    """从币安API响应中提取完整的订单信息"""
    commission, commission_asset, fills_avg_price = parse_fills_from_response(result)

    is_algo_order = "algoId" in result

    binance_order_id = str(result.get("orderId") or result.get("algoId") or "")

    if is_algo_order:
        status = result.get("algoStatus", "NEW")
    else:
        status = result.get("status", "NEW")

    executed_qty = float(result.get("executedQty", 0))

    avg_price = fills_avg_price
    if avg_price is None and result.get("avgPrice"):
        avg_price = float(result.get("avgPrice"))

    realized_pnl = None
    if "realizedPnl" in result and result["realizedPnl"] is not None:
        realized_pnl = float(result["realizedPnl"])

    order_type = result.get("orderType") or result.get("type") or result.get("origType")

    trigger_price = result.get("triggerPrice") or result.get("stopPrice")
    if trigger_price:
        trigger_price = float(trigger_price)

    return {
        "binance_order_id": binance_order_id,
        "status": status,
        "executed_qty": executed_qty,
        "avg_price": avg_price,
        "commission": commission,
        "commission_asset": commission_asset,
        "realized_pnl": realized_pnl,
        "is_algo_order": is_algo_order,
        "order_type": order_type,
        "trigger_price": trigger_price,
    }


def should_query_order_status(order_type: str, result: Dict) -> bool:
    """判断是否需要额外查询订单状态"""
    if order_type != "MARKET":
        return False

    status = result.get("status")
    avg_price = result.get("avgPrice")
    executed_qty = result.get("executedQty", 0)
    fills = result.get("fills", [])

    if fills and status == "FILLED":
        return False

    if status == "FILLED" and avg_price is not None and float(executed_qty) > 0:
        return False

    return True
