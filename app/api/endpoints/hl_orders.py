"""
Hyperliquid 交易 API

基于 Agent Key 签名的 Hyperliquid 链上交易接口（下单/撤单/持仓/余额/划转）。
写操作通过 HyperliquidOrderService 执行；读操作仍使用 CCXT 适配器。
"""

import re
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.api.endpoints.hyperliquid_auth import get_current_hl_user
from app.api.responses import ApiResponse
from app.core.database import get_async_db
from app.models.hyperliquid_models import (
    HLOrder,
    HLTrade,
    HLTransfer,
    HLUser,
    HLUserWallet,
)
from app.services.exchange.hyperliquid_adapter import HyperliquidAdapter
from app.services.hyperliquid.funding.agent_lifecycle_service import AgentLifecycleService
from app.services.hyperliquid.trading.order_service import HyperliquidOrderService, OrderResult
from app.utils.logger import setup_logger

logger = setup_logger(__name__)

MIN_NOTIONAL_PATTERN = re.compile(r"minimum value of \$(?P<min>\d+(?:\.\d+)?)", re.IGNORECASE)


def _build_order_error_response(error_text: str) -> tuple[int, str]:
    if not error_text:
        return 400, "下单失败: 未知错误"

    match = MIN_NOTIONAL_PATTERN.search(error_text)
    if match:
        min_value = match.group("min")
        return 422, f"下单失败: 下单名义价值不足，最小为 ${min_value}"

    if "Order has invalid size" in error_text:
        return 422, "下单失败: 订单数量不合法，请检查下单数量精度"

    if "杠杆倍数超出限制" in error_text or "杠杆倍数必须大于等于 1" in error_text:
        return 422, f"下单失败: {error_text}"

    if "PerpMaxPosition" in error_text:
        return 422, "下单失败: 当前杠杆下仓位超过该币种保证金档位限制"

    return 400, f"下单失败: {error_text}"
router = APIRouter()


# ==================== Pydantic 模型 ====================


class PlaceOrderRequest(BaseModel):
    """下单请求"""

    symbol: str = Field(..., description="交易对，如 'BTC'")
    side: str = Field(..., description="'BUY' (开多/平空) / 'SELL' (开空/平多)")
    order_type: str = Field(..., description="'market' / 'limit' / 'stop'")
    size: float = Field(..., gt=0, description="合约数量")
    price: Optional[float] = Field(None, description="价格（limit/stop 单需要）")
    reduce_only: bool = Field(False, description="是否只减仓（平仓专用）")
    leverage: Optional[int] = Field(None, ge=1, description="杠杆倍数；不传时保持账户当前杠杆")
    tp_price: Optional[float] = Field(None, description="止盈价格（如 70000）")
    sl_price: Optional[float] = Field(None, description="止损价格（如 60000）")


class OrderResponse(BaseModel):
    """订单响应"""

    order_id: str
    symbol: str
    side: str
    type: str
    size: float
    filled_size: float
    average_price: float
    status: str


class TransferRequest(BaseModel):
    """划转请求"""

    amount: float = Field(..., gt=0, description="划转数量")
    direction: str = Field(..., description="'to_perpetual' (现货→永续) / 'to_spot' (永续→现货)")


class TransferResponse(BaseModel):
    """划转响应"""

    code: int = 0
    message: str = "success"
    success: bool = True
    tx_hash: str
    amount: float


class PositionResponse(BaseModel):
    """持仓响应"""

    code: int = 0
    message: str = "success"
    success: bool = True
    symbol: str
    side: str  # LONG / SHORT
    size: float
    position_value: float  # 仓位价值 = size * mark_price
    entry_price: float
    mark_price: float
    unrealized_pnl: float
    liquidation_price: float
    margin: float
    funding_rate: float  # 当前资金费率
    tp_price: Optional[float]  # 止盈价格
    sl_price: Optional[float]  # 止损价格
    leverage: int


class BalanceResponse(BaseModel):
    """余额响应"""

    code: int = 0
    message: str = "success"
    success: bool = True
    total: float
    available: float
    locked: float
    positions_value: float


class OrderHistoryResponse(BaseModel):
    """委托历史响应"""

    code: int = 0
    message: str = "success"
    success: bool = True
    order_id: str
    symbol: str
    side: str
    type: str
    size: float
    price: Optional[float]
    filled_size: float
    average_price: Optional[float]
    status: str
    tp_price: Optional[float]
    sl_price: Optional[float]
    created_at: datetime


class TradeResponse(BaseModel):
    """成交历史响应"""

    code: int = 0
    message: str = "success"
    success: bool = True
    trade_id: str
    order_id: str
    symbol: str
    side: str
    size: float
    price: float
    fee: float
    tx_link: str
    created_at: datetime


class FundingHistoryResponse(BaseModel):
    """资金费率历史响应"""

    code: int = 0
    message: str = "success"
    success: bool = True
    time: datetime
    symbol: str
    funding_rate: float


class SpotPositionResponse(BaseModel):
    """现货持仓响应"""

    code: int = 0
    message: str = "success"
    success: bool = True
    asset: str
    total: float
    available: float


class TransferHistoryResponse(BaseModel):
    """划转历史响应"""

    code: int = 0
    message: str = "success"
    success: bool = True
    transfer_id: str
    direction: str
    amount: float
    status: str
    created_at: datetime


# ==================== 依赖 ====================


async def get_hyperliquid_adapter():
    """获取 Hyperliquid 适配器实例（读操作），请求结束后自动关闭连接。"""
    adapter = HyperliquidAdapter()
    try:
        yield adapter
    finally:
        await adapter.close()


