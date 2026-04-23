"""
Hyperliquid 钱包管理 API 端点
"""

import asyncio
import json
import random
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, or_, select

from app.api.endpoints.auth import get_current_admin_user
from app.api.endpoints.hyperliquid_auth import get_current_hl_user, get_current_hl_user_optional
from app.core.database import get_async_db
from app.core.redis_client import redis_client
from app.models.hyperliquid_models import HLUser, HLWallet, WalletCategory
from app.models.kol_favorite import KolFavorite
from app.models.models import User
from app.services.hyperliquid.trading.hyperliquid_service import HyperliquidService
from app.services.shared.cache_service import cache_service
from app.utils.logger import setup_logger
from app.utils.tag_translations import translate_tags

logger = setup_logger(__name__)
router = APIRouter()

# ==================== Pydantic 模型 ====================


class TimeWindowStats(BaseModel):
    """时间窗口统计"""

    pnl: Optional[float] = None
    roi: Optional[float] = None
    volume: Optional[float] = None
    winRate: Optional[float] = None
    longPnl: Optional[float] = None
    shortPnl: Optional[float] = None
    totalTrades: Optional[int] = None
    longTrades: Optional[int] = None
    shortTrades: Optional[int] = None
    longWins: Optional[int] = None
    shortWins: Optional[int] = None


class PositionDetail(BaseModel):
    """持仓详情"""

    coin: str  # 币种
    pnl: float  # 未实现盈亏
    size: str  # 持仓数量
    leverage: Optional[float] = None  # 杠杆率
    entryPx: Optional[str] = None  # 开仓价格
    positionValue: Optional[str] = None  # 持仓价值
    marginUsed: Optional[str] = None  # 保证金
    marginRatio: Optional[float] = None  # 保证金比率
    markPrice: Optional[str] = None  # 标记价格
    liquidationPrice: Optional[str] = None  # 强平价格
    roe: Optional[float] = None  # 投资回报率 (ROE%)
    crossMargin: Optional[bool] = None  # 是否全仓
    kolAvatars: Optional[List[str]] = None  # 跟单对象头像列表


class ClosedPosition(BaseModel):
    """已平仓详情"""

    coin: str
    pnl: float  # 已实现盈亏
    trades: Optional[int] = None
    winTrades: Optional[int] = None
    winRate: Optional[float] = None
    fee: Optional[float] = None


class WalletResponse(BaseModel):
    """钱包响应模型（新版 - 多周期数据）"""

    address: str
    displayAddress: str
    category: Optional[str] = None
    tags: List[str] = []  # 中文标签（已翻译）

    # 基础统计（从stats字段读取，根据time_window参数选择stats_24h/7d/30d/all）
    totalPnl: Optional[float] = None  # 已实现盈亏
    longPnl: Optional[float] = None  # 多单盈亏
    shortPnl: Optional[float] = None  # 空单盈亏
    roi: Optional[float] = None  # 收益率
    accountValue: Optional[float] = None  # 账户余额
    leverage: Optional[float] = None  # 平均杠杆

    # 胜率相关
    winRate: Optional[float] = None
    longWinRate: Optional[float] = None
    shortWinRate: Optional[float] = None
    totalTrades: Optional[int] = None  # 总笔数
    longTrades: Optional[int] = None
    shortTrades: Optional[int] = None
    longWins: Optional[int] = None
    shortWins: Optional[int] = None
    profitableTrades: Optional[int] = None  # 盈利笔数

    # 账户相关
    marginUsed: Optional[float] = None  # 保证金占用
    marginRatio: Optional[float] = None  # 保证金率
    withdrawable: Optional[float] = None  # 可提现
    volumeCapitalRatio: Optional[float] = None  # 交易量/本金
    totalFee: Optional[float] = None  # 总手续费

    # 持仓相关
    positionsDetail: Optional[List[PositionDetail]] = None  # 持仓列表
    positions: Optional[int] = None  # 持仓数量（新字段）
    positionsCoinCount: Optional[int] = None  # 持仓数（向后兼容，已废弃）
    closedPositions: Optional[List[ClosedPosition]] = None  # 已平仓列表

    # 收益率图表（永续合约PnL历史）- 前端使用chartData*字段
    chartData: Optional[List[Any]] = None  # [[timestamp, pnl], ...] 前端主字段
    chartData24h: Optional[List[Any]] = None
    chartData7d: Optional[List[Any]] = None
    chartData30d: Optional[List[Any]] = None
    # 兼容字段：同时支持roiChart*命名
    roiChart24h: Optional[List[Any]] = None
    roiChart7d: Optional[List[Any]] = None
    roiChart30d: Optional[List[Any]] = None
    roiChartAll: Optional[List[Any]] = None

    # 其他
    vlmAll: Optional[float] = None  # 全时段交易量
    perpVlmAll: Optional[float] = None  # 永续合约交易量
    lastSyncAt: Optional[str] = None


class WalletListResponse(BaseModel):
    """钱包列表响应"""

    success: bool
    data: List[WalletResponse]
    total: int
    page: Optional[int] = None
    limit: Optional[int] = None
    timestamp: int
    duration: Optional[int] = None


class AddWalletRequest(BaseModel):
    """添加钱包请求"""

    address: str = Field(..., min_length=42, max_length=42, description="钱包地址（42字符）")
    category: str = Field(default="recommended", description="分类：all/recommended/kol_vc")
    tags: List[str] = Field(default_factory=list, description="标签列表")


class UpdateWalletRequest(BaseModel):
    """更新钱包请求"""

    category: Optional[str] = Field(None, description="分类")
    tags: Optional[List[str]] = Field(None, description="标签列表")
    is_active: Optional[bool] = Field(None, description="是否激活")


class SmartMoneyWalletRequest(BaseModel):
    """聪明钱钱包新增/更新请求"""

    address: str = Field(..., min_length=42, max_length=42, description="钱包地址（42字符）")
    category: str = Field(..., description="分类：recommended/kol_vc")


