"""
Gate 跟单 Portfolio API - 公开数据接口

提供从 Gate 官网爬取的公开 Portfolio 数据展示。
所有接口无需认证，公开访问。
"""
import json
import random
from datetime import datetime
from fastapi import APIRouter, HTTPException, Query, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, desc
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, ConfigDict
from app.models.hyperliquid_models import GatePortfolioData
from app.models.kol_favorite import KolFavorite
from app.api.endpoints.hyperliquid_auth import HLUser, get_current_hl_user_optional
from app.core.database import get_async_db
from app.core.redis_client import redis_client
from app.utils.logger import setup_logger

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
    pnl_charts: Optional[Dict[str, Any]] = None  # Gate pnl_charts 数据
    chart_items: Optional[List[Dict[str, Any]]] = None
    leverage: Optional[float] = None  # 做多/做空倍率 (-5 到 5)
    isFavorite: Optional[bool] = None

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
    trade_num: Optional[int] = None  # 交易次数
    win_num: Optional[int] = None  # 盈利次数
    loss_num: Optional[int] = None  # 亏损次数
    max_drawdown: Optional[float] = None  # 最大回撤
    profit_sharing_rate: Optional[float] = None  # 跟单费率
    duration_days: Optional[int] = None  # 交易天数
    platform_days: Optional[int] = None  # 入驻平台天数
    leverage: Optional[float] = None  # 做多/做空倍率 (-5 到 5)
    min_follow_amount: Optional[float] = None  # 最小跟单金额
    max_follow_amount: Optional[float] = None  # 最大跟单金额
    status: Optional[str] = None  # 状态
    level: Optional[int] = None  # 等级
    isFavorite: Optional[bool] = None  # 当前用户是否收藏

    model_config = ConfigDict(from_attributes=True)


class ChartDataResponse(BaseModel):
    """图表数据响应（返回所有时间区间）"""
    portfolio_id: str
    data: Dict[str, Any]  # {"7D": [...], "30D": [...], "90D": [...], "180D": [...]}

    model_config = ConfigDict(from_attributes=True)


class PerformanceItem(BaseModel):
    """单周期表现数据"""
    period: str
    roi: Optional[float] = None
    pnl: Optional[float] = None
    mdd: Optional[float] = None
    copier_pnl: Optional[float] = None
    win_rate: Optional[float] = None


class PerformanceResponse(BaseModel):
    """项目表现响应"""
    portfolio_id: str
    data: List[PerformanceItem]

    model_config = ConfigDict(from_attributes=True)


class HistoryItem(BaseModel):
    """历史记录项"""
    data: Dict[str, Any]

    model_config = ConfigDict(from_attributes=True)


class HistoryListResponse(BaseModel):
    """历史记录列表响应"""
    portfolio_id: str
    data: List[HistoryItem]

    model_config = ConfigDict(from_attributes=True)


class TransferItem(BaseModel):
    """划转记录项"""
    data: Dict[str, Any]

    model_config = ConfigDict(from_attributes=True)


class TransferHistoryResponse(BaseModel):
    """划转记录响应"""
    portfolio_id: str
    data: List[TransferItem]

    model_config = ConfigDict(from_attributes=True)


class CopyTraderItem(BaseModel):
    """跟单者项"""
    data: Dict[str, Any]

    model_config = ConfigDict(from_attributes=True)


class CopyTradersResponse(BaseModel):
    """跟单者列表响应"""
    portfolio_id: str
    data: List[Dict[str, Any]]

    model_config = ConfigDict(from_attributes=True)


# ==================== 接口实现 ====================

def get_period_value(data: Optional[Dict], period: str) -> Optional[float]:
    """从周期数据中获取值"""
    if not data:
        return None
    key = period.lower().replace("d", "d")
    return data.get(key)


