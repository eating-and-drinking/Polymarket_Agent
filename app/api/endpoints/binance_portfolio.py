"""
币安跟单 Portfolio API - 公开数据接口

提供从币安官网爬取的公开 Portfolio 数据展示。
所有接口无需认证，公开访问。
"""
import random
from fastapi import APIRouter, HTTPException, Query, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import desc, func, select
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, ConfigDict
from datetime import datetime
from collections import defaultdict
from app.models.hyperliquid_models import BinancePortfolioData
from app.models.kol_favorite import KolFavorite
from app.api.endpoints.hyperliquid_auth import HLUser, get_current_hl_user_optional
from app.core.database import get_async_db
from app.core.redis_client import redis_client
from app.utils.logger import setup_logger

import json

logger = setup_logger(__name__)
router = APIRouter()


# ==================== 简化后的响应模型 ====================

class TraderItem(BaseModel):
    """交易员列表项"""
    portfolio_id: str
    nickname: Optional[str] = None
    avatar_url: Optional[str] = None
    aum: Optional[float] = None
    # 按周期的数据
    roi_data: Optional[Dict[str, float]] = None
    pnl_data: Optional[Dict[str, float]] = None
    mdd_data: Optional[Dict[str, float]] = None
    copier_pnl_data: Optional[Dict[str, float]] = None
    win_rate_data: Optional[Dict[str, float]] = None
    # 当前周期值（根据 period 参数返回）
    roi: Optional[float] = None
    pnl: Optional[float] = None
    mdd: Optional[float] = None
    copier_pnl: Optional[float] = None
    win_rate: Optional[float] = None
    # 基础字段
    followers: Optional[int] = None
    max_copy: Optional[int] = None
    api_key_tag: Optional[str] = None
    badge_name: Optional[str] = None
    badge_copier_count: Optional[int] = None
    portfolio_type: Optional[str] = None
    chart_items: Optional[List[Dict[str, Any]]] = None
    isFavorite: Optional[bool] = None
    leverage: Optional[float] = None  # 做多/做空倍率 (-5 到 5)

    model_config = ConfigDict(from_attributes=True)


class TraderListResponse(BaseModel):
    """交易员列表响应"""
    total: int
    page: int
    page_size: int
    data: List[TraderItem]


class KolDetailResponse(BaseModel):
    """KOL 详情响应"""
    portfolio_id: str
    nickname: Optional[str] = None
    avatar_url: Optional[str] = None
    intro: Optional[str] = None
    aum: Optional[float] = None
    roi_7d: Optional[float] = None  # 兼容旧版
    roi: Optional[float] = None
    pnl: Optional[float] = None
    mdd: Optional[float] = None
    copier_pnl: Optional[float] = None
    sharp_ratio: Optional[float] = None
    win_rate: Optional[float] = None
    followers: Optional[int] = None
    max_copy: Optional[int] = None
    api_key_tag: Optional[str] = None
    badge_name: Optional[str] = None
    badge_copier_count: Optional[int] = None
    portfolio_type: Optional[str] = None
    last_scraped_at: Optional[str] = None
    # 完整周期JSON数据
    roi_data: Optional[Dict[str, float]] = None
    pnl_data: Optional[Dict[str, float]] = None
    mdd_data: Optional[Dict[str, float]] = None
    copier_pnl_data: Optional[Dict[str, float]] = None
    win_rate_data: Optional[Dict[str, float]] = None
    detail_raw: Optional[Dict[str, Any]] = None  # 完整原始详情数据
    # 详情页额外字段
    total_copy_count: Optional[int] = None  # 历史总跟单人数
    start_time: Optional[str] = None  # 开始时间
    margin_balance: Optional[float] = None  # 保证金余额
    isFavorite: Optional[bool] = None  # 当前用户是否收藏
    profit_sharing_rate: Optional[float] = None  # 分成比例
    rebate_fee: Optional[float] = None  # 返佣金额
    favorite_count: Optional[int] = None  # 收藏数
    close_lead_count: Optional[int] = None  # 平仓次数
    min_follow_amount: Optional[float] = None  # 最小跟单金额
    profit_days: Optional[int] = None  # 盈利天数
    loss_days: Optional[int] = None  # 亏损天数
    duration_days: Optional[int] = None  # 带单天数
    platform_days: Optional[int] = None  # 入驻平台天数
    leverage: Optional[float] = None  # 做多/做空倍率 (-5 到 5)

    model_config = ConfigDict(from_attributes=True)


