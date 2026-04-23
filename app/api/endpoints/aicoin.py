"""
Aicoin API - Hyperliquid 数据接口

提供从 aicoin.com 平台获取的 Hyperliquid 相关数据：
- 主力总持 (whale stats)
- 交易所资金流向 (exchange btc balances)
- 鲸鱼动态 (whale events)
- 最赚钱仓位榜 (smart money positions)

权限说明：
- whale_query: 主力总持、鲸鱼动态、最赚钱仓位榜（免费用户 7 天试用）
- market_browse: 全网数据浏览（所有用户可用）
"""
import asyncio
from fastapi import APIRouter, HTTPException, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, ConfigDict, Field
from app.services.aicoin import get_aicoin_service
from app.services.aicoin.client import AicoinService
from app.services.hyperliquid.premium.membership_service import get_membership_service
from app.services.hyperliquid.api.hyperliquid_api_client import get_hyperliquid_client
from app.services.shared.cache_service import cache_service
from app.utils.logger import setup_logger
from app.core.database import get_async_db
from app.models.hyperliquid_models import HLUser
from app.api.endpoints.hyperliquid_auth import get_current_hl_user

logger = setup_logger(__name__)
router = APIRouter()


# ==================== 请求模型 ====================

class WhaleStatsRequest(BaseModel):
    """主力总持请求（空请求体）"""
    pass


class ExchangeBalancesRequest(BaseModel):
    """交易所资金流向请求（空请求体）"""
    pass


class WhaleEventsRequest(BaseModel):
    """鲸鱼动态请求（空请求体）"""
    pass


class SmartMoneyPositionsRequest(BaseModel):
    """最赚钱仓位榜请求

    排序字段 (sort) 可选值:
    - positionValue: 持仓价值
    - floatingPnl: 浮动盈亏
    - returnOnEquity: 投资回报率
    - leverageValue: 杠杆倍数
    """
    page: int = Field(default=1, ge=1, description="页码，默认 1")
    page_size: int = Field(default=20, ge=1, le=100, description="每页数量，默认 20，最大 100")
    sort: str = Field(
        default="positionValue",
        description="排序字段: positionValue(持仓价值) | floatingPnl(浮动盈亏) | returnOnEquity(投资回报率) | leverageValue(杠杆倍数)"
    )
    order: str = Field(default="desc", description="排序方向: asc(升序) | desc(降序)，默认 desc")

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"page": 1, "page_size": 20, "sort": "positionValue", "order": "desc"},
                {"page": 1, "page_size": 20, "sort": "floatingPnl", "order": "desc"},
                {"page": 1, "page_size": 20, "sort": "returnOnEquity", "order": "desc"},
                {"page": 1, "page_size": 20, "sort": "leverageValue", "order": "desc"},
            ]
        }
    )


# ==================== 响应模型 ====================

class WhaleStatsResponse(BaseModel):
    """主力总持响应"""
    totalPosition: float = Field(description="总持仓 USD")
    longPosition: float = Field(description="多头持仓 USD")
    shortPosition: float = Field(description="空头持仓 USD")
    totalMargin: float = Field(description="总保证金 USD")
    longMargin: float = Field(description="多头保证金 USD")
    shortMargin: float = Field(description="空头保证金 USD")
    totalPnl: float = Field(description="总盈亏 USD")
    longPnl: float = Field(description="多头盈亏 USD")
    shortPnl: float = Field(description="空头盈亏 USD")
    totalFunding: float = Field(description="总资金费率")
    longFunding: float = Field(description="多头资金费率")
    shortFunding: float = Field(description="空头资金费率")
    longRate: float = Field(description="多头占比")
    shortRate: float = Field(description="空头占比")
    longMarginRate: float = Field(description="多头保证金率")
    shortMarginRate: float = Field(description="空头保证金率")
    timestamp: int = Field(description="时间戳")