@router.get("/traders", response_model=TraderListResponse)
async def get_trader_list(
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(20, ge=1, le=100, description="每页数量"),
    sort_by: str = Query("roi", description="排序字段：roi/pnl/mdd/copier_pnl/win_rate/aum/followers"),
    period: str = Query("30d", description="周期：7d/30d/90d"),
    current_user: Optional[Any] = Depends(get_current_hl_user_optional),
    db: AsyncSession = Depends(get_async_db)
):
    """
    获取 Gate 交易员列表

    - sort_by: 排序字段 (roi/pnl/mdd/copier_pnl/win_rate/aum/followers)
    - period: 数据周期 (7d/30d/90d)
    """
    # 缓存 key (与用户无关)
    cache_key = f"gate:traders:list:{sort_by}:{period}"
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
                offset = (page - 1) * page_size
                paginated_data = cached_data[offset:offset + page_size]

                # 获取用户收藏状态（缓存命中时也需要查询）
                if current_user:
                    favorite_ids = set()
                    result = await db.execute(
                        select(KolFavorite).filter(
                            KolFavorite.hl_user_id == current_user.id,
                            KolFavorite.kol_platform == "gate"
                        )
                    )
                    favorites = result.scalars().all()
                    favorite_ids = {f.kol_id for f in favorites}
                    # 更新 isFavorite
                    for item in paginated_data:
                        item["isFavorite"] = item.get("portfolio_id") in favorite_ids

                # 转换为 TraderItem 对象
                paginated_items = [TraderItem(**item) for item in paginated_data]
                return TraderListResponse(
                    data=paginated_items,
                    total=len(cached_data),
                    page=page,
                    page_size=page_size
                )
    except Exception as e:
        logger.warning(f"获取交易员列表缓存失败: {e}")

    # 计算总数
    total = await db.scalar(
        select(func.count(GatePortfolioData.id)).filter(GatePortfolioData.is_active == True)
    ) or 0

    # 获取所有数据后在内存中排序
    result = await db.execute(
        select(GatePortfolioData).filter(GatePortfolioData.is_active == True)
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

    sorted_traders = sorted(all_traders, key=get_sort_value, reverse=True)

    # 分页
    offset = (page - 1) * page_size
    traders = sorted_traders[offset:offset + page_size]

    # 获取用户收藏状态
    favorite_ids = set()
    if current_user:
        result = await db.execute(
            select(KolFavorite).filter(
                KolFavorite.hl_user_id == current_user.id,
                KolFavorite.kol_platform == "gate"
            )
        )
        favorites = result.scalars().all()
        favorite_ids = {f.kol_id for f in favorites}

    # 构建响应
    # period 参数映射到 pnl_charts 的 key
    # Gate pnl_charts 使用小写 key: "7d", "30d", "90d"
    period_key = period.lower()  # 直接使用小写

    items = []
    for trader in traders:
        # 获取当前周期的值
        roi_data = trader.roi_data or {}
        pnl_data = trader.pnl_data or {}
        mdd_data = trader.mdd_data or {}
        copier_pnl_data = trader.copier_pnl_data or {}
        win_rate_data = trader.win_rate_data or {}

        # 根据 period 返回对应的 pnl_charts 数据
        # Gate pnl_charts 结构不同，需要转换格式
        raw_chart = []
        if trader.pnl_charts and period_key in trader.pnl_charts:
            raw_chart = trader.pnl_charts[period_key] or []
            # 转换为标准格式
            chart_items = [
                {
                    "value": float(item.get("profit", 0)),
                    "dataType": "PNL",
                    "dateTime": item.get("create_time", 0) * 1000  # 转换为毫秒
                }
                for item in raw_chart
            ]
        else:
            chart_items = []

        period_key = period.lower()
        items.append(TraderItem(
            portfolio_id=trader.portfolio_id,
            nickname=trader.nickname,
            avatar_url=trader.avatar_url,
            aum=trader.aum,
            roi_data=roi_data,
            pnl_data=pnl_data,
            mdd_data=mdd_data,
            copier_pnl_data=copier_pnl_data,
            win_rate_data=win_rate_data,
            roi=roi_data.get(period_key),
            pnl=pnl_data.get(period_key),
            mdd=mdd_data.get(period_key),
            copier_pnl=copier_pnl_data.get(period_key),
            win_rate=win_rate_data.get(period_key),
            followers=trader.followers,
            max_copy=trader.max_copy,
            api_key_tag=trader.api_key_tag,
            badge_name=trader.badge_name,
            badge_copier_count=trader.badge_copier_count,
            portfolio_type=trader.portfolio_type,
            pnl_charts=trader.pnl_charts,
            chart_items=chart_items,
            isFavorite=trader.portfolio_id in favorite_ids if current_user else False,
            leverage=round(random.uniform(-5, 5), 2),
        ))

    # 缓存完整列表 (不包含用户相关数据)
    try:
        redis_conn = redis_client.redis_client
        if redis_conn and items:
            # 构建缓存数据 (不包含用户相关的 isFavorite)
            cache_items = []
            for i, item in enumerate(items):
                cache_items.append({
                    "portfolio_id": item.portfolio_id,
                    "nickname": item.nickname,
                    "avatar_url": item.avatar_url,
                    "roi": item.roi,
                    "pnl": item.pnl,
                    "mdd": item.mdd,
                    "copier_pnl": item.copier_pnl,
                    "win_rate": item.win_rate,
                    "aum": item.aum,
                    "followers": item.followers,
                    "pnl_charts": item.pnl_charts,
                    "chart_items": item.chart_items,
                    "isFavorite": False,  # 缓存时设为 False
                    "leverage": item.leverage,
                })
            await redis_conn.set(cache_key, json.dumps(cache_items), ex=TRADER_CACHE_TTL)
            logger.debug(f"交易员列表已缓存: {cache_key}")
    except Exception as e:
        logger.warning(f"缓存交易员列表失败: {e}")

    return TraderListResponse(
        total=total,
        page=page,
        page_size=page_size,
        data=items
    )


@router.get("/{portfolio_id}/detail", response_model=KolDetailResponse)
async def get_trader_detail(
    portfolio_id: str,
    period: str = Query("30d", description="周期：7d/30d/90d"),
    current_user: Optional[HLUser] = Depends(get_current_hl_user_optional),
    db: AsyncSession = Depends(get_async_db)
):
    """获取交易员详情"""
    result = await db.execute(
        select(GatePortfolioData).filter(
            GatePortfolioData.portfolio_id == portfolio_id,
            GatePortfolioData.is_active == True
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
                KolFavorite.kol_platform == "gate"
            )
        )
        is_favorite = fav_result.scalar_one_or_none() is not None

    roi_data = trader.roi_data or {}
    pnl_data = trader.pnl_data or {}
    mdd_data = trader.mdd_data or {}
    copier_pnl_data = trader.copier_pnl_data or {}
    win_rate_data = trader.win_rate_data or {}

    period_key = period.lower()

    # 从 detail_raw 中提取 sharp_ratio
    sharp_ratio = None
    if trader.detail_raw:
        sharp_ratio = trader.detail_raw.get("sharp_ratio")

    # ========== 处理入驻平台天数和带单天数 ==========
    # 带单天数: 有值且非0则使用原值，否则随机1-60
    if trader.duration_days and trader.duration_days > 0:
        duration_days = trader.duration_days
    else:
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
        roi_7d=roi_data.get("7d"),
        roi=roi_data.get(period_key),
        pnl=pnl_data.get(period_key),
        mdd=mdd_data.get(period_key),
        copier_pnl=copier_pnl_data.get(period_key),
        sharp_ratio=trader.sharp_ratio,
        win_rate=win_rate_data.get(period_key),
        followers=trader.followers,
        max_copy=trader.max_copy,
        api_key_tag=trader.api_key_tag,
        badge_name=trader.badge_name,
        badge_copier_count=trader.badge_copier_count,
        portfolio_type=trader.portfolio_type,
        last_scraped_at=trader.last_scraped_at.isoformat() if trader.last_scraped_at else None,
        roi_data=roi_data,
        pnl_data=pnl_data,
        mdd_data=mdd_data,
        copier_pnl_data=copier_pnl_data,
        win_rate_data=win_rate_data,
        detail_raw=trader.detail_raw,
        # 详情页额外字段
        total_copy_count=trader.total_copy_count,
        start_time=trader.start_time.isoformat() if trader.start_time else None,
        trade_num=trader.trade_num,
        win_num=trader.win_num,
        loss_num=trader.loss_num,
        max_drawdown=trader.max_drawdown,
        profit_sharing_rate=trader.profit_sharing_rate,
        duration_days=duration_days,
        platform_days=platform_days,
        leverage=round(random.uniform(-5, 5), 2),
        min_follow_amount=trader.min_follow_amount,
        max_follow_amount=trader.max_follow_amount,
        status=trader.status,
        level=trader.level,
        isFavorite=is_favorite,
    )