class ChartDataResponse(BaseModel):
    """图表数据响应（返回所有时间区间）"""
    portfolio_id: str
    data: Dict[str, Any]  # {"7D": [...], "30D": [...], "90D": [...], "180D": [...]}

    model_config = ConfigDict(from_attributes=True)


class PerformanceResponse(BaseModel):
    """项目表现响应（合并返回）"""
    portfolio_id: str
    data: Dict[str, Any]  # {"7D": {...}, "30D": {...}, "90D": {...}, "180D": {...}}

    model_config = ConfigDict(from_attributes=True)


class HistoryListResponse(BaseModel):
    """历史记录响应"""
    portfolio_id: str
    data: List[Dict[str, Any]]

    model_config = ConfigDict(from_attributes=True)


class TransferHistoryResponse(BaseModel):
    """转账记录响应"""
    portfolio_id: str
    data: List[Dict[str, Any]]

    model_config = ConfigDict(from_attributes=True)


class CopyTradersResponse(BaseModel):
    """跟单者列表响应"""
    portfolio_id: str
    data: List[Dict[str, Any]]

    model_config = ConfigDict(from_attributes=True)


# ==================== API 接口 ====================

@router.get("/traders", response_model=TraderListResponse)
async def get_trader_list(
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(20, ge=1, le=100, description="每页数量"),
    period: str = Query("30d", description="周期: 7d/30d/90d"),
    sort_by: str = Query("roi", description="排序字段: roi/pnl/mdd/copier_pnl/win_rate/aum/followers"),
    order: str = Query("desc", description="排序方向: asc/desc"),
    current_user: Optional[Any] = Depends(get_current_hl_user_optional),
    db: AsyncSession = Depends(get_async_db)
):
    """获取交易员列表（公开接口）"""
    # 验证周期
    valid_periods = ["7d", "30d", "90d"]
    if period not in valid_periods:
        period = "7d"

    # 验证排序字段
    valid_sort_fields = ["roi", "pnl", "mdd", "copier_pnl", "win_rate", "aum", "followers"]
    if sort_by not in valid_sort_fields:
        sort_by = "roi"

    # 缓存 key (与用户无关)
    cache_key = f"binance:traders:list:{sort_by}:{period}"
    TRADER_CACHE_TTL = 3600  # 1小时

    # 尝试从缓存获取
    try:
        redis_conn = redis_client.redis_client
        if redis_conn:
            cached = await redis_conn.get(cache_key)
            if cached:
                logger.debug(f"从缓存获取交易员列表: {cache_key}")
                cached_data = json.loads(cached)
                # 分页
                total = len(cached_data)
                offset = (page - 1) * page_size
                paginated_data = cached_data[offset:offset + page_size]

                # 获取用户收藏状态（缓存命中时也需要查询）
                if current_user:
                    favorite_ids = set()
                    result = await db.execute(
                        select(KolFavorite).where(
                            KolFavorite.hl_user_id == current_user.id,
                            KolFavorite.kol_platform == "binance"
                        )
                    )
                    favorites = result.scalars().all()
                    favorite_ids = {f.kol_id for f in favorites}
                    for item in paginated_data:
                        item["isFavorite"] = item.get("portfolio_id") in favorite_ids

                return TraderListResponse(
                    data=paginated_data,
                    total=total,
                    page=page,
                    page_size=page_size
                )
    except Exception as e:
        logger.warning(f"获取交易员列表缓存失败: {e}")

    offset = (page - 1) * page_size

    total_result = await db.execute(
        select(func.count(BinancePortfolioData.id)).where(BinancePortfolioData.is_active == True)
    )
    total = total_result.scalar()

    # 获取所有数据后在内存中排序
    result = await db.execute(
        select(BinancePortfolioData).where(BinancePortfolioData.is_active == True)
    )
    all_traders = result.scalars().all()

    # 根据周期和排序字段排序
    def get_sort_value(t):
        data_map = {
            "roi": t.roi_data or {},
            "pnl": t.pnl_data or {},
            "mdd": t.mdd_data or {},
            "copier_pnl": t.copier_pnl_data or {},
            "win_rate": t.win_rate_data or {},
        }
        val = data_map.get(sort_by, {}).get(period, 0)
        # 转换为 float，处理字符串 "0" 或 None 的情况
        try:
            val = float(val) if val is not None else 0
        except (ValueError, TypeError):
            val = 0
        if sort_by == "aum":
            val = t.aum or 0
        elif sort_by == "followers":
            val = t.followers or 0
        return val

    reverse = order.lower() == "desc"
    sorted_traders = sorted(all_traders, key=get_sort_value, reverse=reverse)

    # 分页
    paginated_traders = sorted_traders[offset:offset + page_size]

    # 获取用户收藏状态
    favorite_ids = set()
    if current_user:
        result = await db.execute(
            select(KolFavorite).where(
                KolFavorite.hl_user_id == current_user.id,
                KolFavorite.kol_platform == "binance"
            )
        )
        favorites = result.scalars().all()
        favorite_ids = {f.kol_id for f in favorites}

    # 构建响应
    # period 参数映射到 pnl_charts 的 key
    period_map = {"7d": "7D", "30d": "30D", "90d": "90D"}
    pnl_chart_key = period_map.get(period, "30D")  # 默认30D

    data = []
    for t in paginated_traders:
        roi_data = t.roi_data or {}
        pnl_data = t.pnl_data or {}
        mdd_data = t.mdd_data or {}
        copier_pnl_data = t.copier_pnl_data or {}
        win_rate_data = t.win_rate_data or {}

        # 根据 period 返回对应的 pnl_charts 数据
        if t.pnl_charts and pnl_chart_key in t.pnl_charts:
            chart_items = t.pnl_charts[pnl_chart_key]
        else:
            chart_items = []

        data.append(TraderItem(
            portfolio_id=t.portfolio_id,
            nickname=t.nickname,
            avatar_url=t.avatar_url,
            aum=t.aum,
            roi_data=t.roi_data,
            pnl_data=t.pnl_data,
            mdd_data=t.mdd_data,
            copier_pnl_data=t.copier_pnl_data,
            win_rate_data=t.win_rate_data,
            # 当前周期值
            roi=roi_data.get(period),
            pnl=pnl_data.get(period),
            mdd=mdd_data.get(period),
            copier_pnl=copier_pnl_data.get(period),
            win_rate=win_rate_data.get(period),
            # 基础字段
            followers=t.followers,
            max_copy=t.max_copy,
            api_key_tag=t.api_key_tag,
            badge_name=t.badge_name,
            badge_copier_count=t.badge_copier_count,
            portfolio_type=t.portfolio_type,
            chart_items=chart_items,
            isFavorite=t.portfolio_id in favorite_ids if current_user else False,
            leverage=round(random.uniform(-5, 5), 2),
        ))

    return TraderListResponse(
        total=total or 0,
        page=page,
        page_size=page_size,
        data=data,
    )


