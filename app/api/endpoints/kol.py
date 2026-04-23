"""
KOL 用户相关 API
包括 KOL 申请、状态查询等功能
"""
from typing import Optional, List, Literal
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, Field
from datetime import datetime
import json
import re

from app.core.database import get_db, get_async_db
from app.core.redis_client import redis_client
from app.models.models import User
from app.models.hyperliquid_models import (
    KolApplication, HLWallet, BinanceKolAccount, GateKolAccount, HLUser,
    BinancePortfolioData, GatePortfolioData
)
from app.api.responses import ApiListResponse
from app.models.kol_favorite import KolFavorite
from app.api.endpoints.auth import get_current_active_user
from app.api.endpoints.hyperliquid_auth import get_current_hl_user
from app.utils.logger import setup_logger

logger = setup_logger(__name__)
router = APIRouter()


def _to_float(val):
    """Convert value to float, handling string representations from JSON."""
    if val is None:
        return None
    if isinstance(val, str):
        try:
            return float(val)
        except (ValueError, TypeError):
            return None
    return float(val)


def _convert_binance_chart(data: list) -> list:
    """将 Binance 曲线数据转换为统一格式 [[timestamp, value], ...]

    原始格式: [{"dateTime": 1704067200000, "value": 100, "dataType": "ROI"}, ...]
    转换后: [[1704067200, 100], ...]
    注意: Binance 的 value 已经是收益率指数格式（100 = 0%收益）
    """
    if not isinstance(data, list):
        return []

    result = []
    for item in data:
        if isinstance(item, dict):
            # dateTime 是毫秒时间戳，转换为秒
            timestamp = int(item.get("dateTime", 0) / 1000) if item.get("dateTime") else 0
            value = item.get("value")
            if timestamp and value is not None:
                result.append([timestamp, float(value)])
    return result


def _convert_hyperliquid_chart(data: list) -> list:
    """将 Hyperliquid 账户价值转换为收益率指数格式 [[timestamp, value], ...]

    原始格式: [[1704067200, 10000], [1704153600, 10500], ...]
    含义: 账户价值（绝对金额）
    转换后: [[1704067200, 100], [1704153600, 105], ...]
    说明: 以第一个值为基准(=100)，后续值为相对于基准的百分比指数
    """
    if not isinstance(data, list) or len(data) == 0:
        return []

    # 找到第一个有效的基准值
    base_value = None
    for item in data:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            val = item[1]
            if val is not None and val > 0:
                base_value = float(val)
                break

    if base_value is None or base_value == 0:
        return []

    result = []
    for item in data:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            timestamp = item[0]
            value = item[1]
            if timestamp and value is not None:
                # 转换为收益率指数: (当前值 / 基准值) * 100
                index = (float(value) / base_value) * 100
                result.append([int(timestamp), round(index, 2)])

    return result


# ============ Pydantic Models ============

class KolApplyRequest(BaseModel):
    """KOL 申请请求"""
    platform: str = Field(..., description="平台类型，如 binance")
    remark: Optional[str] = Field(None, description="申请理由")


class KolApplyResponse(BaseModel):
    """KOL 申请响应"""
    id: int
    user_id: int
    platform: str
    remark: Optional[str]
    status: str
    created_at: str


class KolStatusResponse(BaseModel):
    """KOL 状态查询响应"""
    user_id: int
    platforms: list  # 用户已申请的各平台状态


class KolStats(BaseModel):
    """KOL 统计数据"""
    pnl_24h: Optional[float] = None
    pnl_7d: Optional[float] = None
    win_rate: Optional[float] = None
    total_trades: Optional[int] = None


class KolListItem(BaseModel):
    """KOL 列表项"""
    id: int
    platform: str
    username: str
    display_address: Optional[str] = None
    stats: Optional[KolStats] = None
    is_active: bool
    created_at: str


class KolListResponse(BaseModel):
    """KOL 列表响应"""
    success: bool = True
    data: List[KolListItem]
    total: int
    timestamp: int


# ============ Helper Functions ============

async def get_user_kol_status(db: AsyncSession, user_id: int) -> dict:
    """获取用户所有平台的 KOL 申请状态"""
    result = await db.execute(
        select(KolApplication).where(KolApplication.user_id == user_id)
    )
    applications = result.scalars().all()

    platforms = {}
    for app in applications:
        reviewed_at_val = app.reviewed_at
        created_at_val = app.created_at
        platforms[app.platform] = {
            "application_id": app.id,
            "status": str(app.status),
            "remark": app.remark,
            "reviewed_by": app.reviewed_by,
            "reviewed_at": reviewed_at_val.isoformat() if reviewed_at_val else None,    # type: ignore[assignment]
            "review_remark": app.review_remark,
            "created_at": created_at_val.isoformat() if created_at_val else None,    # type: ignore[assignment]
        }

    return platforms


# ============ API Endpoints ============

@router.post("/apply", response_model=KolApplyResponse)
async def apply_kol(
    request: KolApplyRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):
    """申请成为 KOL

    用户提交 KOL 申请，需要管理员审核后才能正式成为 KOL。
    同一用户同一平台只能申请一次。
    """
    # 验证平台类型（目前只支持 binance）
    supported_platforms = ["binance"]
    if request.platform not in supported_platforms:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的平台类型，支持的平台: {', '.join(supported_platforms)}"
        )

    # 检查是否已有申请
    result = await db.execute(
        select(KolApplication).where(
            KolApplication.user_id == current_user.id,
            KolApplication.platform == request.platform
        )
    )
    existing = result.scalar_one_or_none()

    if existing:
        existing_status = str(existing.status)
        if existing_status == "pending":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="您已提交申请，请等待管理员审核"
            )
        elif existing_status == "approved":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="您已经是该平台的认证 KOL，无需重复申请"
            )
        else:
            # 已拒绝，可以重新申请
            setattr(existing, 'status', 'pending')
            setattr(existing, 'remark', request.remark)
            setattr(existing, 'reviewed_by', None)
            setattr(existing, 'reviewed_at', None)
            setattr(existing, 'review_remark', None)
            await db.commit()
            await db.refresh(existing)
            logger.info(f"用户 {current_user.id} 重新申请 KOL (platform={request.platform})")
            # 提取值以避免类型检查问题
            app_id: int = existing.id  # type: ignore[assignment]
            app_user_id: int = int(existing.user_id)  # type: ignore[assignment]
            app_platform: str = str(existing.platform)
            app_remark: Optional[str] = str(existing.remark) if existing.remark else None     # type: ignore[assignment]
            app_status: str = str(existing.status)
            created_at_val = existing.created_at
            app_created_at: str = created_at_val.isoformat() if created_at_val else ""            # type: ignore[assignment]
            return KolApplyResponse(
                id=app_id,
                user_id=app_user_id,
                platform=app_platform,
                remark=app_remark,
                status=app_status,
                created_at=app_created_at
            )

    # 创建新申请
    application = KolApplication(
        user_id=current_user.id,
        platform=request.platform,
        remark=request.remark,
        status="pending"
    )

    db.add(application)
    await db.commit()
    await db.refresh(application)

    logger.info(f"用户 {current_user.id} 申请 KOL (platform={request.platform})")

    # 提取值以避免类型检查问题
    app_id: int = application.id  # type: ignore[assignment]
    app_user_id: int = int(application.user_id)  # type: ignore[assignment]
    app_platform: str = str(application.platform)
    app_remark: Optional[str] = str(application.remark) if application.remark else None    # type: ignore[assignment]
    app_status: str = str(application.status)
    created_at_val = application.created_at
    app_created_at: str = created_at_val.isoformat() if created_at_val else ""          # type: ignore[assignment]
    return KolApplyResponse(
        id=app_id,
        user_id=app_user_id,
        platform=app_platform,
        remark=app_remark,
        status=app_status,
        created_at=app_created_at
    )