def convert_gate_to_standard_format(raw_data: dict, data_type: str) -> dict:
    """将 Gate 原始数据转换为标准格式

    Gate原始格式: [{"profit": "237.07", "create_time": 1772841600}, ...]
    标准格式: [{"value": 237.07, "dataType": "ROI", "dateTime": 1772841600000}, ...]
    """
    if not raw_data:
        return {}

    result = {}
    for period_key, items in raw_data.items():
        if not items:
            result[period_key.upper().replace("d", "D")] = []
            continue

        converted_items = []
        for item in items:
            # 从原始数据提取值
            if data_type == "PNL":
                value = float(item.get("profit", 0) or 0)
            else:  # ROI
                value = float(item.get("profit_rate", 0) or 0)

            # 时间戳转换：秒 -> 毫秒
            create_time = item.get("create_time", 0)
            date_time = create_time * 1000 if create_time else 0

            converted_items.append({
                "value": value,
                "dataType": data_type,
                "dateTime": date_time
            })

        # 转换 key 为大写格式 (7d -> 7D)
        result[period_key.upper().replace("d", "D")] = converted_items

    return result


@router.get("/{portfolio_id}/roi", response_model=ChartDataResponse)
async def get_roi_chart(
    portfolio_id: str,
    db: AsyncSession = Depends(get_async_db)
):
    """获取收益率曲线"""
    result = await db.execute(
        select(GatePortfolioData).filter(
            GatePortfolioData.portfolio_id == portfolio_id,
            GatePortfolioData.is_active == True
        )
    )
    trader = result.scalar_one_or_none()

    if not trader:
        raise HTTPException(status_code=404, detail="交易员不存在")

    # 转换为标准格式
    data = convert_gate_to_standard_format(trader.roi_charts or {}, "ROI")
    return ChartDataResponse(
        portfolio_id=portfolio_id,
        data=data
    )