async def get_verified_wallet(
    wallet_address: str = Query(..., description="钱包地址"),
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
) -> HLUserWallet:
    """验证钱包所有权（读操作依赖）

    分步校验:
    1. 钱包是否存在且属于当前用户
    2. 钱包是否为当前活跃钱包
    """
    result = await db.execute(
        select(HLUserWallet)
        .options(joinedload(HLUserWallet.auth_status))
        .where(
            HLUserWallet.wallet_address == wallet_address.lower(),
            HLUserWallet.user_id == current_user.id,
        )
    )
    wallet = result.scalar_one_or_none()
    if wallet is None:
        raise HTTPException(status_code=403, detail="钱包不存在或不属于当前用户")
    if not wallet.is_active:  # type: ignore
        raise HTTPException(status_code=403, detail="该钱包不是当前活跃钱包，请先切换")
    return wallet


async def get_verified_trading_wallet(
    wallet_address: str = Query(..., description="钱包地址"),
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
) -> HLUserWallet:
    """验证交易钱包（写操作依赖）

    分步校验，给出精确错误提示:
    1. 钱包是否存在且属于当前用户
    2. 钱包是否为当前活跃钱包
    3. Agent Key 是否就绪
    4. 授权是否完成
    5. Agent Key 是否未过期
    """
    # 1. 查询钱包（不限 is_active，以便给出精确错误）
    result = await db.execute(
        select(HLUserWallet)
        .options(joinedload(HLUserWallet.auth_status))
        .where(
            HLUserWallet.wallet_address == wallet_address.lower(),
            HLUserWallet.user_id == current_user.id,
        )
    )
    wallet = result.scalar_one_or_none()
    if wallet is None:
        raise HTTPException(status_code=403, detail="钱包不存在或不属于当前用户")

    # 2. 检查是否为当前活跃钱包
    if not wallet.is_active:  # type: ignore
        raise HTTPException(status_code=403, detail="该钱包不是当前活跃钱包，请先切换")

    # 3. 检查 agent key 就绪
    if not wallet.agent_address:  # type: ignore
        raise HTTPException(status_code=403, detail="钱包尚未配置 Agent 地址，请先完成钱包激活")
    if not wallet.agent_private_key_encrypted:  # type: ignore
        raise HTTPException(status_code=403, detail="钱包缺少 Agent 私钥，请先完成钱包激活")

    # 4. 检查授权状态
    auth_status = wallet.auth_status
    if not auth_status or not auth_status.all_authorized:
        raise HTTPException(status_code=403, detail="钱包授权未完成，请先完成全部授权步骤")

    # 5. 检查 agent key 是否过期
    lifecycle_status = AgentLifecycleService.get_status(wallet)
    if not lifecycle_status.can_trade:
        raise HTTPException(status_code=403, detail="Agent 密钥已过期，请重新激活钱包")

    return wallet


# ==================== API 端点 ====================


@router.get("/balance", response_model=ApiResponse)
async def get_balance(
    wallet_address: str = Query(..., description="钱包地址"),
    current_user: HLUser = Depends(get_current_hl_user),
    wallet: HLUserWallet = Depends(get_verified_wallet),
    adapter: HyperliquidAdapter = Depends(get_hyperliquid_adapter),
):
    """查询 Hyperliquid 账户余额"""
    try:
        balance = await adapter.get_balance(user_address=wallet_address)
        data = {
            "total": balance,
            "available": balance,
            "locked": 0.0,
            "positions_value": 0.0,
        }
        return ApiResponse(code=200, message="success", data=data)
    except Exception as e:
        logger.error(f"获取余额失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取余额失败: {str(e)}")


@router.get("/positions", response_model=ApiResponse)
async def get_positions(
    wallet_address: str = Query(..., description="钱包地址"),
    current_user: HLUser = Depends(get_current_hl_user),
    wallet: HLUserWallet = Depends(get_verified_wallet),
    adapter: HyperliquidAdapter = Depends(get_hyperliquid_adapter),
    db: AsyncSession = Depends(get_async_db),
):
    """查询所有持仓"""
    try:
        positions = await adapter.get_positions(user_address=wallet_address)
        result = []
        for pos in positions:
            symbol = pos.get("symbol", "")
            # 从 ccxt 格式 "BTC/USDC:USDC" 提取币种名 "BTC"，用于 DB 查询
            coin = symbol.split("/")[0] if "/" in symbol else symbol
            size = float(pos.get("size", 0))
            position_value = float(pos.get("position_value", 0) or 0)

            # 获取资金费率
            funding_rate = 0.0
            try:
                funding_rate = await adapter.get_funding_rate(symbol)
            except Exception:
                pass

            # 查询 TP/SL 价格（从最近的 OPEN 订单中获取）
            tp_price = None
            sl_price = None
            order_result = await db.execute(
                select(HLOrder)
                .where(
                    HLOrder.user_id == current_user.id,
                    HLOrder.wallet_address == wallet_address,
                    HLOrder.symbol == coin,
                    HLOrder.status == "open",
                )
                .order_by(HLOrder.created_at.desc())
                .limit(1)
            )
            last_order = order_result.scalar_one_or_none()
            if last_order:
                tp_price = float(last_order.tp_price) if last_order.tp_price else None
                sl_price = float(last_order.sl_price) if last_order.sl_price else None

            entry_price = float(pos.get("entry_price", 0) or 0)
            mark_price = position_value / size if size else 0.0

            result.append(
                {
                    "symbol": symbol,
                    "side": pos.get("side", "").upper(),
                    "size": size,
                    "position_value": position_value,
                    "entry_price": entry_price,
                    "mark_price": round(mark_price, 2),
                    "unrealized_pnl": float(pos.get("unrealized_pnl", 0) or 0),
                    "liquidation_price": float(pos.get("liquidation_price", 0) or 0),
                    "margin": float(pos.get("position_value", 0) or 0) / max(float(pos.get("leverage", 1)), 1),
                    "funding_rate": funding_rate,
                    "tp_price": tp_price,
                    "sl_price": sl_price,
                    "leverage": int(pos.get("leverage", 1)),
                }
            )
        return ApiResponse(code=200, message="success", data=result)
    except Exception as e:
        logger.error(f"获取持仓失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取持仓失败: {str(e)}")