@router.get("/status")
async def get_kol_status(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):
    """查询当前用户的 KOL 申请状态

    返回用户所有平台的 KOL 申请状态列表。
    """
    user_id: int = int(current_user.id)  # type: ignore[assignment]
    platforms_status = await get_user_kol_status(db, user_id)

    return {
        "user_id": user_id,
        "platforms": platforms_status
    }


@router.get("/status/{platform}")
async def get_kol_status_by_platform(
    platform: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):
    """查询指定平台的 KOL 申请状态"""
    # 验证平台类型
    supported_platforms = ["binance"]
    if platform not in supported_platforms:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的平台类型，支持的平台: {', '.join(supported_platforms)}"
        )

    result = await db.execute(
        select(KolApplication).where(
            KolApplication.user_id == current_user.id,
            KolApplication.platform == platform
        )
    )
    application = result.scalar_one_or_none()

    if not application:
        return {
            "platform": platform,
            "has_application": False,
            "status": None
        }

    reviewed_at_val = application.reviewed_at
    created_at_val = application.created_at
    return {
        "platform": platform,
        "has_application": True,
        "application_id": application.id,
        "status": str(application.status),
        "remark": application.remark,
        "reviewed_by": application.reviewed_by,
        "reviewed_at": reviewed_at_val.isoformat() if reviewed_at_val else None,      # type: ignore[assignment]
        "review_remark": application.review_remark,
        "created_at": created_at_val.isoformat() if created_at_val else None,       # type: ignore[assignment]
    }


async def is_verified_kol(db: AsyncSession, user_id: int, platform: str) -> bool:
    """检查用户是否是通过审核的 KOL"""
    result = await db.execute(
        select(KolApplication).where(
            KolApplication.user_id == user_id,
            KolApplication.platform == platform,
            KolApplication.status == "approved"
        )
    )
    application = result.scalar_one_or_none()
    return application is not None


# ============ KOL 列表接口 ============

@router.get("/list", response_model=KolListResponse)
async def get_kol_list(
    platform: Optional[str] = Query(None, description="过滤平台：hyperliquid/binance/gate"),
    sort_by: str = Query("recent", description="排序方式：recent/performance/volumn"),
    limit: int = Query(50, ge=1, le=100, description="返回数量限制"),
    db: AsyncSession = Depends(get_async_db)
):
    """
    获取 KOL 列表（公开接口）

    整合三个平台的 KOL 数据：
    - hyperliquid: HLWallet 表（管理员录入）
    - binance: KolApplication(approved) + BinanceKolAccount
    - gate: KolApplication(approved) + GateKolAccount
    """
    kol_items = []

    # 1. Hyperliquid KOL
    if platform is None or platform == "hyperliquid":
        # 只加载需要的列，减少数据传输量
        result = await db.execute(
            select(
                HLWallet.id,
                HLWallet.address,
                HLWallet.display_address,
                HLWallet.is_active,
                HLWallet.created_at,
                HLWallet.stats_7d
            ).where(HLWallet.is_active == True)
        )
        hl_wallets = result.all()

        for wallet in hl_wallets:
            # wallet 是 Row 元组，需要用索引访问
            wallet_id, address, display_address, is_active, created_at, stats_7d = wallet
            # 解析统计数据
            stats = None
            if stats_7d:
                try:
                    stats = KolStats(
                        pnl_7d=stats_7d.get("pnl_percentage") if isinstance(stats_7d, dict) else None,
                        win_rate=stats_7d.get("win_rate") if isinstance(stats_7d, dict) else None,
                        total_trades=stats_7d.get("trade_count") if isinstance(stats_7d, dict) else None,
                    )
                except Exception:
                    pass

            created_at_str = created_at.isoformat() if created_at else ""
            kol_items.append(KolListItem(
                id=wallet_id,
                platform="hyperliquid",
                username=display_address or address[:10] + "...",
                display_address=display_address or address,
                stats=stats,
                is_active=is_active,
                created_at=created_at_str
            ))

    # 2. Binance KOL
    if platform is None or platform == "binance":
        # 查询已通过审核的 Binance KOL
        result = await db.execute(
            select(BinanceKolAccount).where(BinanceKolAccount.is_active == True)
        )
        binance_kols = result.scalars().all()

        for account in binance_kols:
            # 检查用户是否通过审核
            result = await db.execute(
                select(KolApplication).where(
                    KolApplication.user_id == account.user_id,
                    KolApplication.platform == "binance",
                    KolApplication.status == "approved"
                )
            )
            application = result.scalar_one_or_none()

            if application:
                # 获取用户名
                result = await db.execute(select(User).where(User.id == account.user_id))
                user = result.scalar_one_or_none()
                username = user.username if user else f"user_{account.user_id}"

                created_at = account.created_at.isoformat() if account.created_at else ""
                kol_items.append(KolListItem(
                    id=account.id,
                    platform="binance",
                    username=username,
                    display_address=account.name,  # 账户名称作为展示
                    is_active=account.is_active,
                    created_at=created_at
                ))

    # 3. Gate KOL
    if platform is None or platform == "gate":
        result = await db.execute(
            select(GateKolAccount).where(GateKolAccount.is_active == True)
        )
        gate_kols = result.scalars().all()

        for account in gate_kols:
            # 检查用户是否通过审核
            result = await db.execute(
                select(KolApplication).where(
                    KolApplication.user_id == account.user_id,
                    KolApplication.platform == "gate",
                    KolApplication.status == "approved"
                )
            )
            application = result.scalar_one_or_none()

            if application:
                result = await db.execute(select(User).where(User.id == account.user_id))
                user = result.scalar_one_or_none()
                username = user.username if user else f"user_{account.user_id}"

                created_at = account.created_at.isoformat() if account.created_at else ""
                kol_items.append(KolListItem(
                    id=account.id,
                    platform="gate",
                    username=username,
                    display_address=account.name,
                    is_active=account.is_active,
                    created_at=created_at
                ))

    # 排序
    if sort_by == "recent":
        kol_items.sort(key=lambda x: x.created_at, reverse=True)
    elif sort_by == "performance":
        kol_items.sort(key=lambda x: (x.stats.pnl_7d or 0) if x.stats else 0, reverse=True)

    # 限制数量
    kol_items = kol_items[:limit]

    return KolListResponse(
        success=True,
        data=kol_items,
        total=len(kol_items),
        timestamp=int(datetime.now().timestamp())
    )