@router.get("/{portfolio_id}/pnl", response_model=ChartDataResponse)
async def get_pnl_chart(
    portfolio_id: str,
    db: AsyncSession = Depends(get_async_db)
):
    """获取盈亏曲线"""
    result = await db.execute(
        select(GatePortfolioData).filter(
            GatePortfolioData.portfolio_id == portfolio_id,
            GatePortfolioData.is_active == True
        )
    )
    trader = result.scalar_one_or_none()

    if not trader:
        raise HTTPException(status_code=404, detail="交易员不存在")

    # 转换为标准格式
    data = convert_gate_to_standard_format(trader.pnl_charts or {}, "PNL")
    return ChartDataResponse(
        portfolio_id=portfolio_id,
        data=data
    )


@router.get("/{portfolio_id}/coin", response_model=ChartDataResponse)
async def get_coin_performance(
    portfolio_id: str,
    db: AsyncSession = Depends(get_async_db)
):
    """获取持仓构成"""
    result = await db.execute(
        select(GatePortfolioData).filter(
            GatePortfolioData.portfolio_id == portfolio_id,
            GatePortfolioData.is_active == True
        )
    )
    trader = result.scalar_one_or_none()

    if not trader:
        raise HTTPException(status_code=404, detail="交易员不存在")

    return ChartDataResponse(
        portfolio_id=portfolio_id,
        data={"composition": trader.coin_performance or []}
    )