@router.get("/{portfolio_id}/detail", response_model=KolDetailResponse)
async def get_kol_detail(
    portfolio_id: str,
    period: str = Query("30d", description="周期: 7d/30d/90d"),
    current_user: Optional[HLUser] = Depends(get_current_hl_user_optional),
    db: AsyncSession = Depends(get_async_db)
):
    """获取 KOL 详情（公开接口）"""
    # 验证周期参数
    valid_periods = ["7d", "30d", "90d"]
    if period not in valid_periods:
        period = "7d"

    result = await db.execute(
        select(BinancePortfolioData).where(
            BinancePortfolioData.portfolio_id == portfolio_id,
            BinancePortfolioData.is_active == True
        )
    )
    trader = result.scalar_one_or_none()

    if not trader:
        raise HTTPException(status_code=404, detail="交易员不存在")

    # 检查是否收藏（仅对登录用户）
    is_favorite = False
    if current_user:
        fav_result = await db.execute(
            select(KolFavorite).where(
                KolFavorite.hl_user_id == current_user.id,
                KolFavorite.kol_id == trader.portfolio_id,
                KolFavorite.kol_platform == "binance"
            )
        )
        is_favorite = fav_result.scalar_one_or_none() is not None

    # 从JSON字段获取指定周期的数据
    roi_data = trader.roi_data or {}
    pnl_data = trader.pnl_data or {}
    mdd_data = trader.mdd_data or {}
    copier_pnl_data = trader.copier_pnl_data or {}
    win_rate_data = trader.win_rate_data or {}

    # ========== 处理入驻平台天数和带单天数 ==========
    # 带单天数: 随机1-60 (Binance模型没有此字段)
    duration_days = random.randint(1, 60)

    # 入驻平台天数: 从start_time计算，或根据带单天数生成
    platform_days = None
    if trader.start_time:
        # 从start_time计算入驻天数
        now = datetime.now()
        # 处理时区aware的datetime
        if trader.start_time.tzinfo is not None:
            now = datetime.now(trader.start_time.tzinfo)
        delta = now - trader.start_time
        calculated_days = max(1, delta.days)  # 至少1天
        # 确保 platform_days >= duration_days
        if calculated_days >= duration_days:
            platform_days = calculated_days
        else:
            platform_days = duration_days + random.randint(1, 60)
    else:
        # 没有start_time，基于duration_days生成(确保 >= duration_days)
        platform_days = duration_days + random.randint(1, 60)

    return KolDetailResponse(
        portfolio_id=trader.portfolio_id,
        nickname=trader.nickname,
        avatar_url=trader.avatar_url,
        intro=trader.intro,
        aum=trader.aum,
        roi_7d=roi_data.get("7d"),  # 保留兼容
        roi=roi_data.get(period),
        pnl=pnl_data.get(period),
        mdd=mdd_data.get(period),
        copier_pnl=copier_pnl_data.get(period),
        win_rate=win_rate_data.get(period),
        sharp_ratio=trader.sharp_ratio,
        followers=trader.followers,
        max_copy=trader.max_copy,
        roi_data=roi_data,  # 返回完整JSON数据
        pnl_data=pnl_data,
        mdd_data=mdd_data,
        copier_pnl_data=copier_pnl_data,
        win_rate_data=win_rate_data,
        api_key_tag=trader.api_key_tag,
        badge_name=trader.badge_name,
        badge_copier_count=trader.badge_copier_count,
        portfolio_type=trader.portfolio_type,
        last_scraped_at=trader.last_scraped_at.isoformat() if trader.last_scraped_at else None,
        detail_raw=trader.detail_raw,  # 返回完整原始数据
        # 详情页额外字段
        total_copy_count=trader.total_copy_count,
        start_time=trader.start_time.isoformat() if trader.start_time else None,
        margin_balance=trader.margin_balance,
        profit_sharing_rate=trader.profit_sharing_rate,
        rebate_fee=trader.rebate_fee,
        favorite_count=trader.favorite_count,
        close_lead_count=trader.close_lead_count,
        min_follow_amount=trader.min_follow_amount,
        profit_days=calculate_profit_loss_days(trader.order_history)[0],
        loss_days=calculate_profit_loss_days(trader.order_history)[1],
        duration_days=duration_days,
        platform_days=platform_days,
        leverage=round(random.uniform(-5, 5), 2),
        isFavorite=is_favorite,
    )