class SmartMoneyWalletBatchRequest(BaseModel):
    """聪明钱钱包批量新增请求"""

    addresses: List[str] = Field(..., min_length=1, description="钱包地址列表")
    category: str = Field(..., description="分类：recommended/kol_vc")


class SmartMoneyWalletResponse(BaseModel):
    """聪明钱钱包响应"""

    id: int
    address: str
    display_address: str
    category: str
    category_label: str
    account_value: float
    total_pnl: float
    roi: float
    is_active: bool
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class SmartMoneyWalletListResponse(BaseModel):
    """聪明钱钱包列表响应"""

    success: bool
    data: List[SmartMoneyWalletResponse]
    total: int
    page: int
    limit: int


class SmartMoneyWalletBatchResponse(BaseModel):
    """聪明钱钱包批量新增响应"""

    success: bool
    message: str
    total: int
    created_count: int
    updated_count: int
    unchanged_count: int
    invalid_addresses: List[str]


SMART_MONEY_CATEGORIES = [WalletCategory.RECOMMENDED.value, WalletCategory.KOL_VC.value]


def _normalize_wallet_address(address: str) -> str:
    normalized = (address or "").strip().lower()
    if not normalized.startswith("0x") or len(normalized) != 42:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="无效的钱包地址格式")
    return normalized


def _normalize_wallet_category(category: str) -> str:
    normalized = (category or "").strip().upper()
    if normalized not in SMART_MONEY_CATEGORIES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="钱包类型仅支持 recommended 或 kol_vc")
    return normalized


def _wallet_category_label(category: Optional[str]) -> str:
    mapping = {
        WalletCategory.RECOMMENDED.value: "推荐钱包",
        WalletCategory.KOL_VC.value: "KOL钱包",
        WalletCategory.ALL.value: "全部钱包",
    }
    return mapping.get((category or "").upper(), category or "-")


def _extract_wallet_metric(stats: Any, *keys: str) -> float:
    payload = stats or {}
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except Exception:
            payload = {}

    for key in keys:
        value = payload.get(key) if isinstance(payload, dict) else None
        if value is not None:
            try:
                return float(value)
            except (TypeError, ValueError):
                continue
    return 0.0


def _build_smart_wallet_response(wallet: HLWallet) -> SmartMoneyWalletResponse:
    stats = wallet.stats_all or wallet.stats_30d or wallet.stats_7d or wallet.stats_24h or {}
    return SmartMoneyWalletResponse(
        id=wallet.id,
        address=wallet.address,
        display_address=wallet.display_address or wallet.address,
        category=(wallet.category or WalletCategory.ALL.value).upper(),
        category_label=_wallet_category_label(wallet.category),
        account_value=_extract_wallet_metric(stats, "accountValue", "account_value"),
        total_pnl=_extract_wallet_metric(stats, "pnl", "total_realized_pnl"),
        roi=_extract_wallet_metric(stats, "roi"),
        is_active=bool(wallet.is_active),
        created_at=wallet.created_at.isoformat() if wallet.created_at else None,
        updated_at=wallet.updated_at.isoformat() if wallet.updated_at else None,
    )


def _collect_normalized_wallet_addresses(addresses: List[str]) -> tuple[List[str], List[str]]:
    normalized_addresses: List[str] = []
    invalid_addresses: List[str] = []
    seen = set()

    for raw_address in addresses:
        candidate = (raw_address or "").strip().lower()
        if not candidate:
            continue
        if not candidate.startswith("0x") or len(candidate) != 42:
            invalid_addresses.append(raw_address)
            continue
        if candidate in seen:
            continue
        seen.add(candidate)
        normalized_addresses.append(candidate)

    return normalized_addresses, invalid_addresses


class DiscoverWalletsRequest(BaseModel):
    """发现钱包请求"""

    page: int = Field(1, ge=1, description="页码")
    limit: int = Field(20, ge=1, le=100, description="每页数量")
    category: Optional[str] = Field(None, description="分类过滤: all/recommended/kol_vc")
    sort_by: str = Field("total_realized_pnl", description="排序字段")
    sort_order: str = Field("desc", description="排序方向: asc/desc")
    time_window: Optional[str] = Field("allTime", description="时间维度: day/week/month/allTime")
    fetch_realtime: bool = Field(False, description="是否实时获取详细数据")


@router.get("/admin/smart-wallets", response_model=SmartMoneyWalletListResponse)
async def list_admin_smart_wallets(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    search: Optional[str] = Query(None, description="钱包地址搜索"),
    category: Optional[str] = Query(None, description="类型过滤：recommended/kol_vc"),
    current_admin: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db),
):
    """管理员查询聪明钱钱包列表。"""
    del current_admin

    normalized_category = _normalize_wallet_category(category) if category else None
    offset = (page - 1) * limit

    conditions = [HLWallet.category.in_(SMART_MONEY_CATEGORIES)]
    if search:
        search_keyword = f"%{search.strip().lower()}%"
        conditions.append(
            or_(
                func.lower(HLWallet.address).like(search_keyword),
                func.lower(func.coalesce(HLWallet.display_address, "")).like(search_keyword),
            )
        )
    if normalized_category:
        conditions.append(HLWallet.category == normalized_category)

    total_stmt = select(func.count(HLWallet.id)).where(*conditions)
    total = int((await db.execute(total_stmt)).scalar() or 0)

    stmt = (
        select(HLWallet)
        .where(*conditions)
        .order_by(HLWallet.updated_at.desc(), HLWallet.created_at.desc(), HLWallet.id.desc())
        .offset(offset)
        .limit(limit)
    )
    wallets = (await db.execute(stmt)).scalars().all()

    return SmartMoneyWalletListResponse(
        success=True,
        data=[_build_smart_wallet_response(wallet) for wallet in wallets],
        total=total,
        page=page,
        limit=limit,
    )