@router.get("/positions/{symbol}", response_model=ApiResponse)
async def get_position(
    symbol: str,
    wallet_address: str = Query(..., description="钱包地址"),
    current_user: HLUser = Depends(get_current_hl_user),
    wallet: HLUserWallet = Depends(get_verified_wallet),
    adapter: HyperliquidAdapter = Depends(get_hyperliquid_adapter),
    db: AsyncSession = Depends(get_async_db),
):
    """查询单币种持仓"""
    try:
        position = await adapter.get_position(symbol=symbol, user_address=wallet_address)
        if not position:
            raise HTTPException(status_code=404, detail=f"无 {symbol} 持仓")

        size = float(position.get("size", 0))
        position_value = float(position.get("position_value", 0) or 0)
        entry_price = float(position.get("entry_price", 0) or 0)
        mark_price = position_value / size if size else 0.0

        # 获取资金费率
        funding_rate = 0.0
        try:
            funding_rate = await adapter.get_funding_rate(symbol)
        except Exception:
            pass

        # 查询 TP/SL 价格
        tp_price = None
        sl_price = None
        order_result = await db.execute(
            select(HLOrder)
            .where(
                HLOrder.user_id == current_user.id,
                HLOrder.wallet_address == wallet_address,
                HLOrder.symbol == symbol,
                HLOrder.status == "open",
            )
            .order_by(HLOrder.created_at.desc())
            .limit(1)
        )
        last_order = order_result.scalar_one_or_none()
        if last_order:
            tp_price = float(last_order.tp_price) if last_order.tp_price else None
            sl_price = float(last_order.sl_price) if last_order.sl_price else None

        leverage = float(position.get("leverage", 1))
        data = {
            "symbol": position.get("symbol", symbol),
            "side": position.get("side", "").upper(),
            "size": size,
            "position_value": position_value,
            "entry_price": entry_price,
            "mark_price": round(mark_price, 2),
            "unrealized_pnl": float(position.get("unrealized_pnl", 0) or 0),
            "liquidation_price": float(position.get("liquidation_price", 0) or 0),
            "margin": position_value / max(leverage, 1),
            "funding_rate": funding_rate,
            "tp_price": tp_price,
            "sl_price": sl_price,
            "leverage": int(leverage),
        }
        return ApiResponse(code=200, message="success", data=data)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取持仓失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取持仓失败: {str(e)}")


@router.get("/orders", response_model=ApiResponse)
async def get_orders(
    wallet_address: str = Query(..., description="钱包地址"),
    symbol: Optional[str] = Query(None, description="交易对过滤"),
    status: Optional[str] = Query(None, description="订单状态 'open' / 'closed' / 'all'"),
    current_user: HLUser = Depends(get_current_hl_user),
    wallet: HLUserWallet = Depends(get_verified_wallet),
    adapter: HyperliquidAdapter = Depends(get_hyperliquid_adapter),
    db: AsyncSession = Depends(get_async_db),
):
    """查询当前委托（未完成订单）"""
    try:
        orders = await adapter.get_open_orders(symbol=symbol, user_address=wallet_address)
        result = []

        for order in orders:
            order_id = str(order.get("id", ""))

            # 从 HLOrder 表查询 TP/SL 和 reduce_only 信息
            order_result = await db.execute(
                select(HLOrder).where(
                    HLOrder.user_id == current_user.id,
                    HLOrder.wallet_address == wallet_address,
                    HLOrder.order_id == order_id,
                )
            )
            hl_order = order_result.scalar_one_or_none()

            # 获取 trigger_price（stop 单的触发价格）
            trigger_price = None
            if order.get("type") == "stop" or order.get("type") == "stop-limit":
                trigger_price = float(order.get("triggerPrice", 0) or 0)

            result.append(
                {
                    "order_id": order_id,
                    "created_at": datetime.fromtimestamp(order.get("timestamp", 0) / 1000).isoformat()
                    if order.get("timestamp")
                    else None,
                    "type": order.get("type", ""),
                    "symbol": order.get("symbol", ""),
                    "side": order.get("side", ""),
                    "size": float(order.get("amount", 0)),
                    "filled_size": float(order.get("filled", 0)),
                    "price": float(order.get("price", 0) or 0) if order.get("price") else None,
                    "reduce_only": hl_order.reduce_only if hl_order else False,
                    "trigger_price": trigger_price,
                    "tp_price": float(hl_order.tp_price) if hl_order and hl_order.tp_price else None,
                    "sl_price": float(hl_order.sl_price) if hl_order and hl_order.sl_price else None,
                    "status": order.get("status", ""),
                }
            )
        return ApiResponse(code=200, message="success", data=result)
    except Exception as e:
        logger.error(f"获取订单失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取订单失败: {str(e)}")