class ExchangeItem(BaseModel):
    """交易所项"""
    exchangeName: str = Field(description="交易所名称")
    symbol: str = Field(description="币种")
    balance: float = Field(description="余额")
    balanceChange: float = Field(description="24h 变化")
    balanceChangePercent: float = Field(description="24h 变化百分比")
    d7BalanceChange: float = Field(description="7d 变化")
    d7BalanceChangePercent: float = Field(description="7d 变化百分比")
    d30BalanceChange: float = Field(description="30d 变化")
    d30BalanceChangePercent: float = Field(description="30d 变化百分比")
    exLogo: Optional[str] = Field(description="交易所 logo")


class ExchangeBalancesResponse(BaseModel):
    """交易所资金流向响应"""
    timestamp: int = Field(description="时间戳")
    lastUpdate: int = Field(description="最后更新时间")
    exchanges: List[ExchangeItem] = Field(description="交易所列表")


class WhaleEventItem(BaseModel):
    """鲸鱼事件项"""
    userId: str = Field(description="用户地址")
    coin: str = Field(description="币种")
    createTime: int = Field(description="创建时间")
    entryPrice: float = Field(description="开仓价格")
    size: float = Field(description="仓位大小")
    positionUsd: float = Field(description="仓位价值 USD")
    leverage: int = Field(description="杠杆倍数")
    state: int = Field(description="状态 1:平仓 2:持仓中")
    posId: str = Field(description="仓位ID")
    lastUpdate: int = Field(description="最后更新时间")
    dir: str = Field(description="方向: Open Long/Close Long/Open Short/Close Short")


class WhaleEventsResponse(BaseModel):
    """鲸鱼动态响应"""
    data: List[WhaleEventItem] = Field(description="鲸鱼事件列表")


class SmartMoneyPositionItem(BaseModel):
    """最赚钱仓位项"""
    address: str = Field(description="用户地址")
    displayName: Optional[str] = Field(description="显示名称")
    coin: str = Field(description="币种")
    direction: str = Field(description="方向 Long/Short")
    size: float = Field(description="仓位大小")
    entryPrice: float = Field(description="开仓价格")
    liquidationPrice: float = Field(description="清算价格")
    positionValue: float = Field(description="仓位价值 USD")
    floatingPnl: float = Field(description="浮动盈亏 USD")
    returnOnEquity: float = Field(description="投资回报率 ROE")
    marginUsed: float = Field(description="使用保证金 USD")
    leverageType: str = Field(description="杠杆类型")
    leverageValue: int = Field(description="杠杆倍数")
    fundingAllTime: float = Field(description="累计资金费率")
    fundingSinceOpen: float = Field(description="开仓后资金费率")
    fundingSinceChange: float = Field(description="上次变化后资金费率")
    snapshotAt: int = Field(description="快照时间")
    updatedAt: int = Field(description="更新时间")


class SmartMoneyPositionsResponse(BaseModel):
    """最赚钱仓位榜响应"""
    page: int = Field(description="当前页码")
    pageSize: int = Field(description="每页数量")
    total: int = Field(description="总数量")
    rows: List[SmartMoneyPositionItem] = Field(description="仓位列表")


# ==================== 统一响应包装 ====================

class AicoinResponse(BaseModel):
    """Aicoin 统一响应包装"""
    success: bool = Field(default=True, description="请求是否成功")
    data: Any = Field(description="响应数据")


def _to_response(data: Any) -> AicoinResponse:
    """将数据转换为统一响应格式"""
    return AicoinResponse(success=True, data=data)


# ==================== API 接口 ====================

def _handle_service_error(e: Exception, action: str) -> HTTPException:
    """统一处理服务异常"""
    logger.exception(f"{action}失败: {e}")
    error_msg = str(e)
    if "不能为空" in error_msg or "无效" in error_msg or "必须在" in error_msg:
        return HTTPException(status_code=422, detail=error_msg)
    return HTTPException(status_code=500, detail=f"{action}失败: {error_msg}")