@router.post("/admin/smart-wallets/batch", response_model=SmartMoneyWalletBatchResponse)
async def create_admin_smart_wallets_batch(
    request: SmartMoneyWalletBatchRequest,
    current_admin: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db),
):
    """管理员批量新增聪明钱钱包；已存在的钱包按需更新类型。"""
    category = _normalize_wallet_category(request.category)
    addresses, invalid_addresses = _collect_normalized_wallet_addresses(request.addresses)

    if not addresses:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="没有可用的钱包地址")

    try:
        result = await db.execute(select(HLWallet).where(func.lower(HLWallet.address).in_(addresses)))
        existing_wallets = result.scalars().all()
        existing_map = {wallet.address.lower(): wallet for wallet in existing_wallets}

        created_count = 0
        updated_count = 0
        unchanged_count = 0

        for address in addresses:
            wallet = existing_map.get(address)
            if wallet:
                old_category = (wallet.category or WalletCategory.ALL.value).upper()
                wallet.is_active = True
                if not wallet.display_address:
                    wallet.display_address = f"{address[:6]}...{address[-4:]}"
                if old_category != category:
                    wallet.category = category
                    updated_count += 1
                else:
                    unchanged_count += 1
                continue

            db.add(
                HLWallet(
                    address=address,
                    display_address=f"{address[:6]}...{address[-4:]}",
                    category=category,
                    is_active=True,
                    data_source="manual",
                )
            )
            created_count += 1

        await db.commit()

        logger.info(
            "管理员 %s 批量处理聪明钱钱包: total=%s created=%s updated=%s unchanged=%s invalid=%s",
            current_admin.username,
            len(addresses),
            created_count,
            updated_count,
            unchanged_count,
            len(invalid_addresses),
        )

        return SmartMoneyWalletBatchResponse(
            success=True,
            message="批量处理完成",
            total=len(addresses),
            created_count=created_count,
            updated_count=updated_count,
            unchanged_count=unchanged_count,
            invalid_addresses=invalid_addresses,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"批量新增聪明钱钱包失败: {e}")
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"批量新增聪明钱钱包失败: {str(e)}")


@router.put("/admin/smart-wallets/{address}")
async def update_admin_smart_wallet(
    address: str,
    request: SmartMoneyWalletRequest,
    current_admin: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db),
):
    """管理员更新聪明钱钱包类型。"""
    normalized_address = _normalize_wallet_address(address)
    category = _normalize_wallet_category(request.category)

    try:
        result = await db.execute(select(HLWallet).where(func.lower(HLWallet.address) == normalized_address))
        wallet = result.scalar_one_or_none()
        if not wallet:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="钱包不存在")

        wallet.category = category
        wallet.is_active = True
        await db.commit()
        await db.refresh(wallet)

        logger.info("管理员 %s 修改聪明钱钱包类型: %s -> %s", current_admin.username, normalized_address[:8], category)
        return {
            "success": True,
            "message": "钱包类型更新成功",
            "data": _build_smart_wallet_response(wallet).model_dump(),
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"更新聪明钱钱包失败: {e}")
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"更新聪明钱钱包失败: {str(e)}")


@router.delete("/admin/smart-wallets/{address}")
async def delete_admin_smart_wallet(
    address: str,
    current_admin: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db),
):
    """管理员从聪明钱管理中移除钱包。"""
    normalized_address = _normalize_wallet_address(address)

    try:
        result = await db.execute(select(HLWallet).where(func.lower(HLWallet.address) == normalized_address))
        wallet = result.scalar_one_or_none()
        if not wallet:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="钱包不存在")

        wallet.category = WalletCategory.ALL.value
        await db.commit()

        logger.info("管理员 %s 移除聪明钱钱包: %s", current_admin.username, normalized_address[:8])
        return {"success": True, "message": "已从聪明钱管理移除"}

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"移除聪明钱钱包失败: {e}")
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"移除聪明钱钱包失败: {str(e)}")


class WalletResponseV2(BaseModel):
    """钱包响应（V2 版本，包含多周期数据）"""

    address: str
    displayAddress: str
    category: Optional[str] = None
    tags: List[str] = []

    # ==================== 列表已有的字段（详情接口全带） ====================
    totalPnl: Optional[float] = None  # 已实现盈亏
    longPnl: Optional[float] = None  # 多单盈亏
    shortPnl: Optional[float] = None  # 空单盈亏
    roi: Optional[float] = None  # 收益率
    accountValue: Optional[float] = None  # 账户余额
    leverage: Optional[float] = None  # 平均杠杆

    # 胜率相关
    winRate: Optional[float] = None
    longWinRate: Optional[float] = None
    shortWinRate: Optional[float] = None
    totalTrades: Optional[int] = None  # 总笔数
    longTrades: Optional[int] = None
    shortTrades: Optional[int] = None
    longWins: Optional[int] = None
    shortWins: Optional[int] = None
    profitableTrades: Optional[int] = None  # 盈利笔数

    # 账户相关
    marginUsed: Optional[float] = None  # 保证金占用
    marginRatio: Optional[float] = None  # 保证金率
    withdrawable: Optional[float] = None  # 可提现
    volumeCapitalRatio: Optional[float] = None  # 交易量/本金
    totalFee: Optional[float] = None  # 总手续费

    # 持仓相关
    positionsDetail: Optional[List[PositionDetail]] = None  # 持仓列表
    positions: Optional[int] = None  # 持仓数量
    positionsCoinCount: Optional[int] = None  # 持仓数（向后兼容）
    closedPositions: Optional[List[ClosedPosition]] = None  # 已平仓列表

    # 收益率图表
    chartData: Optional[List[Any]] = None
    chartData24h: Optional[List[Any]] = None
    chartData7d: Optional[List[Any]] = None
    chartData30d: Optional[List[Any]] = None
    roiChart24h: Optional[List[Any]] = None
    roiChart7d: Optional[List[Any]] = None
    roiChart30d: Optional[List[Any]] = None
    roiChartAll: Optional[List[Any]] = None

    # 其他
    vlmAll: Optional[float] = None  # 全时段交易量
    perpVlmAll: Optional[float] = None  # 永续合约交易量
    lastSyncAt: Optional[str] = None

    # ==================== V2 新增字段 ====================
    # 多周期盈亏
    pnl7d: Optional[float] = None
    pnl30d: Optional[float] = None
    pnlAll: Optional[float] = None

    # 分析字段
    lastActionTime: Optional[str] = None
    lastAction: Optional[str] = None
    lastActionCoin: Optional[str] = None
    preference: Optional[str] = None
    maxDrawdown: Optional[float] = None  # 最大回撤金额（美元）
    maxDrawdownPercent: Optional[float] = None  # 最大回撤百分比（%）
    maxDrawdownRange: Optional[str] = None  # 最大回撤区间（格式: "YYYY-MM-DD ~ YYYY-MM-DD"）
    maxDrawdownAmountRange: Optional[str] = None  # 最大回撤金额区间

    # ==================== Binance 统一格式字段 ====================
    # 统一字段名
    nickname: Optional[str] = None
    aum: Optional[float] = None
    pnl: Optional[float] = None
    win_rate: Optional[float] = None

    # 多周期数据 (Dict 值可以为 null)
    roi_data: Optional[Dict[str, Optional[float]]] = None
    pnl_data: Optional[Dict[str, Optional[float]]] = None
    mdd_data: Optional[Dict[str, Optional[float]]] = None
    win_rate_data: Optional[Dict[str, Optional[float]]] = None

    # 扩展字段 (Binance 有但 Hyperliquid 无数据的字段)
    followers: Optional[int] = None
    max_copy: Optional[int] = None
    copier_pnl: Optional[float] = None
    api_key_tag: Optional[str] = None
    badge_name: Optional[str] = None
    badge_copier_count: Optional[int] = None
    portfolio_type: Optional[str] = None
    sharp_ratio: Optional[float] = None

    # 收藏状态
    isFavorite: Optional[bool] = None

    # 雷达评分
    radarScoreTotal: Optional[float] = None