@router.post("/orders", response_model=ApiResponse)
async def place_order(
    request: PlaceOrderRequest,
    wallet_address: str = Query(..., description="钱包地址"),
    current_user: HLUser = Depends(get_current_hl_user),
    wallet: HLUserWallet = Depends(get_verified_trading_wallet),
    db: AsyncSession = Depends(get_async_db),
):
    """下单

    使用 HyperliquidOrderService 通过 Agent Key 签名执行链上交易。
    支持市价单、限价单、止损单，以及止盈止损（tp_price/sl_price）。
    """
    try:
        # 在 DB commit 前提取所需属性，避免 expire 后触发同步懒加载 (greenlet_spawn)
        user_id = current_user.id
        wallet_addr = wallet.wallet_address

        service = HyperliquidOrderService()

        # 下单
        result: OrderResult = await service.place_order(
            wallet=wallet,
            coin=request.symbol,
            side=request.side.lower(),
            size=Decimal(str(request.size)),
            price=Decimal(str(request.price)) if request.price is not None else None,
            order_type=request.order_type,
            reduce_only=request.reduce_only,
            leverage=request.leverage,
            tp_price=Decimal(str(request.tp_price)) if request.tp_price is not None else None,
            sl_price=Decimal(str(request.sl_price)) if request.sl_price is not None else None,
        )

        # 检查下单结果
        if not result.success:
            status_code, message = _build_order_error_response(str(result.error))
            raise HTTPException(status_code=status_code, detail=message)

        # 映射 OrderResult -> HLOrder
        order_status = "closed" if result.status == "filled" else "open"
        stored_leverage = request.leverage if request.leverage is not None else 10
        hl_order = HLOrder(
            user_id=user_id,
            wallet_address=wallet_addr,
            order_id=str(result.order_id) if result.order_id else "",
            symbol=request.symbol,
            side=request.side,
            order_type=request.order_type,
            size=request.size,
            price=request.price,
            reduce_only=request.reduce_only,
            leverage=stored_leverage,
            filled_size=float(result.filled_size) if result.filled_size else 0,
            average_price=float(result.avg_price) if result.avg_price else None,
            tp_price=request.tp_price,
            sl_price=request.sl_price,
            status=order_status,
        )
        if result.tp_order_id:
            hl_order.tp_order_id = str(result.tp_order_id)
        if result.sl_order_id:
            hl_order.sl_order_id = str(result.sl_order_id)
        db.add(hl_order)
        await db.commit()

        # 如果订单成交，尝试获取成交记录
        if result.status == "filled" and result.order_id:
            try:
                api_client = service.api_client
                fills = await api_client.get_user_fills(wallet_addr, limit=20)  # type: ignore
                for fill in fills:
                    # 只处理当前订单的成交记录
                    if str(fill.get("oid", "")) != str(result.order_id):
                        continue
                    trade_id = str(fill.get("tid", ""))
                    if not trade_id:
                        continue
                    # 检查是否已存在
                    existing = await db.execute(select(HLTrade).where(HLTrade.trade_id == trade_id))
                    if not existing.scalar_one_or_none():
                        hl_trade = HLTrade(
                            user_id=user_id,
                            wallet_address=wallet_addr,
                            trade_id=trade_id,
                            order_id=str(fill.get("oid", "")),
                            symbol=fill.get("coin", ""),
                            side=fill.get("side", "").upper(),
                            size=float(fill.get("sz", 0)),
                            price=float(fill.get("px", 0)),
                            fee=float(fill.get("fee", 0)),
                            tx_hash=fill.get("hash"),
                            closed_pnl=float(fill.get("closedPnl", 0)) if fill.get("closedPnl") else None,
                            direction=fill.get("dir"),
                        )
                        db.add(hl_trade)
                await db.commit()
            except Exception as e:
                logger.warning(f"保存成交记录失败: {e}")

        data = {
            "order_id": str(result.order_id) if result.order_id else "",
            "symbol": request.symbol,
            "side": request.side,
            "type": request.order_type,
            "size": request.size,
            "filled_size": float(result.filled_size) if result.filled_size else 0,
            "average_price": float(result.avg_price) if result.avg_price else 0,
            "status": order_status,
        }
        return ApiResponse(code=200, message="success", data=data)
    except HTTPException:
        raise
    except ValueError as e:
        status_code, message = _build_order_error_response(str(e))
        raise HTTPException(status_code=status_code, detail=message)
    except Exception as e:
        error_text = str(e)
        if error_text.startswith("Hyperliquid Exchange Business Error:"):
            status_code, message = _build_order_error_response(error_text)
            raise HTTPException(status_code=status_code, detail=message)
        logger.error(f"下单失败: {e}")
        raise HTTPException(status_code=500, detail=f"下单失败: {error_text}")


@router.delete("/orders/{order_id}", response_model=ApiResponse)
async def cancel_order(
    order_id: str,
    wallet_address: str = Query(..., description="钱包地址"),
    symbol: str = Query(..., description="交易对"),
    current_user: HLUser = Depends(get_current_hl_user),
    wallet: HLUserWallet = Depends(get_verified_trading_wallet),
    db: AsyncSession = Depends(get_async_db),
):
    """取消订单

    使用 HyperliquidOrderService 通过 Agent Key 签名执行链上撤单。
    """
    try:
        service = HyperliquidOrderService()
        await service.cancel_order(wallet=wallet, coin=symbol, order_id=int(order_id))

        # 更新数据库中订单状态为 cancelled
        result = await db.execute(
            select(HLOrder).where(HLOrder.order_id == order_id, HLOrder.user_id == current_user.id)
        )
        hl_order = result.scalar_one_or_none()
        if hl_order:
            hl_order.status = "cancelled"
            await db.commit()

        return ApiResponse(code=200, message="success", data={"order_id": order_id})
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"撤单失败: {e}")
        raise HTTPException(status_code=500, detail=f"撤单失败: {str(e)}")