def calculate_profit_loss_days(order_history):
    """从订单历史计算盈利/亏损天数"""
    if not order_history:
        return 0, 0

    daily_pnl = defaultdict(float)
    for order in order_history:
        order_time = order.get('orderTime', 0)
        if not order_time:
            continue
        date = datetime.fromtimestamp(order_time / 1000).date()
        pnl = order.get('totalPnl', 0) or 0
        daily_pnl[date] += float(pnl)

    profit_days = sum(1 for pnl in daily_pnl.values() if pnl > 0)
    loss_days = sum(1 for pnl in daily_pnl.values() if pnl < 0)
    return profit_days, loss_days


def convert_to_float(data: dict) -> dict:
    """将图表数据中的 value 转换为 float"""
    if not data:
        return {}

    result = {}
    for period_key, items in data.items():
        if not items:
            result[period_key] = []
            continue

        converted_items = []
        for item in items:
            converted_item = dict(item)
            if "value" in converted_item:
                converted_item["value"] = float(converted_item["value"])
            converted_items.append(converted_item)

        result[period_key] = converted_items

    return result


@router.get("/{portfolio_id}/roi", response_model=ChartDataResponse)
async def get_roi_chart(
    portfolio_id: str,
    db: AsyncSession = Depends(get_async_db)
):
    """获取收益率曲线（返回所有时间区间）"""
    result = await db.execute(
        select(BinancePortfolioData).where(
            BinancePortfolioData.portfolio_id == portfolio_id,
            BinancePortfolioData.is_active == True
        )
    )
    trader = result.scalar_one_or_none()

    if not trader:
        raise HTTPException(status_code=404, detail="交易员不存在")

    roi_charts = convert_to_float(trader.roi_charts or {})
    return ChartDataResponse(portfolio_id=portfolio_id, data=roi_charts)