class WalletListResponseV2(BaseModel):
    """钱包列表响应（V2 版本）"""

    success: bool
    data: List[WalletResponseV2]
    total: int
    timestamp: int


# ==================== API 端点 ====================


@router.get("/leaderboard", response_model=WalletListResponseV2)
async def get_leaderboard(
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(20, ge=1, le=100, description="每页数量"),
    period: str = Query("7d", description="周期: 24h/7d/30d/90d"),
    sort_by: str = Query("roi", description="排序字段: pnl/win_rate/aum/roi/long_pnl/short_pnl/total_trades"),
    order: str = Query("desc", description="排序方向: asc/desc"),
    current_user: Optional[HLUser] = Depends(get_current_hl_user_optional),
    db: AsyncSession = Depends(get_async_db),
):
    """获取Hyperliquid排行榜 - 参数与 Binance 统一"""
    start_time = time.time()

    # 验证周期
    valid_periods = ["24h", "7d", "30d", "90d"]
    if period not in valid_periods:
        period = "7d"

    # 验证排序字段
    valid_sort_fields = ["pnl", "win_rate", "aum", "roi", "long_pnl", "short_pnl", "total_trades"]
    if sort_by not in valid_sort_fields:
        sort_by = "roi"

    try:
        offset = (page - 1) * page_size
        logger.info(
            f"获取排行榜: page={page}, page_size={page_size}, period={period}, sort_by={sort_by}, order={order}"
        )

        service = HyperliquidService(db)
        wallets, total_count = await service.get_wallets_v2(
            period=period,
            sort_by=sort_by,
            order=order,
            limit=page_size,
            offset=offset,
            hl_user_id=current_user.id if current_user else None,
            min_aum=10000,  # 排行榜保留资产门槛
        )

        duration = int((time.time() - start_time) * 1000)
        logger.debug(f"排行榜获取成功: {len(wallets)} 个钱包（总计 {total_count}），耗时 {duration}ms")

        return {
            "success": True,
            "data": wallets,
            "total": total_count,
            "page": page,
            "page_size": page_size,
            "timestamp": int(time.time() * 1000),
            "duration": duration,
        }

    except Exception as e:
        logger.exception(f"获取排行榜失败: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"获取排行榜失败: {str(e)}")


@router.post("/discover", response_model=WalletListResponse)
async def discover_wallets(
    request: DiscoverWalletsRequest,
    current_user: Optional[HLUser] = Depends(get_current_hl_user_optional),
    db: AsyncSession = Depends(get_async_db),
):
    """发现钱包（1小时缓存）"""
    start_time = time.time()

    try:
        vip_only_categories = ["recommended", "kol_vc"]
        if request.category in vip_only_categories:
            if not current_user or not current_user.is_premium:
                duration = int((time.time() - start_time) * 1000)
                return {
                    "success": True,
                    "data": [],
                    "total": 0,
                    "page": request.page,
                    "limit": request.limit,
                    "timestamp": int(time.time() * 1000),
                    "duration": duration,
                    "message": "此分类仅对VIP用户开放",
                }

        offset = (request.page - 1) * request.limit

        is_vip = current_user and current_user.is_premium

        # 构建缓存 key（包含所有影响结果的参数）
        cache_key = f"{request.category or 'all'}:{request.sort_by}:{request.sort_order}:{request.time_window}:{is_vip}:{offset}:{request.limit}"

        async def _fetch_wallets():
            service = HyperliquidService(db)
            return await service.get_wallets(
                category=request.category,
                limit=request.limit,
                offset=offset,
                sort_by=request.sort_by,
                sort_order=request.sort_order,
                time_window=request.time_window,
                fetch_realtime=request.fetch_realtime,
                is_vip=is_vip,
            )

        # 只有非实时请求才使用缓存
        if request.fetch_realtime:
            wallets, total_count = await _fetch_wallets()
        else:
            wallets, total_count = await cache_service.get_or_fetch_tuple(
                cache_type='wallet_discover',
                key=cache_key,
                fetch_func=_fetch_wallets
            )

        duration = int((time.time() - start_time) * 1000)

        return {
            "success": True,
            "data": wallets,
            "total": total_count,
            "page": request.page,
            "limit": request.limit,
            "timestamp": int(time.time() * 1000),
            "duration": duration,
        }

    except Exception as e:
        logger.exception(f"发现钱包失败: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"发现钱包失败: {str(e)}")


@router.get("/recommended", response_model=WalletListResponse)
async def get_recommended_wallets(
    limit: int = Query(20, ge=1, le=100),
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """获取推荐钱包（限VIP用户）"""
    start_time = time.time()

    if not current_user.is_premium:
        duration = int((time.time() - start_time) * 1000)
        return {
            "success": True,
            "data": [],
            "total": 0,
            "timestamp": int(time.time() * 1000),
            "duration": duration,
            "message": "此功能仅对VIP用户开放",
        }

    try:
        service = HyperliquidService(db)
        wallets, total_count = await service.get_wallets(
            category="recommended", limit=limit, offset=0, sort_by="total_pnl", sort_order="desc"
        )

        duration = int((time.time() - start_time) * 1000)

        return {
            "success": True,
            "data": wallets,
            "total": total_count,
            "timestamp": int(time.time() * 1000),
            "duration": duration,
        }

    except Exception as e:
        logger.exception(f"获取推荐钱包失败: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"获取推荐钱包失败: {str(e)}")


@router.post("/{address}/detail")
async def get_wallet_detail(address: str, fetch_realtime: bool = Query(True), db: AsyncSession = Depends(get_async_db)):
    """获取钱包详情"""
    start_time = time.time()

    try:
        if not address.startswith("0x") or len(address) != 42:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="无效的钱包地址格式")

        address_lower = address.lower()

        result = await db.execute(select(HLWallet).filter(HLWallet.address == address_lower))
        wallet = result.scalar_one_or_none()

        if not wallet:
            logger.debug(f"数据库无钱包 {address_lower[:10]}... 尝试从Hyperliquid获取")
            try:
                service = HyperliquidService(db)
                wallet = await service.get_or_create_wallet(address_lower)
            except Exception as e:
                logger.warning(f"无法获取钱包数据: {e}")

        if not wallet:
            duration = int((time.time() - start_time) * 1000)
            return {
                "success": True,
                "address": address_lower,
                "displayAddress": f"{address_lower[:6]}...{address_lower[-4:]}",
                "tags": ["无标签"],
                "historicalAvgLeverage": 0,
                "pnlHistoryAll": [],
                "pnlHistory24h": [],
                "pnlHistory7d": [],
                "pnlHistory30d": [],
                "perpPnlHistoryAll": [],
                "perpPnlHistory24h": [],
                "perpPnlHistory7d": [],
                "perpPnlHistory30d": [],
                "accountValueHistoryAll": [],
                "accountValueHistory24h": [],
                "accountValueHistory7d": [],
                "accountValueHistory30d": [],
                "perpAccountValueHistoryAll": [],
                "perpAccountValueHistory24h": [],
                "perpAccountValueHistory7d": [],
                "perpAccountValueHistory30d": [],
                "chartData": [],
                "chartData24h": [],
                "chartData7d": [],
                "chartData30d": [],
                "duration": duration,
            }

        duration = int((time.time() - start_time) * 1000)

        stats = {}
        if wallet.stats_all:
            try:
                stats = json.loads(wallet.stats_all) if isinstance(wallet.stats_all, str) else wallet.stats_all
            except:
                stats = {}

        user_state = stats.get("hyper_user_state", {})

        account_value = float(user_state.get("cross_margin_summary_total_ntl_pos", 0) or 0)
        if account_value == 0:
            account_value = float(user_state.get("margin_summary_account_value", 0) or 0)

        asset_positions = user_state.get("asset_positions", [])
        positions_detail = []
        total_position_value = 0
        long_position_count = 0
        short_position_count = 0

        for pos in asset_positions:
            position = pos.get("position", {})
            coin = position.get("coin", "")
            leverage_info = position.get("leverage", {})
            leverage_value = float(leverage_info.get("value", 0) or 0)
            position_value = float(position.get("positionValue", 0) or 0)
            size_str = position.get("szi", "0")
            size = float(size_str) if size_str else 0

            abs_position_value = abs(position_value)
            total_position_value += abs_position_value

            if size > 0:
                long_position_count += 1
            elif size < 0:
                short_position_count += 1

            # 计算 ROE: 未实现盈亏 / 保证金 * 100
            margin_used_val = float(position.get("marginUsed", 0) or 0)
            pnl_val = float(position.get("unrealizedPnl", 0) or 0)
            roe_val = (pnl_val / margin_used_val * 100) if margin_used_val > 0 else 0

            # 计算保证金比率
            margin_ratio_val = (margin_used_val / position_value * 100) if position_value > 0 else 0

            positions_detail.append(
                {
                    "coin": coin,
                    "pnl": pnl_val,
                    "size": size_str,
                    "leverage": leverage_value,
                    "entryPx": position.get("entryPx", "0"),
                    "positionValue": str(position_value),
                    "marginUsed": position.get("marginUsed", "0"),
                    "marginRatio": round(margin_ratio_val, 2),
                    "crossMargin": leverage_info.get("type") == "cross",
                    "markPrice": position.get("markPx", "0"),
                    "liquidationPrice": position.get("liquidationPx"),
                    "roe": round(roe_val, 2),
                }
            )

        historical_avg_leverage = float(user_state.get("asset_positions_avg_leverage", 0) or 0)

        long_exposure = 0
        short_exposure = 0
        for pos in positions_detail:
            pos_value = abs(float(pos.get("positionValue", 0) or 0))
            if float(pos.get("size", 0) or 0) > 0:
                long_exposure += pos_value
            elif float(pos.get("size", 0) or 0) < 0:
                short_exposure += pos_value

        raw_tags = stats.get("hyperx_tags", []) or stats.get("tags", []) or []
        tags = translate_tags(raw_tags)

        history_performance_data = []
        if wallet.history_performance:
            try:
                if isinstance(wallet.history_performance, str):
                    history_raw = json.loads(wallet.history_performance)
                else:
                    history_raw = wallet.history_performance

                if isinstance(history_raw, list):
                    for trade in history_raw:
                        if not trade or not isinstance(trade, dict):
                            continue

                        try:
                            formatted_trade = {
                                "openTime": trade.get("ui_start_time", ""),
                                "closeTime": trade.get("ui_end_time", ""),
                                "market": trade.get("coin", ""),
                                "direction": trade.get("direction", ""),
                                "totalVolume": float(trade.get("volume_usd", 0)),
                                "maxPosition": abs(float(trade.get("largest_position", 0))),
                                "pnl": float(trade.get("realized_pnl", 0)),
                                "holdingTime": int((trade.get("end_time", 0) - trade.get("start_time", 0)) / 1000)
                                if trade.get("end_time") and trade.get("start_time")
                                else 0,
                                "fee": float(trade.get("fee", 0)),
                                "tradeCount": int(trade.get("trade_count", 0)),
                                "openPrice": float(trade.get("open_avg_price", 0)),
                                "closePrice": float(trade.get("close_avg_price", 0)),
                                "roi": (
                                    float(trade.get("realized_pnl", 0))
                                    / (
                                        abs(float(trade.get("largest_position", 1)))
                                        * float(trade.get("open_avg_price", 1))
                                    )
                                )
                                * 100
                                if trade.get("largest_position") and trade.get("open_avg_price")
                                else 0,
                                "isCompleted": bool(trade.get("current_trade_is_completed", 0)),
                            }
                            history_performance_data.append(formatted_trade)
                        except (ValueError, TypeError, ZeroDivisionError) as e:
                            logger.warning(f"跳过无效的历史交易记录: {e}")
                            continue
            except Exception as e:
                logger.warning(f"解析历史战绩数据失败: {e}")

        pnl_all_data = wallet.pnl_history_all or []
        pnl_24h_data = wallet.pnl_history_24h or []
        pnl_7d_data = wallet.pnl_history_7d or []
        pnl_30d_data = wallet.pnl_history_30d or []

        perp_pnl_all_data = wallet.perp_pnl_history_all or []
        perp_pnl_24h_data = wallet.perp_pnl_history_24h or []
        perp_pnl_7d_data = wallet.perp_pnl_history_7d or []
        perp_pnl_30d_data = wallet.perp_pnl_history_30d or []

        account_value_all_data = wallet.account_value_history_all or []
        account_value_24h_data = wallet.account_value_history_24h or []
        account_value_7d_data = wallet.account_value_history_7d or []
        account_value_30d_data = wallet.account_value_history_30d or []

        perp_account_value_all_data = wallet.perp_account_value_history_all or []
        perp_account_value_24h_data = wallet.perp_account_value_history_24h or []
        perp_account_value_7d_data = wallet.perp_account_value_history_7d or []
        perp_account_value_30d_data = wallet.perp_account_value_history_30d or []

        return {
            "success": True,
            "address": wallet.address,
            "displayAddress": wallet.display_address or f"{wallet.address[:6]}...{wallet.address[-4:]}",
            "tags": tags,
            "historicalAvgLeverage": historical_avg_leverage,
            "pnlHistoryAll": pnl_all_data,
            "pnlHistory24h": pnl_24h_data,
            "pnlHistory7d": pnl_7d_data,
            "pnlHistory30d": pnl_30d_data,
            "perpPnlHistoryAll": perp_pnl_all_data,
            "perpPnlHistory24h": perp_pnl_24h_data,
            "perpPnlHistory7d": perp_pnl_7d_data,
            "perpPnlHistory30d": perp_pnl_30d_data,
            "accountValueHistoryAll": account_value_all_data,
            "accountValueHistory24h": account_value_24h_data,
            "accountValueHistory7d": account_value_7d_data,
            "accountValueHistory30d": account_value_30d_data,
            "perpAccountValueHistoryAll": perp_account_value_all_data,
            "perpAccountValueHistory24h": perp_account_value_24h_data,
            "perpAccountValueHistory7d": perp_account_value_7d_data,
            "perpAccountValueHistory30d": perp_account_value_30d_data,
            # 兼容旧字段
            "chartData": perp_pnl_all_data or pnl_all_data,
            "chartData24h": perp_pnl_24h_data or pnl_24h_data,
            "chartData7d": perp_pnl_7d_data or pnl_7d_data,
            "chartData30d": perp_pnl_30d_data or pnl_30d_data,
            "historyPerformance": history_performance_data,
            "duration": duration,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"搜索钱包失败: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"搜索失败: {str(e)}")


@router.post("/add")
async def add_custom_wallet(
    request: AddWalletRequest, current_admin: User = Depends(get_current_admin_user), db: AsyncSession = Depends(get_async_db)
):
    """添加钱包（仅后台管理员）"""
    try:
        if not request.address.startswith("0x") or len(request.address) != 42:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="无效的钱包地址格式")

        result = await db.execute(select(HLWallet).filter(HLWallet.address == request.address))
        existing = result.scalar_one_or_none()
        if existing:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="该钱包已存在")

        logger.info(f"管理员 {current_admin.username} 添加钱包: {request.address[:8]}...")

        service = HyperliquidService(db)
        wallet = await service.get_or_create_wallet(request.address, current_admin.id)

        if request.category in ["all", "recommended", "kol_vc"]:
            wallet.category = WalletCategory(request.category)
        wallet.tags = request.tags
        wallet.is_custom = True

        await db.commit()

        await service.sync_wallet_data(wallet, force=True)

        return {"success": True, "message": "钱包添加成功", "address": wallet.address}

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"添加钱包失败: {e}")
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"添加钱包失败: {str(e)}")