@router.post("/whale/stats")
async def get_whale_stats():
    """
    获取主力总持 (Whale Stats)

    返回 Hyperliquid 主力持仓数据。
    任意用户均可访问。
    新增字段：
    - totalRoe: 总回报率 (totalPnl / totalMargin)
    - longRoe: 多头回报率 (longPnl / longMargin)
    - shortRoe: 空头回报率 (shortPnl / shortMargin)

    缓存：1小时
    """
    async def _fetch_whale_stats():
        service = get_aicoin_service()
        result = await service.get_whale_stats(lan="cn")
        return result.get("data", {})

    try:
        # 尝试从缓存获取（1小时缓存）
        data = await cache_service.get_or_fetch(
            cache_type='whale_stats',
            key='whale_stats',
            fetch_func=_fetch_whale_stats
        )

        if not data:
            data = {}

        # 计算回报率 (ROE) - 每次请求都计算，不缓存
        if data.get("totalMargin") and data.get("totalMargin") > 0:
            data["totalRoe"] = data.get("totalPnl", 0) / data.get("totalMargin", 1)
        else:
            data["totalRoe"] = 0

        if data.get("longMargin") and data.get("longMargin") > 0:
            data["longRoe"] = data.get("longPnl", 0) / data.get("longMargin", 1)
        else:
            data["longRoe"] = 0

        if data.get("shortMargin") and data.get("shortMargin") > 0:
            data["shortRoe"] = data.get("shortPnl", 0) / data.get("shortMargin", 1)
        else:
            data["shortRoe"] = 0

        # 返回统一响应格式
        return _to_response(data)
    except Exception as e:
        raise _handle_service_error(e, "获取主力总持")


@router.post("/exchange/balances")
async def get_exchange_btc_balances():
    """
    获取交易所资金流向 (Exchange BTC Balances)

    返回各交易所的 BTC 资金流向数据。
    """
    try:
        service = get_aicoin_service()
        result = await service.get_exchange_btc_balances(lan="cn")
        # 返回统一响应格式
        return _to_response(result.get("data", {}))
    except Exception as e:
        raise _handle_service_error(e, "获取交易所资金流向")