@router.post("/transfer", response_model=ApiResponse)
async def transfer(
    request: TransferRequest,
    wallet_address: str = Query(..., description="钱包地址"),
    current_user: HLUser = Depends(get_current_hl_user),
    wallet: HLUserWallet = Depends(get_verified_trading_wallet),
    db: AsyncSession = Depends(get_async_db),
):
    """USDC 划转（现货 ↔ 永续合约）

    使用 HyperliquidOrderService 通过 Privy 签名执行划转。
    """
    if request.direction not in ("to_perpetual", "to_spot"):
        raise HTTPException(status_code=400, detail="direction 必须是 'to_perpetual' 或 'to_spot'")

    try:
        service = HyperliquidOrderService()
        to_perp = request.direction == "to_perpetual"
        await service.transfer(
            wallet=wallet,
            amount=Decimal(str(request.amount)),
            to_perp=to_perp,
        )

        # 保存划转记录
        transfer_id = f"transfer_{uuid.uuid4().hex}"
        hl_transfer = HLTransfer(
            user_id=current_user.id,
            wallet_address=wallet.wallet_address,
            transfer_id=transfer_id,
            direction=request.direction,
            amount=request.amount,
            status="completed",
        )
        db.add(hl_transfer)
        await db.commit()

        data = {
            "success": True,
            "tx_hash": transfer_id,
            "amount": request.amount,
        }
        return ApiResponse(code=200, message="success", data=data)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"划转失败: {e}")
        raise HTTPException(status_code=500, detail=f"划转失败: {str(e)}")


@router.get("/orders/history", response_model=ApiResponse)
async def get_order_history(
    wallet_address: str = Query(..., description="钱包地址"),
    symbol: Optional[str] = Query(None, description="交易对过滤"),
    limit: Optional[int] = Query(100, description="限制返回数量"),
    current_user: HLUser = Depends(get_current_hl_user),
    wallet: HLUserWallet = Depends(get_verified_wallet),
    db: AsyncSession = Depends(get_async_db),
):
    """查询委托历史（已成交/已取消）"""
    try:
        query = select(HLOrder).where(
            HLOrder.user_id == current_user.id,
            HLOrder.wallet_address == wallet_address,
            HLOrder.status.in_(["closed", "cancelled"]),
        )
        if symbol:
            query = query.where(HLOrder.symbol == symbol)
        query = query.order_by(HLOrder.created_at.desc()).limit(limit)

        result = await db.execute(query)
        orders = result.scalars().all()

        data = [
            {
                "order_id": o.order_id,
                "symbol": o.symbol,
                "side": o.side,
                "type": o.order_type,
                "size": float(o.size),
                "price": float(o.price) if o.price else None,
                "filled_size": float(o.filled_size),
                "average_price": float(o.average_price) if o.average_price else None,
                "status": o.status,
                "tp_price": float(o.tp_price) if o.tp_price else None,
                "sl_price": float(o.sl_price) if o.sl_price else None,
                "created_at": o.created_at.isoformat() if o.created_at else None,
            }
            for o in orders
        ]
        return ApiResponse(code=200, message="success", data=data)
    except Exception as e:
        logger.error(f"获取委托历史失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取委托历史失败: {str(e)}")


@router.get("/trades", response_model=ApiResponse)
async def get_trades(
    wallet_address: str = Query(..., description="钱包地址"),
    symbol: Optional[str] = Query(None, description="交易对过滤"),
    limit: Optional[int] = Query(100, description="限制返回数量"),
    current_user: HLUser = Depends(get_current_hl_user),
    wallet: HLUserWallet = Depends(get_verified_wallet),
    adapter: HyperliquidAdapter = Depends(get_hyperliquid_adapter),
    db: AsyncSession = Depends(get_async_db),
):
    """查询成交历史（从本地数据库 + 实时同步）"""
    try:
        # 1. 先从本地数据库查询
        query = select(HLTrade).where(
            HLTrade.user_id == current_user.id,
            HLTrade.wallet_address == wallet_address,
        )
        if symbol:
            query = query.where(HLTrade.symbol == symbol)
        query = query.order_by(HLTrade.created_at.desc()).limit(limit)

        result = await db.execute(query)
        local_trades = result.scalars().all()

        # 2. 实时同步最新成交（获取自上次查询后的新成交）
        try:
            remote_trades = await adapter.fetch_my_trades(symbol=symbol, limit=limit, user_address=wallet_address)  # type: ignore
            for trade in remote_trades:
                trade_id = str(trade.get("id", ""))
                # 检查是否已存在
                existing = await db.execute(select(HLTrade).where(HLTrade.trade_id == trade_id))
                if not existing.scalar_one_or_none():
                    fee = trade.get("fee", {})
                    fee_cost = fee.get("cost", 0) if isinstance(fee, dict) else fee
                    hl_trade = HLTrade(
                        user_id=current_user.id,
                        wallet_address=wallet_address,
                        trade_id=trade_id,
                        order_id=str(trade.get("order", "")),
                        symbol=trade.get("symbol", ""),
                        side=trade.get("side", "").upper(),
                        size=float(trade.get("amount", 0)),
                        price=float(trade.get("price", 0)),
                        fee=float(fee_cost or 0),
                        tx_hash=trade.get("txid"),
                        closed_pnl=trade.get("closed_pnl"),
                        direction=trade.get("direction"),
                        created_at=datetime.fromtimestamp(trade.get("timestamp", 0) / 1000),
                    )
                    db.add(hl_trade)
            await db.commit()
        except Exception as e:
            logger.warning(f"同步成交记录失败: {e}")

        # 3. 重新查询本地数据（包含新同步的）
        result = await db.execute(query)
        local_trades = result.scalars().all()

        data = [
            {
                "trade_id": t.trade_id,
                "order_id": t.order_id,
                "symbol": t.symbol,
                "side": t.side,
                "size": float(t.size),
                "price": float(t.price),
                "fee": float(t.fee),
                "tx_link": f"https://www.hyperscan.com/tx/{t.tx_hash}" if t.tx_hash else "",
                "created_at": t.created_at.isoformat() if t.created_at else None,
            }
            for t in local_trades
        ]
        return ApiResponse(code=200, message="success", data=data)
    except Exception as e:
        logger.error(f"获取成交历史失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取成交历史失败: {str(e)}")