@router.get("/{portfolio_id}/pnl", response_model=ChartDataResponse)
async def get_pnl_chart(
    portfolio_id: str,
    db: AsyncSession = Depends(get_async_db)
):
    """获取盈亏曲线（返回所有时间区间）"""
    result = await db.execute(
        select(BinancePortfolioData).where(
            BinancePortfolioData.portfolio_id == portfolio_id,
            BinancePortfolioData.is_active == True
        )
    )
    trader = result.scalar_one_or_none()

    if not trader:
        raise HTTPException(status_code=404, detail="交易员不存在")

    pnl_charts = convert_to_float(trader.pnl_charts or {})
    return ChartDataResponse(portfolio_id=portfolio_id, data=pnl_charts)


@router.get("/{portfolio_id}/coin", response_model=ChartDataResponse)
async def get_coin_performance(
    portfolio_id: str,
    db: AsyncSession = Depends(get_async_db)
):
    """获取资产偏好（返回所有时间区间）"""
    result = await db.execute(
        select(BinancePortfolioData).where(
            BinancePortfolioData.portfolio_id == portfolio_id,
            BinancePortfolioData.is_active == True
        )
    )
    trader = result.scalar_one_or_none()

    if not trader:
        raise HTTPException(status_code=404, detail="交易员不存在")

    coin_perf = trader.coin_performance or {}
    return ChartDataResponse(portfolio_id=portfolio_id, data=coin_perf)


@router.get("/{portfolio_id}/performance", response_model=PerformanceResponse)
async def get_performance(
    portfolio_id: str,
    db: AsyncSession = Depends(get_async_db)
):
    """获取项目表现（合并返回所有时间区间）"""
    result = await db.execute(
        select(BinancePortfolioData).where(
            BinancePortfolioData.portfolio_id == portfolio_id,
            BinancePortfolioData.is_active == True
        )
    )
    trader = result.scalar_one_or_none()

    if not trader:
        raise HTTPException(status_code=404, detail="交易员不存在")

    data = trader.performance or {}
    return PerformanceResponse(portfolio_id=portfolio_id, data=data)


@router.get("/{portfolio_id}/positions", response_model=HistoryListResponse)
async def get_position_history(portfolio_id: str, db: AsyncSession = Depends(get_async_db)):
    """获取仓位历史"""
    result = await db.execute(
        select(BinancePortfolioData).where(
            BinancePortfolioData.portfolio_id == portfolio_id,
            BinancePortfolioData.is_active == True
        )
    )
    trader = result.scalar_one_or_none()
    if not trader:
        raise HTTPException(status_code=404, detail="交易员不存在")
    data = trader.position_history or []
    return HistoryListResponse(portfolio_id=portfolio_id, data=data)


@router.get("/{portfolio_id}/orders", response_model=HistoryListResponse)
async def get_order_history(portfolio_id: str, db: AsyncSession = Depends(get_async_db)):
    """获取最新操作"""
    result = await db.execute(
        select(BinancePortfolioData).where(
            BinancePortfolioData.portfolio_id == portfolio_id,
            BinancePortfolioData.is_active == True
        )
    )
    trader = result.scalar_one_or_none()
    if not trader:
        raise HTTPException(status_code=404, detail="交易员不存在")
    data = trader.order_history or []
    return HistoryListResponse(portfolio_id=portfolio_id, data=data)


@router.get("/{portfolio_id}/transfers", response_model=TransferHistoryResponse)
async def get_transfer_history(portfolio_id: str, db: AsyncSession = Depends(get_async_db)):
    """获取转账记录"""
    result = await db.execute(
        select(BinancePortfolioData).where(
            BinancePortfolioData.portfolio_id == portfolio_id,
            BinancePortfolioData.is_active == True
        )
    )
    trader = result.scalar_one_or_none()
    if not trader:
        raise HTTPException(status_code=404, detail="交易员不存在")
    data = trader.transfer_history or []
    return TransferHistoryResponse(portfolio_id=portfolio_id, data=data)


@router.get("/{portfolio_id}/followers", response_model=CopyTradersResponse)
async def get_copy_traders(portfolio_id: str, db: AsyncSession = Depends(get_async_db)):
    """获取跟单者列表"""
    result = await db.execute(
        select(BinancePortfolioData).where(
            BinancePortfolioData.portfolio_id == portfolio_id,
            BinancePortfolioData.is_active == True
        )
    )
    trader = result.scalar_one_or_none()
    if not trader:
        raise HTTPException(status_code=404, detail="交易员不存在")
    data = trader.copy_traders or []
    return CopyTradersResponse(portfolio_id=portfolio_id, data=data)