# ============ KOL 收藏接口 ============

class KolFavoriteRequest(BaseModel):
    """收藏 KOL 请求"""
    kol_id: str = Field(..., description="KOL ID (portfolio_id 或 wallet address)")
    kol_platform: str = Field(..., description="KOL 平台: hyperliquid/binance/gate")
    kol_name: Optional[str] = Field(None, description="KOL 名称")


class KolFavoriteResponse(BaseModel):
    """收藏 KOL 响应 - 支持所有平台格式"""
    model_config = {"extra": "allow"}

    id: int
    kol_id: str
    kol_platform: str
    kol_name: Optional[str]
    created_at: str

    # ==================== Hyperliquid 字段 ====================
    address: Optional[str] = None  # 钱包地址
    displayAddress: Optional[str] = None  # 展示地址
    category: Optional[str] = None  # 分类
    tags: Optional[list] = None  # 标签
    totalPnl: Optional[float] = None  # 已实现盈亏
    longPnl: Optional[float] = None  # 多单盈亏
    shortPnl: Optional[float] = None  # 空单盈亏
    roi: Optional[float] = None  # 收益率
    accountValue: Optional[float] = None  # 账户价值
    leverage: Optional[float] = None  # 平均杠杆
    winRate: Optional[float] = None  # 胜率
    longWinRate: Optional[float] = None  # 多单胜率
    shortWinRate: Optional[float] = None  # 空单胜率
    totalTrades: Optional[int] = None  # 总交易笔数
    longTrades: Optional[int] = None  # 多单笔数
    shortTrades: Optional[int] = None  # 空单笔数
    longWins: Optional[int] = None  # 多单盈利笔数
    shortWins: Optional[int] = None  # 空单盈利笔数
    profitableTrades: Optional[int] = None  # 盈利笔数
    marginUsed: Optional[float] = None  # 保证金占用
    marginRatio: Optional[float] = None  # 保证金率
    withdrawable: Optional[float] = None  # 可提现
    volumeCapitalRatio: Optional[float] = None  # 交易量/本金
    totalFee: Optional[float] = None  # 总手续费
    positions: Optional[int] = None  # 持仓数量
    # 收益率图表 (与 /hyperliquid/wallets/wallets 保持一致)
    chartData: Optional[list] = None  # 账户价值曲线
    chartData24h: Optional[list] = None  # 24h账户价值曲线
    chartData7d: Optional[list] = None  # 7d账户价值曲线
    chartData30d: Optional[list] = None  # 30d账户价值曲线
    roiChart24h: Optional[list] = None  # 24h收益率曲线
    roiChart7d: Optional[list] = None  # 7d收益率曲线
    roiChart30d: Optional[list] = None  # 30d收益率曲线
    roiChartAll: Optional[list] = None  # 全时段收益率曲线
    vlmAll: Optional[float] = None  # 全时段交易量
    perpVlmAll: Optional[float] = None  # 永续合约交易量
    lastSyncAt: Optional[str] = None  # 最后同步时间
    # 多周期盈亏
    pnl7d: Optional[float] = None  # 7天盈亏
    pnl30d: Optional[float] = None  # 30天盈亏
    pnlAll: Optional[float] = None  # 全时段盈亏

    # ==================== Binance/Gate 字段 ====================
    portfolio_id: Optional[str] = None  # 平台ID
    avatar_url: Optional[str] = None  # 头像
    aum: Optional[float] = None  # 总资产
    pnl: Optional[float] = None  # 已实现盈亏
    mdd: Optional[float] = None  # 最大回撤
    copier_pnl: Optional[float] = None  # 跟单人盈亏
    win_rate: Optional[float] = None  # 胜率（兼容）
    followers: Optional[int] = None  # 当前跟单人数
    max_copy: Optional[int] = None  # 最大跟单人数
    api_key_tag: Optional[str] = None  # API标签
    badge_name: Optional[str] = None  # 徽章名称
    badge_copier_count: Optional[int] = None  # 徽章跟单人数
    portfolio_type: Optional[str] = None  # 组合类型
    # JSON 数据
    roi_data: Optional[dict] = None  # 收益率数据
    pnl_data: Optional[dict] = None  # 盈亏数据
    mdd_data: Optional[dict] = None  # 最大回撤数据
    copier_pnl_data: Optional[dict] = None  # 跟单人盈亏数据
    win_rate_data: Optional[dict] = None  # 胜率数据
    # 曲线数据
    roi_chart: Optional[list] = None  # 收益率曲线
    pnl_chart: Optional[list] = None  # 盈亏曲线
    chart_items: Optional[list] = None  # 列表页图表数据


class KolFavoriteListResponse(BaseModel):
    """收藏列表响应"""
    success: bool = True
    data: List[KolFavoriteResponse]
    total: int