@router.get("/funding-history", response_model=ApiResponse)
async def get_funding_history(
    wallet_address: str = Query(..., description="钱包地址"),
    symbol: Optional[str] = Query(None, description="交易对过滤"),
    limit: Optional[int] = Query(100, description="限制返回数量"),
    current_user: HLUser = Depends(get_current_hl_user),
    wallet: HLUserWallet = Depends(get_verified_wallet),
    adapter: HyperliquidAdapter = Depends(get_hyperliquid_adapter),
):
    """查询资金费率历史"""
    try:
        history = await adapter.get_funding_history(symbol=symbol, limit=limit, user_address=wallet_address)
        data = [
            {
                "time": datetime.fromtimestamp(h.get("timestamp", 0) / 1000).isoformat()
                if h.get("timestamp")
                else None,
                "symbol": h.get("symbol", ""),
                "funding_rate": float(h.get("fundingRate", 0) or 0),
            }
            for h in history
        ]
        return ApiResponse(code=200, message="success", data=data)
    except Exception as e:
        logger.error(f"获取资金费率历史失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取资金费率历史失败: {str(e)}")


@router.get("/spot/positions", response_model=ApiResponse)
async def get_spot_positions(
    wallet_address: str = Query(..., description="钱包地址"),
    current_user: HLUser = Depends(get_current_hl_user),
    wallet: HLUserWallet = Depends(get_verified_wallet),
    adapter: HyperliquidAdapter = Depends(get_hyperliquid_adapter),
):
    """查询现货持仓（只返回 USDC）"""
    try:
        balance = await adapter.get_spot_balance(user_address=wallet_address)
        data = [
            {
                "asset": "USDC",
                "total": balance.get("total", 0),
                "available": balance.get("free", 0),
            }
        ]
        return ApiResponse(code=200, message="success", data=data)
    except Exception as e:
        logger.error(f"获取现货持仓失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取现货持仓失败: {str(e)}")


@router.get("/transfers", response_model=ApiResponse)
async def get_transfer_history(
    wallet_address: str = Query(..., description="钱包地址"),
    limit: Optional[int] = Query(100, description="限制返回数量"),
    current_user: HLUser = Depends(get_current_hl_user),
    wallet: HLUserWallet = Depends(get_verified_wallet),
    db: AsyncSession = Depends(get_async_db),
):
    """查询划转历史"""
    try:
        query = (
            select(HLTransfer)
            .where(
                HLTransfer.user_id == current_user.id,
                HLTransfer.wallet_address == wallet_address,
            )
            .order_by(HLTransfer.created_at.desc())
            .limit(limit)
        )

        result = await db.execute(query)
        transfers = result.scalars().all()

        data = [
            {
                "transfer_id": t.transfer_id,
                "direction": t.direction,
                "amount": float(t.amount),
                "status": t.status,
                "created_at": t.created_at.isoformat() if t.created_at else None,
            }
            for t in transfers
        ]
        return ApiResponse(code=200, message="success", data=data)
    except Exception as e:
        logger.error(f"获取划转历史失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取划转历史失败: {str(e)}")


@router.get("/wallets/summary", response_model=ApiResponse)
async def get_wallets_summary(
    current_user: HLUser = Depends(get_current_hl_user),
    adapter: HyperliquidAdapter = Depends(get_hyperliquid_adapter),
    db: AsyncSession = Depends(get_async_db),
):
    """获取用户所有钱包的聚合统计

    返回: 总资产、总盈亏、胜率、总交易次数、总交易额
    """
    try:
        # 1. 获取用户所有钱包
        result = await db.execute(select(HLUserWallet).where(HLUserWallet.user_id == current_user.id))
        wallets = result.scalars().all()

        # 2. 计算总资产（累加各钱包余额）
        total_assets = 0.0
        for w in wallets:
            try:
                balance = await adapter.get_balance(user_address=w.wallet_address)  # type: ignore
                total_assets += balance
            except Exception:
                pass

        # 3. 获取所有成交记录计算统计
        trades_result = await db.execute(select(HLTrade).where(HLTrade.user_id == current_user.id))
        trades = trades_result.scalars().all()

        # 4. 过滤出有 closed_pnl 的平仓交易
        closing_trades = [t for t in trades if t.closed_pnl is not None]

        # 5. 计算统计
        total_trades = len(trades)
        total_volume = sum(float(t.size) * float(t.price) for t in trades)
        total_pnl = sum(float(t.closed_pnl) for t in closing_trades) if closing_trades else 0.0  # type: ignore
        winning_closing_trades = sum(1 for t in closing_trades if float(t.closed_pnl) > 0) if closing_trades else 0  # type: ignore
        win_rate = winning_closing_trades / len(closing_trades) if closing_trades else None

        data = {
            "total_assets": round(total_assets, 2),
            "total_pnl": round(total_pnl, 2),
            "win_rate": round(win_rate, 4) if win_rate is not None else None,
            "total_trades": total_trades,
            "total_volume": round(total_volume, 2),
        }
        return ApiResponse(code=200, message="success", data=data)
    except Exception as e:
        logger.error(f"获取钱包统计失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取钱包统计失败: {str(e)}")