@router.put("/{address}")
async def update_wallet(
    address: str,
    request: UpdateWalletRequest,
    current_admin: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db),
):
    """更新钱包信息（仅后台管理员）"""
    try:
        result = await db.execute(select(HLWallet).filter(HLWallet.address == address))
        wallet = result.scalar_one_or_none()

        if not wallet:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="钱包不存在")

        if request.category:
            wallet.category = WalletCategory(request.category)
        if request.tags is not None:
            wallet.tags = request.tags
        if request.is_active is not None:
            wallet.is_active = request.is_active

        await db.commit()

        return {"success": True, "message": "钱包更新成功"}

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"更新钱包失败: {e}")
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"更新钱包失败: {str(e)}")


@router.delete("/{address}")
async def delete_wallet(
    address: str, current_admin: User = Depends(get_current_admin_user), db: AsyncSession = Depends(get_async_db)
):
    """删除钱包（仅后台管理员）"""
    try:
        result = await db.execute(select(HLWallet).filter(HLWallet.address == address))
        wallet = result.scalar_one_or_none()

        if not wallet:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="钱包不存在")

        await db.delete(wallet)
        await db.commit()

        logger.info(f"管理员 {current_admin.username} 删除钱包: {address[:8]}...")

        return {"success": True, "message": "钱包删除成功"}

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"删除钱包失败: {e}")
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"删除钱包失败: {str(e)}")