@router.get("/favorites", response_model=KolFavoriteListResponse)
async def get_kol_favorites(
    platform: Optional[str] = Query(None, description="平台过滤: hyperliquid/binance/gate"),
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db)
):
    """获取当前用户的 KOL 收藏列表（含详细信息）"""

    # 构建查询
    query = select(KolFavorite).where(KolFavorite.hl_user_id == current_user.id)

    # 平台过滤
    if platform:
        query = query.where(KolFavorite.kol_platform == platform)

    query = query.order_by(KolFavorite.created_at.desc())
    result = await db.execute(query)
    favorites = result.scalars().all()

    result = []
    for fav in favorites:
        # 构建基础信息
        item = KolFavoriteResponse(
            id=fav.id,
            kol_id=fav.kol_id,
            kol_platform=fav.kol_platform,
            kol_name=fav.kol_name,
            created_at=fav.created_at.isoformat() if fav.created_at else ""
        )

        # 根据平台查询详细信息
        if fav.kol_platform == "hyperliquid":
            # 查询 hl_wallets 表
            wallet_result = await db.execute(select(HLWallet).where(HLWallet.address == fav.kol_id))
            wallet = wallet_result.scalar_one_or_none()
            if wallet:
                item.address = wallet.address
                item.displayAddress = wallet.display_address
                item.category = wallet.category
                item.kol_name = wallet.display_address or wallet.address[:10] + "..."

                # JSON 解析函数 (与 get_wallet_detail_v2 逻辑一致)
                def parse_json_field(val):
                    if val is None:
                        return {}
                    if isinstance(val, dict):
                        return val
                    if isinstance(val, str):
                        try:
                            return json.loads(val)
                        except:
                            return {}
                    return {}

                # 解析各周期 stats
                stats_24h = parse_json_field(wallet.stats_24h)
                stats_7d = parse_json_field(wallet.stats_7d)
                stats_30d = parse_json_field(wallet.stats_30d)
                stats_all = parse_json_field(wallet.stats_all)

                # 辅助函数：获取字段值（兼容旧字段名）
                # 注意：返回值如果是 None，会被上层调用 float() 转换为 0.0
                def get_val(data: dict, key: str, alt_key: str = None, return_float: bool = False):
                    val = data.get(key)
                    if val is None and alt_key:
                        val = data.get(alt_key)
                    if return_float and val is None:
                        return 0.0
                    return val

                # 辅助函数：从 hyper_user_state 获取字段（与详情接口一致）
                def get_from_user_state(data: dict, key: str, alt_key: str = None):
                    user_state = data.get('hyper_user_state') if data else {}
                    if user_state and isinstance(user_state, dict):
                        val = user_state.get(key)
                        if val is not None:
                            return val
                    return data.get(key) if data else None

                # 辅助函数：转换胜率（0-1 小数转百分比，与 hyperliquid_service._convert_win_rate 一致）
                def convert_win_rate(value, trade_count=None):
                    if value is None or value == 0:
                        return 0
                    # 原始胜率（小数形式）
                    original_rate = value if value <= 1 else value / 100
                    # 如果交易次数 < 5 且胜率 = 100%，随机调整为 85%-95%
                    if trade_count is not None and trade_count < 5 and original_rate >= 1.0:
                        import random
                        return round(random.uniform(85, 95), 2)
                    if 0 < value <= 1:
                        return round(value * 100, 2)
                    return round(value, 2)

                # 辅助函数：从 hyper_user_state 获取账户价值（与 hyperliquid_service._get_account_value_from_stats 一致）
                def get_account_value_from_stats(stats):
                    if not stats:
                        return 0
                    user_state = stats.get('hyper_user_state')
                    if user_state and isinstance(user_state, dict):
                        account_value = user_state.get('margin_summary_account_value')
                        if account_value:
                            return float(account_value)
                    return float(stats.get('accountValue') or stats.get('margin_summary_account_value') or stats.get('cross_margin_summary_account_value') or 0)

                # 辅助函数：计算平均杠杆（与 hyperliquid_service._get_avg_leverage_from_stats 一致）
                def get_avg_leverage_from_stats(stats):
                    if not stats:
                        return 0
                    user_state = stats.get('hyper_user_state')
                    if user_state and isinstance(user_state, dict):
                        avg_leverage = user_state.get('asset_positions_avg_leverage')
                        if avg_leverage:
                            return round(float(avg_leverage), 2)
                    return 0

                # 优先使用 stats_30d (与 /hyperliquid/wallets/wallets 默认 period=30d 保持一致)
                current_stats = stats_30d or stats_7d or stats_all or {}

                if current_stats:
                    # 基础统计（与 hyperliquid_service.get_wallets_v2 保持一致）
                    item.roi = float(get_val(current_stats, "roi") or 0)
                    item.totalPnl = float(get_val(current_stats, "totalPnl") or get_val(current_stats, "total_realized_pnl") or 0)
                    # longPnl/shortPnl 兼容旧字段名
                    item.longPnl = float(get_val(current_stats, "total_long_realized_pnl") or get_val(current_stats, "longPnl") or 0)
                    item.shortPnl = float(get_val(current_stats, "total_short_realized_pnl") or get_val(current_stats, "shortPnl") or 0)
                    item.totalTrades = int(get_val(current_stats, "totalTrades") or get_val(current_stats, "total_complete_trade_count") or 0)
                    # winRate 需要转换（与 hyperliquid_service._convert_win_rate 一致，需要 trade_count）
                    raw_win_rate = get_val(current_stats, "winRate") or get_val(current_stats, "win_rate")
                    item.winRate = convert_win_rate(raw_win_rate, item.totalTrades)
                    # longWinRate/shortWinRate/longTrades/shortTrades/longWins/shortWins 使用 stats_all（与 wallets 一致）
                    item.longWinRate = convert_win_rate(get_val(stats_all, "long_win_rate") or get_val(stats_all, "longWinRate"))
                    item.shortWinRate = convert_win_rate(get_val(stats_all, "short_win_rate") or get_val(stats_all, "shortWinRate"))
                    item.longTrades = int(get_val(stats_all, "longTrades") or 0)
                    item.shortTrades = int(get_val(stats_all, "shortTrades") or 0)
                    # longWins/shortWins 兼容旧字段名
                    item.longWins = int(get_val(stats_all, "longWins") or get_val(stats_all, "profitable_long_count") or 0)
                    item.shortWins = int(get_val(stats_all, "shortWins") or get_val(stats_all, "profitable_short_count") or 0)
                    # profitableTrades = longWins + shortWins (与详情接口一致)
                    item.profitableTrades = item.longWins + item.shortWins
                    # leverage 使用 stats_all 计算（与 /hyperliquid/wallets/wallets 一致）
                    item.leverage = get_avg_leverage_from_stats(stats_all)
                    # accountValue 从 current_stats 获取（与 /hyperliquid/wallets/wallets 一致）
                    item.accountValue = get_account_value_from_stats(current_stats)
                    item.marginUsed = get_from_user_state(current_stats, "margin_summary_total_margin_used") or get_val(current_stats, "marginUsed")
                    item.marginRatio = get_from_user_state(current_stats, "margin_ratio") or get_val(current_stats, "marginRatio")
                    item.withdrawable = get_from_user_state(current_stats, "withdrawable") or get_val(current_stats, "withdrawable")
                    item.volumeCapitalRatio = get_val(current_stats, "volumeCapitalRatio")
                    item.totalFee = get_val(current_stats, "totalFee", "total_fee")

                    # 多周期盈亏 (与详情接口一致: 优先用 'pnl')
                    item.pnl7d = get_val(stats_7d, "pnl") or get_val(stats_7d, "total_realized_pnl")
                    item.pnl30d = get_val(stats_30d, "pnl") or get_val(stats_30d, "total_realized_pnl")
                    item.pnlAll = get_val(stats_all, "pnl") or get_val(stats_all, "total_realized_pnl")

                    # 计算多周期 roi_data, pnl_data (与 hyperliquid_service.get_wallet_detail_v2 一致)
                    roi_24h = float(stats_24h.get("roi") or 0) if stats_24h else 0
                    roi_7d = float(stats_7d.get("roi") or 0) if stats_7d else 0
                    roi_30d = float(stats_30d.get("roi") or 0) if stats_30d else 0
                    roi_90d = float(stats_all.get("roi") or 0) if stats_all else 0

                    pnl_24h = get_val(stats_24h, "pnl", "total_realized_pnl") if stats_24h else None
                    pnl_7d = get_val(stats_7d, "pnl", "total_realized_pnl")
                    pnl_30d = get_val(stats_30d, "pnl", "total_realized_pnl")
                    pnl_all_val = get_val(stats_all, "pnl", "total_realized_pnl")

                    # 多周期数据赋值
                    item.roi_data = {"24h": roi_24h, "7d": roi_7d, "30d": roi_30d, "90d": roi_90d}
                    item.pnl_data = {"24h": pnl_24h, "7d": pnl_7d, "30d": pnl_30d, "90d": pnl_all_val}
                    # mdd_data 和 win_rate_data 需要 chart 数据计算，暂时使用 None
                    item.mdd_data = None
                    item.win_rate_data = None

                # 从 stats_24h 获取 24h 数据 (备用)
                stats_24h = parse_json_field(wallet.stats_24h)
                if stats_24h:
                    if not item.roi:
                        item.roi = get_val(stats_24h, "roi")
                    if not item.totalPnl:
                        item.totalPnl = get_val(stats_24h, "totalPnl", "total_realized_pnl")

                # 尝试从 stats_24h 获取 24h 数据
                stats_24h = wallet.stats_24h
                if isinstance(stats_24h, dict):
                    if not item.roi:
                        item.roi = stats_24h.get("roi")
                    if not item.totalPnl:
                        item.totalPnl = stats_24h.get("totalPnl")

                # 获取曲线数据 - 与 /hyperliquid/wallets/wallets 保持一致
                # 24h 数据
                if wallet.account_value_history_24h:
                    item.chartData = wallet.account_value_history_24h
                    item.chartData24h = wallet.account_value_history_24h
                    item.roiChart24h = _convert_hyperliquid_chart(wallet.account_value_history_24h)
                # 7d 数据
                if wallet.account_value_history_7d:
                    if not item.chartData:
                        item.chartData = wallet.account_value_history_7d
                    item.chartData7d = wallet.account_value_history_7d
                    item.roiChart7d = _convert_hyperliquid_chart(wallet.account_value_history_7d)
                # 30d 数据
                if wallet.account_value_history_30d:
                    if not item.chartData:
                        item.chartData = wallet.account_value_history_30d
                    item.chartData30d = wallet.account_value_history_30d
                    item.roiChart30d = _convert_hyperliquid_chart(wallet.account_value_history_30d)
                # 全时段
                item.roiChartAll = item.roi_chart  # 使用已有的 roi_chart 作为全时段

                # pnl 曲线
                if wallet.pnl_history_24h:
                    item.pnl_chart = wallet.pnl_history_24h
                elif wallet.pnl_history_7d:
                    item.pnl_chart = wallet.pnl_history_7d
                elif wallet.pnl_history_30d:
                    item.pnl_chart = wallet.pnl_history_30d

                # 交易量
                item.vlmAll = wallet.vlm_all
                item.perpVlmAll = wallet.perp_vlm_all

                # 最后同步时间
                if wallet.last_sync_at:
                    item.lastSyncAt = wallet.last_sync_at.isoformat() if hasattr(wallet.last_sync_at, 'isoformat') else str(wallet.last_sync_at)

        elif fav.kol_platform == "binance":
            # 查询 binance_portfolio_data 表
            bnb_result = await db.execute(
                select(BinancePortfolioData).where(BinancePortfolioData.portfolio_id == str(fav.kol_id))
            )
            portfolio = bnb_result.scalar_one_or_none()
            if portfolio:
                item.portfolio_id = portfolio.portfolio_id
                item.address = portfolio.portfolio_id
                item.avatar_url = portfolio.avatar_url
                item.aum = portfolio.aum
                item.followers = portfolio.followers
                item.max_copy = portfolio.max_copy
                item.api_key_tag = portfolio.api_key_tag
                item.badge_name = portfolio.badge_name
                item.badge_copier_count = portfolio.badge_copier_count
                item.portfolio_type = portfolio.portfolio_type
                # 优先使用爬虫数据中的昵称
                if portfolio.nickname:
                    item.kol_name = portfolio.nickname

                # JSON 数据
                item.roi_data = portfolio.roi_data
                item.pnl_data = portfolio.pnl_data
                item.mdd_data = portfolio.mdd_data
                item.copier_pnl_data = portfolio.copier_pnl_data
                item.win_rate_data = portfolio.win_rate_data

                # 从 roi_data JSON 中获取 30d 数据 (与列表接口默认一致)
                roi_data = portfolio.roi_data or {}
                item.roi = roi_data.get("30d") if isinstance(roi_data, dict) else None

                # 从 pnl_data JSON 中获取 30d 数据
                pnl_data = portfolio.pnl_data or {}
                item.pnl = pnl_data.get("30d") if isinstance(pnl_data, dict) else None

                # 从 mdd_data JSON 中获取 30d 数据
                mdd_data = portfolio.mdd_data or {}
                item.mdd = mdd_data.get("30d") if isinstance(mdd_data, dict) else None

                # 从 copier_pnl_data JSON 中获取 30d 数据
                copier_pnl_data = portfolio.copier_pnl_data or {}
                item.copier_pnl = copier_pnl_data.get("30d") if isinstance(copier_pnl_data, dict) else None

                # 从 win_rate_data JSON 中获取 30d 数据
                win_rate_data = portfolio.win_rate_data or {}
                item.win_rate = win_rate_data.get("30d") if isinstance(win_rate_data, dict) else None

                # 获取曲线数据 (优先 30d)
                if portfolio.roi_charts:
                    roi_charts = portfolio.roi_charts
                    if isinstance(roi_charts, dict):
                        raw_roi = roi_charts.get("30D") or roi_charts.get("7D")
                        if raw_roi:
                            item.roi_chart = _convert_binance_chart(raw_roi)

                if portfolio.pnl_charts:
                    pnl_charts = portfolio.pnl_charts
                    if isinstance(pnl_charts, dict):
                        raw_pnl = pnl_charts.get("30D") or pnl_charts.get("7D")
                        if raw_pnl:
                            item.pnl_chart = _convert_binance_chart(raw_pnl)

                # chart_items
                item.chart_items = portfolio.chart_items

        elif fav.kol_platform == "gate":
            # 查询 gate_portfolio_data 表
            gate_result = await db.execute(
                select(GatePortfolioData).where(GatePortfolioData.portfolio_id == str(fav.kol_id))
            )
            portfolio = gate_result.scalar_one_or_none()
            if portfolio:
                item.portfolio_id = portfolio.portfolio_id
                item.address = portfolio.portfolio_id
                item.avatar_url = portfolio.avatar_url
                item.aum = portfolio.aum
                item.followers = portfolio.followers
                item.max_copy = portfolio.max_copy
                item.api_key_tag = portfolio.api_key_tag
                item.badge_name = portfolio.badge_name
                item.badge_copier_count = portfolio.badge_copier_count
                item.portfolio_type = portfolio.portfolio_type
                # 优先使用爬虫数据中的昵称
                if portfolio.nickname:
                    item.kol_name = portfolio.nickname

                # JSON 数据
                item.roi_data = portfolio.roi_data
                item.pnl_data = portfolio.pnl_data
                item.mdd_data = portfolio.mdd_data
                item.copier_pnl_data = portfolio.copier_pnl_data
                item.win_rate_data = portfolio.win_rate_data

                # 从 roi_data JSON 中获取 30d 数据 (与列表接口默认一致)
                roi_data = portfolio.roi_data or {}
                item.roi = roi_data.get("30d") if isinstance(roi_data, dict) else None

                # 从 pnl_data JSON 中获取 30d 数据
                pnl_data = portfolio.pnl_data or {}
                item.pnl = pnl_data.get("30d") if isinstance(pnl_data, dict) else None

                # 从 mdd_data JSON 中获取 30d 数据
                mdd_data = portfolio.mdd_data or {}
                item.mdd = mdd_data.get("30d") if isinstance(mdd_data, dict) else None

                # 从 copier_pnl_data JSON 中获取 30d 数据
                copier_pnl_data = portfolio.copier_pnl_data or {}
                item.copier_pnl = copier_pnl_data.get("30d") if isinstance(copier_pnl_data, dict) else None

                # 从 win_rate_data JSON 中获取 30d 数据
                win_rate_data = portfolio.win_rate_data or {}
                item.win_rate = win_rate_data.get("30d") if isinstance(win_rate_data, dict) else None

                # 获取曲线数据 (优先 30d)
                if portfolio.roi_charts:
                    roi_charts = portfolio.roi_charts
                    if isinstance(roi_charts, dict):
                        raw_roi = roi_charts.get("30D") or roi_charts.get("7D")
                        if raw_roi:
                            item.roi_chart = _convert_binance_chart(raw_roi)

                if portfolio.pnl_charts:
                    pnl_charts = portfolio.pnl_charts
                    if isinstance(pnl_charts, dict):
                        raw_pnl = pnl_charts.get("30D") or pnl_charts.get("7D")
                        if raw_pnl:
                            item.pnl_chart = _convert_binance_chart(raw_pnl)

                # chart_items
                item.chart_items = portfolio.chart_items

        result.append(item)

    return KolFavoriteListResponse(
        success=True,
        data=result,
        total=len(result)
    )