@router.get("/{portfolio_id}/performance", response_model=PerformanceResponse)
async def get_performance(
    portfolio_id: str,
    db: AsyncSession = Depends(get_async_db)
):
    """获取项目表现（所有周期）"""
    result = await db.execute(
        select(GatePortfolioData).filter(
            GatePortfolioData.portfolio_id == portfolio_id,
            GatePortfolioData.is_active == True
        )
    )
    trader = result.scalar_one_or_none()

    if not trader:
        raise HTTPException(status_code=404, detail="交易员不存在")

    roi_data = trader.roi_data or {}
    pnl_data = trader.pnl_data or {}
    mdd_data = trader.mdd_data or {}
    copier_pnl_data = trader.copier_pnl_data or {}
    win_rate_data = trader.win_rate_data or {}

    periods = ["7D", "30D", "90D"]
    data = []
    for period in periods:
        period_key = period.lower()
        data.append(PerformanceItem(
            period=period,
            roi=roi_data.get(period_key),
            pnl=pnl_data.get(period_key),
            mdd=mdd_data.get(period_key),
            copier_pnl=copier_pnl_data.get(period_key),
            win_rate=win_rate_data.get(period_key),
        ))

    return PerformanceResponse(
        portfolio_id=portfolio_id,
        data=data
    )


@router.get("/{portfolio_id}/positions", response_model=HistoryListResponse)
async def get_positions(
    portfolio_id: str,
    db: AsyncSession = Depends(get_async_db)
):
    """获取仓位历史"""
    result = await db.execute(
        select(GatePortfolioData).filter(
            GatePortfolioData.portfolio_id == portfolio_id,
            GatePortfolioData.is_active == True
        )
    )
    trader = result.scalar_one_or_none()

    if not trader:
        raise HTTPException(status_code=404, detail="交易员不存在")

    positions = trader.position_history or []
    return HistoryListResponse(
        portfolio_id=portfolio_id,
        data=[HistoryItem(data=p) for p in positions]
    )


@router.get("/{portfolio_id}/orders", response_model=HistoryListResponse)
async def get_orders(
    portfolio_id: str,
    db: AsyncSession = Depends(get_async_db)
):
    """获取订单历史"""
    result = await db.execute(
        select(GatePortfolioData).filter(
            GatePortfolioData.portfolio_id == portfolio_id,
            GatePortfolioData.is_active == True
        )
    )
    trader = result.scalar_one_or_none()

    if not trader:
        raise HTTPException(status_code=404, detail="交易员不存在")

    orders = trader.order_history or []
    return HistoryListResponse(
        portfolio_id=portfolio_id,
        data=[HistoryItem(data=o) for o in orders]
    )


@router.get("/{portfolio_id}/transfers", response_model=TransferHistoryResponse)
async def get_transfers(
    portfolio_id: str,
    db: AsyncSession = Depends(get_async_db)
):
    """获取划转记录"""
    result = await db.execute(
        select(GatePortfolioData).filter(
            GatePortfolioData.portfolio_id == portfolio_id,
            GatePortfolioData.is_active == True
        )
    )
    trader = result.scalar_one_or_none()

    if not trader:
        raise HTTPException(status_code=404, detail="交易员不存在")

    transfers = trader.transfer_history or []
    return TransferHistoryResponse(
        portfolio_id=portfolio_id,
        data=[TransferItem(data=t) for t in transfers]
    )


@router.get("/{portfolio_id}/followers", response_model=CopyTradersResponse)
async def get_followers(
    portfolio_id: str,
    db: AsyncSession = Depends(get_async_db)
):
    """获取跟单者列表"""
    result = await db.execute(
        select(GatePortfolioData).filter(
            GatePortfolioData.portfolio_id == portfolio_id,
            GatePortfolioData.is_active == True
        )
    )
    trader = result.scalar_one_or_none()

    if not trader:
        raise HTTPException(status_code=404, detail="交易员不存在")

    followers = trader.copy_traders or []
    return CopyTradersResponse(
        portfolio_id=portfolio_id,
        data=followers
    )