@router.post("/whale/events")
async def get_whale_events():
    """
    获取鲸鱼动态 (Whale Events)

    返回 Hyperliquid 鲸鱼操作事件数据。
    任意用户均可访问。

    新增字段（从 whale_stats 获取）：
    - monthPnl: 30天盈亏
    - totalRoe: 总收益率
    """
    try:
        service = get_aicoin_service()
        result = await service.get_whale_events(lan="cn")
        events = result.get("data", [])

        # 按 createTime 倒序排列
        events = sorted(events, key=lambda x: x.get("createTime", 0), reverse=True)
        # 只取前10条数据，减少外部API调用
        events = events[:10]

        # 获取每个事件对应的 userId 的 monthPnl 和 totalRoe（按用户）
        from app.services.hyperliquid.api.hyperliquid_api_client import get_hyperliquid_client
        hl_client = get_hyperliquid_client()
        cache = cache_service

        # 收集所有唯一的 userId
        user_ids = list(set(event.get("userId") for event in events if event.get("userId")))

        async def fetch_user_data_for_user(user_id: str) -> tuple:
            """获取单个用户数据（带缓存）"""
            try:
                async def fetch_user_data():
                    month_pnl = 0
                    total_roe = 0
                    portfolio_data = await hl_client.get_user_portfolio(user_id)

                    # 从 portfolio 中提取 month 期间的 pnl
                    if portfolio_data and isinstance(portfolio_data, list):
                        for period_name, period_data in portfolio_data:
                            if period_name == "month":
                                pnl_history = period_data.get("pnlHistory", [])
                                if pnl_history and len(pnl_history) > 0:
                                    month_pnl = float(pnl_history[-1][1])
                                break
                        # 从 allTime 获取总盈亏计算 totalRoe
                        for period_name, period_data in portfolio_data:
                            if period_name == "allTime":
                                pnl_history = period_data.get("pnlHistory", [])
                                if pnl_history and len(pnl_history) > 0:
                                    total_pnl = float(pnl_history[-1][1])
                                    # 获取用户的 margin 数据
                                    try:
                                        state = await hl_client._post({
                                            "type": "clearinghouseState",
                                            "user": user_id
                                        })
                                        margin_summary = state.get("marginSummary", {})
                                        total_margin = float(margin_summary.get("totalMarginUsed", 0))
                                        if total_margin > 0:
                                            total_roe = total_pnl / total_margin
                                    except Exception:
                                        pass
                                break
                    return {"monthPnl": month_pnl, "totalRoe": total_roe}

                # 尝试从缓存获取，缓存5分钟
                cached_data = await cache.get_or_fetch(
                    'whale_portfolio',
                    user_id,
                    fetch_user_data
                )
                return user_id, cached_data or {"monthPnl": 0, "totalRoe": 0}
            except Exception as e:
                logger.warning(f"获取用户 {user_id[:10]}... 数据失败: {e}")
                return user_id, {"monthPnl": 0, "totalRoe": 0}

        # 并行获取所有用户数据
        tasks = [fetch_user_data_for_user(uid) for uid in user_ids]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        # 构建 user_data_map
        user_data_map = {}
        for result in results:
            if isinstance(result, Exception):
                continue
            user_id, data = result
            user_data_map[user_id] = data

        # 为每个事件设置对应的 monthPnl 和 totalRoe（按用户）
        for event in events:
            user_id = event.get("userId")
            if user_id and user_id in user_data_map:
                event["monthPnl"] = user_data_map[user_id]["monthPnl"]
                event["totalRoe"] = user_data_map[user_id]["totalRoe"]

        # 返回统一响应格式
        return _to_response(events)
    except Exception as e:
        raise _handle_service_error(e, "获取鲸鱼动态")


@router.post("/smart-money/positions")
async def get_smart_money_positions(
    data: SmartMoneyPositionsRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db)
):
    """
    获取最赚钱仓位榜 (Smart Money Positions)

    支持 4 种排序方式:
    - **positionValue**: 按持仓价值排序
    - **floatingPnl**: 按浮动盈亏排序
    - **returnOnEquity**: 按投资回报率排序
    - **leverageValue**: 按杠杆倍数排序
    需要会员权限：whale_query（免费用户 7 天试用）
    """
    # 检查权限
    membership_service = get_membership_service()
    has_access, _ = await membership_service.check_feature_access(db, current_user.id, "whale_query")
    if not has_access:
        raise HTTPException(status_code=403, detail="您没有访问「庄家行为查询」的权限，请升级会员后使用")

    # 验证 sort 参数
    if data.sort not in AicoinService.VALID_SORT_FIELDS:
        raise HTTPException(
            status_code=422,
            detail=f"sort 无效，支持的值: {', '.join(AicoinService.VALID_SORT_FIELDS)}"
        )

    # 验证 order 参数
    if data.order not in AicoinService.VALID_ORDERS:
        raise HTTPException(
            status_code=422,
            detail=f"order 无效，支持的值: {', '.join(AicoinService.VALID_ORDERS)}"
        )

    try:
        service = get_aicoin_service()
        result = await service.get_smart_money_positions(
            lan="cn",
            page=data.page,
            page_size=data.page_size,
            sort=data.sort,
            order=data.order,
        )
        # 返回统一响应格式
        return _to_response(result.get("data", {}))
    except ValueError as e:
        raise _handle_service_error(e, "获取最赚钱仓位榜")
    except Exception as e:
        raise _handle_service_error(e, "获取最赚钱仓位榜")