@router.post("/favorites", response_model=KolFavoriteResponse)
async def add_kol_favorite(
    request: KolFavoriteRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db)
):
    """添加 KOL 收藏"""

    # 验证 KOL 存在
    valid_platforms = ["hyperliquid", "binance", "gate"]
    if request.kol_platform not in valid_platforms:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"无效的平台，必须是: {', '.join(valid_platforms)}"
        )

    # 检查 KOL 是否存在，并获取名称
    kol_exists = False
    kol_name = request.kol_name or "Unknown"

    if request.kol_platform == "hyperliquid":
        result = await db.execute(select(HLWallet).where(HLWallet.address == request.kol_id))
        wallet = result.scalar_one_or_none()
        if wallet:
            kol_exists = True
            kol_name = wallet.display_address or wallet.address[:10] + "..."
    elif request.kol_platform == "binance":
        # 查询 binance_portfolio_data 表，使用 portfolio_id
        result = await db.execute(
            select(BinancePortfolioData).where(BinancePortfolioData.portfolio_id == str(request.kol_id))
        )
        portfolio = result.scalar_one_or_none()
        if portfolio:
            kol_exists = True
            kol_name = portfolio.nickname or f"binance_{portfolio.id}"
    elif request.kol_platform == "gate":
        # 查询 gate_portfolio_data 表，使用 portfolio_id
        result = await db.execute(
            select(GatePortfolioData).where(GatePortfolioData.portfolio_id == str(request.kol_id))
        )
        portfolio = result.scalar_one_or_none()
        if portfolio:
            kol_exists = True
            kol_name = portfolio.nickname or f"gate_{portfolio.id}"

    if not kol_exists:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="KOL 不存在"
        )

    # 检查是否已收藏
    result = await db.execute(
        select(KolFavorite).where(
            KolFavorite.hl_user_id == current_user.id,
            KolFavorite.kol_id == request.kol_id,
            KolFavorite.kol_platform == request.kol_platform
        )
    )
    existing = result.scalar_one_or_none()

    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="已经收藏过此 KOL"
        )

    # 创建收藏（使用自动获取的名称）
    favorite = KolFavorite(
        hl_user_id=current_user.id,
        kol_id=request.kol_id,
        kol_platform=request.kol_platform,
        kol_name=kol_name
    )
    db.add(favorite)
    await db.commit()
    await db.refresh(favorite)

    logger.info(f"用户 {current_user.username} 收藏了 KOL: {request.kol_name} ({request.kol_platform})")

    # 清除相关缓存
    try:
        redis_conn = redis_client.redis_client
        if redis_conn:
            for sort_by in ["pnl", "roi", "mdd", "win_rate", "aum", "copier_pnl"]:
                for period in ["7d", "30d", "90d", "all"]:
                    cache_key = f"binance:traders:list:{sort_by}:{period}"
                    await redis_conn.delete(cache_key)
                    cache_key = f"gate:traders:list:{sort_by}:{period}"
                    await redis_conn.delete(cache_key)
    except Exception as e:
        logger.warning(f"清除收藏缓存失败: {e}")

    return KolFavoriteResponse(
        id=favorite.id,
        kol_id=favorite.kol_id,
        kol_platform=favorite.kol_platform,
        kol_name=favorite.kol_name,
        created_at=favorite.created_at.isoformat() if favorite.created_at else ""
    )