# ==================== 钱包盈利分析接口 ====================


async def _check_wallet_ownership(db: AsyncSession, user_id: int, wallet_address: str) -> bool:
    """检查钱包是否属于当前用户

    Args:
        db: 数据库会话
        user_id: 用户 ID
        wallet_address: 钱包地址

    Returns:
        True if wallet belongs to user
    """
    result = await db.execute(
        select(HLUserWallet).where(HLUserWallet.user_id == user_id, HLUserWallet.wallet_address == wallet_address)
    )
    return result.scalar_one_or_none() is not None


async def _get_wallet_stats(
    wallet_address: str, current_user: HLUser, adapter: HyperliquidAdapter, db: AsyncSession
) -> Dict[str, Any]:
    """获取钱包统计数据

    包含账户状态和 180 天表现统计。
    """

    # 获取账户摘要
    account_summary = await adapter.get_account_summary(user_address=wallet_address)
    positions = await adapter.get_positions(user_address=wallet_address)

    # 计算持仓统计
    long_value = sum(p["position_value"] for p in positions if p["side"] == "long")
    short_value = sum(p["position_value"] for p in positions if p["side"] == "short")
    perpetual_value = account_summary["perpetual_value"]

    # 计算敞口百分比
    long_exposure_pct = long_value / perpetual_value if perpetual_value > 0 else 0
    short_exposure_pct = short_value / perpetual_value if perpetual_value > 0 else 0

    # 计算保证金使用率
    margin_used = account_summary["margin_used"]
    margin_usage_rate = margin_used / perpetual_value if perpetual_value > 0 else 0

    # 计算杠杆（取持仓最大值）
    leverage = max((p["leverage"] for p in positions), default=1.0)

    # 计算未实现盈亏
    unrealized_pnl = sum(p["unrealized_pnl"] for p in positions)

    # 计算投资回报率（取持仓加权平均）
    if positions:
        total_position_value = sum(p["position_value"] for p in positions)
        investment_return_rate = (
            sum(
                p["return_on_equity"] * p["position_value"] / total_position_value
                for p in positions
                if p["position_value"] > 0
            )
            if total_position_value > 0
            else 0
        )
    else:
        investment_return_rate = 0

    # 180 天统计
    cutoff_date = datetime.now(timezone.utc) - timedelta(days=180)

    trades_result = await db.execute(
        select(HLTrade).where(
            HLTrade.user_id == current_user.id,
            HLTrade.wallet_address == wallet_address,
            HLTrade.created_at >= cutoff_date,
        )
    )
    trades = trades_result.scalars().all()

    # 过滤平仓交易
    closing_trades = [t for t in trades if t.closed_pnl is not None]

    # 计算统计
    total_pnl = sum(float(t.closed_pnl) for t in closing_trades) if closing_trades else 0.0  # type: ignore
    winning_trades = [t for t in closing_trades if float(t.closed_pnl) > 0]  # type: ignore
    losing_trades = [t for t in closing_trades if float(t.closed_pnl) < 0]  # type: ignore

    win_rate = len(winning_trades) / len(closing_trades) if closing_trades else 0
    avg_win = sum(float(t.closed_pnl) for t in winning_trades) / len(winning_trades) if winning_trades else 0  # type: ignore
    avg_loss = sum(float(t.closed_pnl) for t in losing_trades) / len(losing_trades) if losing_trades else 0  # type: ignore

    # 方向分布
    long_trades = [t for t in trades if t.direction in ("Open Long", "Close Long")]
    short_trades = [t for t in trades if t.direction in ("Open Short", "Close Short")]
    total_direction_trades = len(long_trades) + len(short_trades)

    direction_distribution = {
        "long": {
            "count": len(long_trades),
            "percentage": len(long_trades) / total_direction_trades if total_direction_trades > 0 else 0,
        },
        "short": {
            "count": len(short_trades),
            "percentage": len(short_trades) / total_direction_trades if total_direction_trades > 0 else 0,
        },
    }

    return {
        "address": wallet_address,
        "total_value": round(account_summary["total_value"], 2),
        "available_margin": round(account_summary["available_margin"], 2),
        "leverage": leverage,
        "perpetual_value": round(perpetual_value, 2),
        "margin_usage_rate": round(margin_usage_rate, 4),
        "long_exposure_pct": round(long_exposure_pct, 4),
        "short_exposure_pct": round(short_exposure_pct, 4),
        "long_value": round(long_value, 2),
        "short_value": round(short_value, 2),
        "investment_return_rate": round(investment_return_rate, 4),
        "unrealized_pnl": round(unrealized_pnl, 2),
        "total_pnl": round(total_pnl, 2),
        "win_rate": round(win_rate, 4),
        "total_trades": len(trades),
        "avg_win": round(avg_win, 2),
        "avg_loss": round(avg_loss, 2),
        "direction_distribution": {
            "long": {
                "count": direction_distribution["long"]["count"],
                "percentage": round(direction_distribution["long"]["percentage"], 4),
            },
            "short": {
                "count": direction_distribution["short"]["count"],
                "percentage": round(direction_distribution["short"]["percentage"], 4),
            },
        },
    }