@router.get("/homepage")
async def get_homepage_data(db: AsyncSession = Depends(get_async_db)):
    """首页数据"""
    try:
        service = HyperliquidService(db)

        # 获取精选钱包地址
        wallet_address = await service.get_featured_wallet_address()
        featured_wallet = await service.get_featured_wallet(wallet_address)

        return {
            "success": True,
            "data": {
                "featuredWallet": featured_wallet,
            },
        }

    except Exception as e:
        logger.exception(f"获取首页数据失败: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"获取首页数据失败: {str(e)}")


class SetFeaturedWalletRequest(BaseModel):
    """设置精选钱包请求"""

    wallet_address: str = Field(..., description="钱包地址")


@router.get("/featured-wallet/config")
async def get_featured_wallet_config(
    current_admin: User = Depends(get_current_admin_user), db: AsyncSession = Depends(get_async_db)
):
    """获取精选钱包配置（管理员）"""
    try:
        service = HyperliquidService(db)

        # 获取当前配置的钱包地址
        wallet_address = await service.get_featured_wallet_address()

        # 默认兜底地址
        default_address = "0x8bae3527e5a33fa0cf184f37bc112d071463ab6d"

        # 判断是否为自定义配置
        is_custom = wallet_address.lower() != default_address.lower()

        # 获取钱包详细信息
        wallet_info = None
        if wallet_address:
            result = await db.execute(select(HLWallet).filter(HLWallet.address == wallet_address.lower()))
            wallet = result.scalar_one_or_none()

            if wallet:
                # 从 stats 中提取数据，按优先级降级：stats_all -> stats_30d -> stats_7d -> stats_24h
                stats_all = wallet.stats_all or {}
                if isinstance(stats_all, str):
                    import json

                    try:
                        stats_all = json.loads(stats_all)
                    except:
                        stats_all = {}

                # 如果 stats_all 为空，尝试降级查询
                if not stats_all or not any(stats_all.values()):
                    stats_all = wallet.stats_30d or {}
                    if isinstance(stats_all, str):
                        try:
                            stats_all = json.loads(stats_all)
                        except:
                            stats_all = {}

                if not stats_all or not any(stats_all.values()):
                    stats_all = wallet.stats_7d or {}
                    if isinstance(stats_all, str):
                        try:
                            stats_all = json.loads(stats_all)
                        except:
                            stats_all = {}

                if not stats_all or not any(stats_all.values()):
                    stats_all = wallet.stats_24h or {}
                    if isinstance(stats_all, str):
                        try:
                            stats_all = json.loads(stats_all)
                        except:
                            stats_all = {}

                wallet_info = {
                    "address": wallet.address,
                    "displayAddress": wallet.display_address,
                    "category": wallet.category,
                    "accountValue": float(stats_all.get("accountValue", 0) or stats_all.get("account_value", 0) or 0),
                    "pnl": float(stats_all.get("pnl", 0) or stats_all.get("total_realized_pnl", 0) or 0),
                    "roi": float(stats_all.get("roi", 0) or 0),
                    "winRate": float(stats_all.get("winRate", 0) or stats_all.get("win_rate", 0) or 0),
                    "totalTrades": int(
                        stats_all.get("totalTrades", 0) or stats_all.get("total_complete_trade_count", 0) or 0
                    ),
                    "vlmAll": wallet.vlm_all,
                    "perpVlmAll": wallet.perp_vlm_all,
                    "lastSyncAt": wallet.last_sync_at.isoformat() if wallet.last_sync_at else None,
                }

        return {
            "success": True,
            "data": {
                "currentAddress": wallet_address,
                "defaultAddress": default_address,
                "isCustom": is_custom,
                "walletInfo": wallet_info,
            },
        }

    except Exception as e:
        logger.exception(f"获取精选钱包配置失败: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"获取精选钱包配置失败: {str(e)}")


@router.post("/featured-wallet")
async def set_featured_wallet(
    request: SetFeaturedWalletRequest,
    current_admin: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db),
):
    """设置精选钱包地址（管理员）"""
    wallet_address = request.wallet_address
    try:
        service = HyperliquidService(db)

        # 验证钱包地址是否存在于数据库
        result = await db.execute(select(HLWallet).filter(HLWallet.address == wallet_address.lower()))
        wallet = result.scalar_one_or_none()

        if not wallet:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"钱包地址 {wallet_address} 不存在于数据库中"
            )

        # 保存到数据库和 Redis
        await service.set_featured_wallet_address(wallet_address.lower())

        # 获取钱包数据
        featured_wallet = await service.get_featured_wallet(wallet_address)

        return {
            "success": True,
            "message": "精选钱包设置成功",
            "data": {
                "featuredWallet": featured_wallet,
            },
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"设置精选钱包失败: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"设置精选钱包失败: {str(e)}")


# ==================== V2 RESTful API 端点 ====================


@router.get("/wallets", response_model=WalletListResponseV2)
async def get_wallets_v2(
    category: Optional[str] = Query(None, description="分类过滤: all/recommended/kol_vc"),
    limit: int = Query(10, ge=1, le=100),
    offset: int = Query(0, ge=0),
    period: str = Query("30d", description="时间周期: 24h/7d/30d/90d"),
    sort_by: str = Query("roi", description="排序字段: pnl/win_rate/aum/roi/long_pnl/short_pnl/total_trades"),
    sort_order: str = Query("desc", description="排序方向: asc/desc"),
    min_aum: Optional[float] = Query(None, description="最低资产门槛（USDT），不过滤时可不传"),
    current_user: Optional[HLUser] = Depends(get_current_hl_user_optional),
    db: AsyncSession = Depends(get_async_db),
):
    """获取钱包列表（V2 RESTful 风格）

    支持 28 种组合排序（4 种周期 × 7 种排序字段）：
    - period: 24h(24小时) / 7d(7天) / 30d(30天) / 90d(全部时间)
    - sort_by: pnl(盈亏) / win_rate(胜率) / aum(资产) / roi(收益率) / long_pnl(多单盈亏) / short_pnl(空单盈亏) / total_trades(总交易笔数)
    - sort_order: asc / desc
    - min_aum=10000 时，自动限制返回 6 条
    """
    start_time = time.time()

    # min_aum=10000 时，自动限制返回 6 条
    if min_aum == 10000:
        limit = 6

    # 缓存 key (与用户无关，但与 min_aum 有关)
    cache_key = f"hl:wallets:v2:{category}:{period}:{sort_by}:{sort_order}:{limit}:{offset}:{min_aum}"
    # 随机缓存时间 50-90 分钟，避免同时失效
    WALLET_CACHE_TTL = random.randint(50, 90) * 60

    # 尝试从缓存获取
    try:
        redis_conn = redis_client.redis_client
        if redis_conn:
            cached = await redis_conn.get(cache_key)
            if cached:
                logger.debug(f"从缓存获取钱包列表: {cache_key}")
                cached_obj = json.loads(cached)
                cached_data = cached_obj.get("data", [])
                cached_total = cached_obj.get("total", 0)
                # 添加用户收藏状态
                if current_user:
                    favorite_ids = set()
                    result = await db.execute(
                        select(KolFavorite).where(
                            KolFavorite.hl_user_id == current_user.id,
                            KolFavorite.kol_platform == "hyperliquid"
                        )
                    )
                    favorites = result.scalars().all()
                    favorite_ids = {f.kol_id for f in favorites}
                    for item in cached_data:
                        item["isFavorite"] = item.get("address") in favorite_ids
                duration = int((time.time() - start_time) * 1000)
                return {"success": True, "data": cached_data, "total": cached_total, "timestamp": int(time.time() * 1000), "cached": True}
    except Exception as e:
        logger.warning(f"获取钱包列表缓存失败: {e}")

    service = HyperliquidService(db)
    wallets, total_count = await service.get_wallets_v2(
        category=category,
        limit=limit,
        offset=offset,
        period=period,
        sort_by=sort_by,
        sort_order=sort_order,
        hl_user_id=current_user.id if current_user else None,
        min_aum=min_aum,
    )

    duration = int((time.time() - start_time) * 1000)
    logger.debug(f"钱包列表 V2 获取成功: {len(wallets)} 个钱包（总计 {total_count}），耗时 {duration}ms")

    # 缓存结果 (不包含用户相关字段)
    try:
        redis_conn = redis_client.redis_client
        if redis_conn and wallets:
            # 移除用户相关字段
            cache_data = []
            for w in wallets:
                w_copy = w.copy() if isinstance(w, dict) else dict(w)
                w_copy.pop("isFavorite", None)
                cache_data.append(w_copy)
            # 同时缓存 total，便于从缓存返回时使用正确的总数
            cache_obj = {"data": cache_data, "total": total_count}
            await redis_conn.set(cache_key, json.dumps(cache_obj), ex=WALLET_CACHE_TTL)
            logger.debug(f"钱包列表已缓存: {cache_key}")
    except Exception as e:
        logger.warning(f"缓存钱包列表失败: {e}")

    # 添加用户收藏状态
    if current_user and wallets:
        favorite_ids = set()
        result = await db.execute(
            select(KolFavorite).where(
                KolFavorite.hl_user_id == current_user.id,
                KolFavorite.kol_platform == "hyperliquid"
            )
        )
        favorites = result.scalars().all()
        favorite_ids = {f.kol_id for f in favorites}
        for item in wallets:
            item["isFavorite"] = item.get("address") in favorite_ids

    return {"success": True, "data": wallets, "total": total_count, "timestamp": int(time.time() * 1000), "cached": False}


@router.get("/wallets/{address}")
async def get_wallet_detail_v2(
    address: str, current_user: Optional[HLUser] = Depends(get_current_hl_user_optional), db: AsyncSession = Depends(get_async_db)
):
    """获取钱包详情（V2 RESTful 风格）"""
    start_time = time.time()

    try:
        if not address.startswith("0x") or len(address) != 42:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="无效的钱包地址格式")

        address_lower = address.lower()
        service = HyperliquidService(db)
        wallet = await service.get_wallet_detail_v2(address_lower)

        if not wallet:
            return {"success": True, "data": None, "message": "钱包不存在", "timestamp": int(time.time() * 1000)}

        # 检查是否收藏
        is_favorite = False
        if current_user:
            result = await db.execute(
                select(KolFavorite).where(
                    KolFavorite.hl_user_id == current_user.id,
                    KolFavorite.kol_id == address_lower,
                    KolFavorite.kol_platform == "hyperliquid",
                )
            )
            favorite = result.scalar_one_or_none()
            is_favorite = favorite is not None

        wallet["isFavorite"] = is_favorite

        return {"success": True, "data": wallet, "timestamp": int(time.time() * 1000)}

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"获取钱包详情 V2 失败: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"获取钱包详情失败: {str(e)}")