@router.delete("/favorites/{favorite_id}")
async def remove_kol_favorite(
    favorite_id: int,
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db)
):
    """取消收藏 KOL"""
    # 在删除前提取用户信息，避免后续对象 detached 无法访问属性
    username = current_user.username
    result = await db.execute(
        select(KolFavorite).where(
            KolFavorite.id == favorite_id,
            KolFavorite.hl_user_id == current_user.id
        )
    )
    favorite = result.scalar_one_or_none()

    if not favorite:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="收藏记录不存在"
        )

    # 在删除前提取 kol_name，避免删除后对象 detached 无法访问属性
    kol_name = favorite.kol_name

    await db.delete(favorite)
    await db.commit()

    logger.info(f"用户 {username} 取消了 KOL 收藏: {kol_name}")

    # 清除相关缓存
    try:
        redis_conn = redis_client.redis_client
        if redis_conn:
            for sort_by in ["pnl", "roi", "mdd", "win_rate", "aum", "copier_pnl"]:
                for period in ["7d", "30d", "90d", "all"]:
                    cache_key = f"binance:traders:list:{sort_by}:{period}"
                    await redis_conn.delete(cache_key)
                    cache_key = f"gate:traders:list:{sort_by}:{period}"
                    await redis_conn.delete(cache_key)
    except Exception as e:
        logger.warning(f"清除收藏缓存失败: {e}")

    return {"success": True, "message": "取消收藏成功"}