async def _get_wallet_chart(
    wallet_address: str, current_user: HLUser, adapter: HyperliquidAdapter, db: AsyncSession, period: str = "ALL"
) -> Dict[str, Any]:
    """获取钱包图表数据

    Args:
        wallet_address: 钱包地址
        current_user: 当前用户
        adapter: Hyperliquid 适配器
        db: 数据库会话
        period: 周期 (1D, 1W, 1M, ALL)
    """

    # 周期映射
    period_config = {
        "1D": {"days": 0, "hours": 24, "step": "hour"},
        "1W": {"days": 7, "hours": 0, "step": "day"},
        "1M": {"days": 30, "hours": 0, "step": "day"},
        "ALL": {"days": 180, "hours": 0, "step": "day"},
    }
    config = period_config.get(period, period_config["ALL"])

    if config["days"] == 0:
        # 1D: 当天，按小时
        start_time = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        step = timedelta(hours=1)
    else:
        start_time = datetime.now(timezone.utc) - timedelta(days=config["days"])
        step = timedelta(days=1)

    # 获取账户摘要（当前值）
    account_summary = await adapter.get_account_summary(user_address=wallet_address)

    # 获取成交记录
    trades_result = await db.execute(
        select(HLTrade).where(
            HLTrade.user_id == current_user.id,
            HLTrade.wallet_address == wallet_address,
            HLTrade.created_at >= start_time,
        )
    )
    trades = trades_result.scalars().all()

    # 获取划转记录
    transfers_result = await db.execute(
        select(HLTransfer).where(
            HLTransfer.user_id == current_user.id,
            HLTransfer.wallet_address == wallet_address,
            HLTransfer.created_at >= start_time,
            HLTransfer.status == "completed",
        )
    )
    transfers = transfers_result.scalars().all()

    # 计算每日数据
    daily_pnl = {}  # {date: pnl}
    daily_transfers = {}  # {date: net_transfer}

    # 按日期分组成交
    for t in trades:
        date_key = t.created_at.strftime("%Y-%m-%d")
        if date_key not in daily_pnl:
            daily_pnl[date_key] = 0
        if t.closed_pnl is not None:
            daily_pnl[date_key] += float(t.closed_pnl)

    # 按日期分组划转
    for t in transfers:
        date_key = t.created_at.strftime("%Y-%m-%d")
        if date_key not in daily_transfers:
            daily_transfers[date_key] = 0
        if t.direction == "to_perpetual":
            daily_transfers[date_key] += float(t.amount)
        else:
            daily_transfers[date_key] -= float(t.amount)

    # 生成时间序列
    pnl_list = []
    cumulative_pnl_list = []
    account_value_list = []

    cumulative_pnl = 0.0

    current_date = start_time
    now = datetime.now(timezone.utc)

    while current_date <= now:
        date_key = current_date.strftime("%Y-%m-%d")

        # 日盈亏
        pnl_value = daily_pnl.get(date_key, 0)
        cumulative_pnl += pnl_value

        pnl_list.append({"date": date_key, "value": round(pnl_value, 2)})
        cumulative_pnl_list.append({"date": date_key, "value": round(cumulative_pnl, 2)})

        # 账户价值 = 初始值 + 累计净转入 + 累计盈亏
        net_transfers = sum(daily_transfers.get(d, 0) for d in daily_transfers.keys() if d <= date_key)
        account_value = account_summary["total_value"] - cumulative_pnl - net_transfers
        account_value_list.append({"date": date_key, "value": round(account_value, 2)})

        current_date += step

    return {
        "period": period,
        "address": wallet_address,
        "pnl": pnl_list,
        "cumulative_pnl": cumulative_pnl_list,
        "account_value": account_value_list,
    }


@router.get("/wallet/stats", response_model=ApiResponse)
async def get_wallet_stats(
    address: str = Query(..., description="钱包地址"),
    current_user: HLUser = Depends(get_current_hl_user),
    adapter: HyperliquidAdapter = Depends(get_hyperliquid_adapter),
    db: AsyncSession = Depends(get_async_db),
):
    """获取钱包账户状态及 180 天表现统计

    - 总资产、可用保证金、杠杆
    - 永续合约价值、保证金使用率
    - 多头/空头敞口
    - 投资回报率、未实现盈亏
    - 180 天统计（总盈亏、胜率、交易次数、平均盈亏）
    """
    try:
        # 验证钱包所有权
        if not await _check_wallet_ownership(db, current_user.id, address):  # type: ignore
            raise HTTPException(status_code=403, detail="该钱包未绑定到您的账户")

        stats = await _get_wallet_stats(address, current_user, adapter, db)
        return ApiResponse(code=200, message="success", data=stats)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取钱包统计失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取钱包统计失败: {str(e)}")


@router.get("/wallet/chart", response_model=ApiResponse)
async def get_wallet_chart(
    address: str = Query(..., description="钱包地址"),
    period: str = Query("ALL", description="周期: 1D, 1W, 1M, ALL"),
    current_user: HLUser = Depends(get_current_hl_user),
    adapter: HyperliquidAdapter = Depends(get_hyperliquid_adapter),
    db: AsyncSession = Depends(get_async_db),
):
    """获取钱包盈亏图表数据

    - 每日盈亏 (pnl)
    - 累计盈亏 (cumulative_pnl)
    - 账户价值 (account_value)
    """
    try:
        # 验证钱包所有权
        if not await _check_wallet_ownership(db, current_user.id, address):  # type: ignore
            raise HTTPException(status_code=403, detail="该钱包未绑定到您的账户")

        # 验证周期
        valid_periods = ("1D", "1W", "1M", "ALL")
        if period not in valid_periods:
            raise HTTPException(status_code=400, detail=f"无效的周期参数，可选值: {valid_periods}")

        chart_data = await _get_wallet_chart(address, current_user, adapter, db, period)
        return ApiResponse(code=200, message="success", data=chart_data)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取钱包图表失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取钱包图表失败: {str(e)}")