# ============ KOL 搜索相关模型和函数 ============

QueryType = Literal["chinese", "digit", "letter", "mixed"]


class KolSearchItem(BaseModel):
    """KOL 搜索结果项"""
    platform: str = Field(..., description="平台: hyperliquid/binance/gate")
    platform_id: str = Field(..., description="平台ID")
    wallet_address: str = Field(..., description="钱包地址或账户ID")
    name: str = Field(..., description="名称/昵称")
    avatar_url: Optional[str] = Field(None, description="头像URL")
    aum: Optional[float] = Field(None, description="管理资产")
    pnl: Optional[float] = Field(None, description="盈亏金额")
    pnl_percentage: Optional[float] = Field(None, description="盈亏百分比")
    win_rate: Optional[float] = Field(None, description="胜率")
    followers: Optional[int] = Field(None, description="跟单人数")
    created_at: Optional[str] = Field(None, description="创建时间")


def _classify_query_type(q: str) -> QueryType:
    """判断查询类型
    
    - 中文: 包含中文字符
    - 数字: 仅包含数字
    - 字母: 仅包含英文字母
    - 混合: 包含多种类型字符
    """
    if not q:
        return "mixed"
    
    has_chinese = bool(re.search(r'[\u4e00-\u9fff]', q))
    has_digit = bool(re.search(r'\d', q))
    has_letter = bool(re.search(r'[a-zA-Z]', q))
    
    if has_chinese:
        return "chinese"
    elif has_digit and not has_letter:
        return "digit"
    elif has_letter and not has_digit:
        return "letter"
    else:
        return "mixed"


def _get_search_order(query_type: QueryType) -> List[str]:
    """根据查询类型获取搜索顺序"""
    orders = {
        "chinese": ["binance", "gate", "hyperliquid"],
        "digit": ["hyperliquid", "binance", "gate"],
        "letter": ["binance", "gate", "hyperliquid"],
        "mixed": ["hyperliquid", "binance", "gate"],
    }
    return orders.get(query_type, ["hyperliquid", "binance", "gate"])


async def _search_hyperliquid(db: AsyncSession, q: str) -> List[KolSearchItem]:
    """搜索 Hyperliquid KOL"""
    results = []
    pattern = f"%{q}%"

    result = await db.execute(
        select(HLWallet).where(
            HLWallet.is_active == True,
            (HLWallet.address.ilike(pattern)) |
            (HLWallet.display_address.ilike(pattern))
        )
    )
    wallets = result.scalars().all()

    for wallet in wallets:
        # 提取统计数据
        stats = wallet.stats_30d or wallet.stats_7d or wallet.stats_all or {}
        if isinstance(stats, dict):
            aum = stats.get("accountValue")
            pnl = stats.get("totalPnl")
            pnl_percentage = stats.get("roi")
            win_rate = stats.get("winRate")
        else:
            aum = pnl = pnl_percentage = win_rate = None
        
        created_at = wallet.created_at.isoformat() if wallet.created_at else None
        
        results.append(KolSearchItem(
            platform="hyperliquid",
            platform_id=wallet.address,
            wallet_address=wallet.address,
            name=wallet.display_address or wallet.address[:10] + "...",
            avatar_url=None,
            aum=aum,
            pnl=pnl,
            pnl_percentage=pnl_percentage,
            win_rate=win_rate,
            followers=None,
            created_at=created_at
        ))
    
    return results


async def _search_binance(db: AsyncSession, q: str) -> List[KolSearchItem]:
    """搜索 Binance KOL"""
    results = []
    pattern = f"%{q}%"

    result = await db.execute(
        select(BinancePortfolioData).where(
            BinancePortfolioData.is_active == True,
            (BinancePortfolioData.nickname.ilike(pattern)) |
            (BinancePortfolioData.portfolio_id.ilike(pattern))
        )
    )
    portfolios = result.scalars().all()

    for portfolio in portfolios:
        # 提取数据
        nickname = portfolio.nickname or f" trader_{portfolio.id}"
        avatar_url = portfolio.avatar_url
        
        # 优先使用30天数据
        roi_data = portfolio.roi_data or {}
        pnl_data = portfolio.pnl_data or {}
        win_rate_data = portfolio.win_rate_data or {}
        
        if isinstance(roi_data, dict):
            pnl_percentage = roi_data.get("30d") or roi_data.get("90d") or roi_data.get("7d")
        else:
            pnl_percentage = None
            
        if isinstance(pnl_data, dict):
            pnl = pnl_data.get("30d") or pnl_data.get("90d") or pnl_data.get("7d")
        else:
            pnl = None
            
        if isinstance(win_rate_data, dict):
            win_rate = win_rate_data.get("30d") or win_rate_data.get("90d") or win_rate_data.get("7d")
        else:
            win_rate = None
        
        created_at = portfolio.created_at.isoformat() if portfolio.created_at else None
        
        results.append(KolSearchItem(
            platform="binance",
            platform_id=portfolio.portfolio_id,
            wallet_address=portfolio.portfolio_id,
            name=nickname,
            avatar_url=avatar_url,
            aum=portfolio.aum,
            pnl=pnl,
            pnl_percentage=pnl_percentage,
            win_rate=win_rate,
            followers=portfolio.followers,
            created_at=created_at
        ))
    
    return results


async def _search_gate(db: AsyncSession, q: str) -> List[KolSearchItem]:
    """搜索 Gate KOL"""
    results = []
    pattern = f"%{q}%"

    result = await db.execute(
        select(GatePortfolioData).where(
            GatePortfolioData.is_active == True,
            (GatePortfolioData.nickname.ilike(pattern)) |
            (GatePortfolioData.portfolio_id.ilike(pattern))
        )
    )
    portfolios = result.scalars().all()

    for portfolio in portfolios:
        # 提取数据
        nickname = portfolio.nickname or f" trader_{portfolio.id}"
        avatar_url = portfolio.avatar_url
        
        # 优先使用30天数据
        roi_data = portfolio.roi_data or {}
        pnl_data = portfolio.pnl_data or {}
        win_rate_data = portfolio.win_rate_data or {}
        
        if isinstance(roi_data, dict):
            pnl_percentage = roi_data.get("30d") or roi_data.get("90d") or roi_data.get("7d")
        else:
            pnl_percentage = None
            
        if isinstance(pnl_data, dict):
            pnl = pnl_data.get("30d") or pnl_data.get("90d") or pnl_data.get("7d")
        else:
            pnl = None
            
        if isinstance(win_rate_data, dict):
            win_rate = win_rate_data.get("30d") or win_rate_data.get("90d") or win_rate_data.get("7d")
        else:
            win_rate = None
        
        created_at = portfolio.created_at.isoformat() if portfolio.created_at else None
        
        results.append(KolSearchItem(
            platform="gate",
            platform_id=portfolio.portfolio_id,
            wallet_address=portfolio.portfolio_id,
            name=nickname,
            avatar_url=avatar_url,
            aum=portfolio.aum,
            pnl=pnl,
            pnl_percentage=pnl_percentage,
            win_rate=win_rate,
            followers=portfolio.followers,
            created_at=created_at
        ))
    
    return results


def _merge_and_sort_results(
    results_dict: dict, 
    search_order: List[str]
) -> List[KolSearchItem]:
    """合并搜索结果并按搜索顺序排序"""
    merged = []
    for platform in search_order:
        if platform in results_dict:
            merged.extend(results_dict[platform])
    return merged


# ============ KOL 搜索 API ============

@router.get("/search", response_model=ApiListResponse[KolSearchItem])
async def search_kol(
    q: str = Query(..., min_length=4, description="搜索关键词，最少4个字符"),
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(10, ge=1, le=100, description="每页数量"),
    db: AsyncSession = Depends(get_async_db)
):
    """KOL 聚合搜索
    
    搜索三个平台的公开Portfolio数据：
    - Hyperliquid: HLWallet 表
    - Binance: BinancePortfolioData 表
    - Gate: GatePortfolioData 表
    
    搜索优先级：
    - 中文查询: Binance → Gate → Hyperliquid
    - 数字查询: Hyperliquid → Binance → Gate
    - 字母查询: Binance → Gate → Hyperliquid
    - 混合查询: Hyperliquid → Binance → Gate
    """
    # 验证搜索关键词长度
    if len(q) < 4:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="搜索关键词最少需要4个字符"
        )
    
    # 判断查询类型并获取搜索顺序
    query_type = _classify_query_type(q)
    search_order = _get_search_order(query_type)
    
    logger.info(f"KOL搜索: q={q}, query_type={query_type}, search_order={search_order}")
    
    # 执行搜索
    results_dict = {}
    for platform in search_order:
        if platform == "hyperliquid":
            results_dict["hyperliquid"] = await _search_hyperliquid(db, q)
        elif platform == "binance":
            results_dict["binance"] = await _search_binance(db, q)
        elif platform == "gate":
            results_dict["gate"] = await _search_gate(db, q)
    
    # 合并结果
    all_results = _merge_and_sort_results(results_dict, search_order)
    total = len(all_results)
    
    # 分页
    start = (page - 1) * page_size
    end = start + page_size
    paginated_results = all_results[start:end]
    
    return ApiListResponse(
        success=True,
        data=paginated_results,
        total=total,
        page=page,
        pageSize=page_size
    )
