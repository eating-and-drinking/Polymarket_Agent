"""
Hyperliquid 跟单管理 API 端点
"""

from datetime import date, datetime, timedelta, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from app.api.endpoints.auth import get_current_admin_user
from app.api.endpoints.hyperliquid_auth import get_current_hl_user
from app.core.database import get_db
from app.models.hyperliquid_models import (
    BinanceKolAccount,
    BinancePortfolioData,
    CopyExecutionMode,
    CopyStatus,
    GateKolAccount,
    GatePortfolioData,
    HLCopyConfig,
    HLCopyPosition,
    HLCopyTrade,
    HLUser,
    HLWallet,
)
from app.services.hyperliquid.copy_trade.signal_processor import REVERSE_SYMBOL_MAPPING
from app.services.hyperliquid.funding.access_service import CopyTradeAccessService
from app.models.models import User
from app.services.hyperliquid.copy_trade import get_follow_master
from app.services.hyperliquid.trading.statistics_service import StatisticsService
from app.services.shared.kol_notification import notify_kol_change
from app.utils.logger import setup_logger


def format_utc_time(dt: datetime) -> str:
    if not dt:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def get_coin_icon_name(coin: str) -> str:
    """获取币种的 icon 名称（用于 Hyperliquid logo URL）"""
    if not coin:
        return ""

    # k 开头的特殊币种列表（保持原始大小写）
    k_prefixed_coins = ["kPEPE", "kBONK", "kDOGS", "kFLOKI", "kLUNC", "kNEIRO", "kSHIB"]

    # 检查是否是 k 开头的特殊币种
    if coin in k_prefixed_coins:
        # 去掉 k 前缀，保持后面的大小写
        return coin[1:]

    # 其他币种直接返回
    return coin


def get_hyperliquid_coin_name(binance_symbol: str) -> str:
    """将币安交易对转换回 Hyperliquid 币名（用于前端显示）"""
    if not binance_symbol:
        return ""

    # 检查是否在反向映射表中
    if binance_symbol in REVERSE_SYMBOL_MAPPING:
        return REVERSE_SYMBOL_MAPPING[binance_symbol]

    # 默认去掉 USDT 后缀
    return binance_symbol.replace("USDT", "")


def get_coin_icon_url(coin: str) -> str:
    if not coin:
        return ""
    icon_name = get_coin_icon_name(coin)
    return f"https://app.hyperliquid.xyz/coins/{icon_name}.svg"


def _get_trade_pnl(trade: "HLCopyTrade", db: Session) -> float:
    trade_pnl = trade.pnl  # type: ignore[assignment]
    # 防止 trade_pnl 为 SQLAlchemy Column 类型
    if trade_pnl is not None and not hasattr(trade_pnl, "expression"):
        # Only try float conversion if trade_pnl is a primitive type
        if isinstance(trade_pnl, (int, float, str)):
            try:
                if float(trade_pnl) != 0.0:
                    return float(trade_pnl)
            except Exception:
                pass

    trade_type = str(trade.trade_type) if getattr(trade, "trade_type", None) is not None else ""
    if trade_type in ("open", "add"):
        return 0.0

    trade_position_id = trade.position_id  # type: ignore[assignment]
    if trade_type in ("reduce", "close") and trade_position_id is not None:
        position = db.query(HLCopyPosition).filter(HLCopyPosition.id == trade_position_id).first()
        if position is not None:
            pos_avg_entry = float(position.avg_entry_price) if position.avg_entry_price else 0.0  # type: ignore[assignment]
            if pos_avg_entry > 0:
                trade_size = (
                    float(trade.executed_quantity)
                    if trade.executed_quantity
                    else (float(trade.size) if trade.size else 0.0)
                )  # type: ignore[assignment]
                exit_price = (
                    float(trade.entry_price) if trade.entry_price else (float(trade.price) if trade.price else 0.0)
                )  # type: ignore[assignment]

                if trade_size <= 0 or exit_price <= 0:
                    return 0.0

                position_side = str(position.side) if position.side else ""  # type: ignore[assignment]
                if position_side == "LONG":
                    pnl = (exit_price - pos_avg_entry) * trade_size
                else:
                    pnl = (pos_avg_entry - exit_price) * trade_size

                return round(float(pnl), 4)

    return 0.0


logger = setup_logger(__name__)
router = APIRouter()


def _should_use_hyperliquid_agent_mode(execution_mode: Optional[str]) -> bool:
    """只有选择 hyperliquid_agent，才接入资金钱包和 Agent 跟单链路。"""
    return (execution_mode or CopyExecutionMode.BINANCE.value) == CopyExecutionMode.HYPERLIQUID_AGENT.value


class CreateCopyConfigRequest(BaseModel):
    wallet_address: str = Field(...)
    name: Optional[str] = Field(None, max_length=100)
    copy_mode: str = Field("ratio")
    copy_ratio: float = Field(1.0, ge=0.1, le=10.0)
    fixed_amount: Optional[float] = Field(None, ge=5)
    max_position_size: Optional[float] = Field(None, ge=0)
    min_position_size: Optional[float] = Field(5.0, ge=0.1)
    stop_loss_percent: Optional[float] = Field(None, ge=0, le=95)
    take_profit_percent: Optional[float] = Field(None, ge=0, le=2000)
    copy_long: bool = Field(True)
    copy_short: bool = Field(True)
    max_leverage: float = Field(50.0, ge=1.0, le=50.0)
    allowed_symbols: List[str] = Field(default_factory=list)
    blocked_symbols: List[str] = Field(default_factory=list)
    source_platform: str = Field("hyperliquid")  # hyperliquid | binance | gate
    execution_mode: str = Field(CopyExecutionMode.HYPERLIQUID_AGENT.value, description="跟单执行方式: binance | hyperliquid_agent")
    funding_wallet_id: Optional[int] = Field(None, description="Hyperliquid Agent 执行方式绑定的资金钱包 ID")
    kol_account_id: Optional[int] = Field(None, description="小号ID (Binance/Gate 专用)")
    kol_id: Optional[str] = Field(None, description="KOL在平台的ID (portfolio_id/leader_id)")


class UpdateCopyConfigRequest(BaseModel):
    copy_ratio: Optional[float] = Field(None, ge=0.1, le=10.0)
    max_position_size: Optional[float] = Field(None, ge=0)
    min_position_size: Optional[float] = Field(None, ge=0.1)
    stop_loss_percent: Optional[float] = Field(None, ge=0, le=95)
    take_profit_percent: Optional[float] = Field(None, ge=0, le=2000)
    copy_long: Optional[bool] = None
    copy_short: Optional[bool] = None
    max_leverage: Optional[float] = Field(None, ge=1.0, le=50.0)
    allowed_symbols: Optional[List[str]] = None
    blocked_symbols: Optional[List[str]] = None


class CopyConfigResponse(BaseModel):
    id: int
    wallet_address: str
    trader_wallet: Optional[str] = None
    name: Optional[str]
    status: str
    network: str = "mainnet"
    copy_ratio: float
    max_position_size: Optional[float]
    min_position_size: Optional[float]
    stop_loss_percent: Optional[float]
    take_profit_percent: Optional[float]
    copy_long: bool
    copy_short: bool
    max_leverage: float
    allowed_symbols: List[str]
    blocked_symbols: List[str]
    source_platform: str = "hyperliquid"  # 跟单来源平台
    execution_mode: str = CopyExecutionMode.HYPERLIQUID_AGENT.value  # 跟单执行方式
    total_copied_trades: int
    successful_trades: int
    failed_trades: int
    total_pnl: float
    created_at: str
    started_at: Optional[str]
    stopped_at: Optional[str]


@router.post("/create", response_model=CopyConfigResponse)
async def create_copy_config(
    request: CreateCopyConfigRequest, current_user: HLUser = Depends(get_current_hl_user), db: Session = Depends(get_db)
):
    """
    创建跟单配置

    需要会员权限：hl_copy（免费用户 7 天试用）
    """
    try:
        # 检查会员权限
        from app.services.hyperliquid.premium.membership_service import get_membership_service

        # 在 await 调用之前提取用户属性，避免 MissingGreenlet 错误
        is_premium = bool(current_user.is_premium)
        has_binance = bool(current_user.has_binance_config)
        is_demo = bool(current_user.is_demo)

        membership_service = get_membership_service()
        has_access, remaining_days = await membership_service.check_feature_access(db, current_user.id, "hl_copy")
        if not has_access:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="您没有跟单Hyperliquid策略的权限，请升级会员后使用"
            )
        if is_premium and not has_binance and not is_demo:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="VIP用户必须先绑定币安账户才能跟单")

        wallet = db.query(HLWallet).filter(HLWallet.address == request.wallet_address).first()

        if not wallet:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="钱包不存在")

        # 只检查活跃的配置（ACTIVE 和 PAUSED）
        existing = (
            db.query(HLCopyConfig)
            .filter(
                HLCopyConfig.user_id == current_user.id,
                HLCopyConfig.wallet_id == wallet.id,
                HLCopyConfig.status.in_([CopyStatus.ACTIVE, CopyStatus.PAUSED]),
            )
            .first()
        )

        if existing:
            status_text = "运行中" if existing.status == CopyStatus.ACTIVE else "已暂停"
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"该钱包已有跟单配置（状态：{status_text}），请先删除或停止现有配置",
            )

        execution_mode = request.execution_mode or CopyExecutionMode.BINANCE.value
        funding_wallet = None
        activation_required_snapshot = False
        agent_address_snapshot = None

        if _should_use_hyperliquid_agent_mode(execution_mode):
            if request.funding_wallet_id is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Hyperliquid Agent 跟单必须选择资金钱包",
                )
            try:
                # Hyperliquid Agent 跟单必须显式绑定一个资金钱包，避免默认钱包变更后
                funding_wallet = await CopyTradeAccessService(db).assert_wallet_ready_for_binding(
                    current_user.id,
                    request.funding_wallet_id,
                )
                activation_required_snapshot = True
                agent_address_snapshot = funding_wallet.agent_address
            except ValueError as exc:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))

        # 验证 Binance/Gate 小号绑定关系
        if request.source_platform in ["binance", "gate"]:
            if not request.kol_account_id:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="该功能正在紧急开发中，敬请期待")

            if request.source_platform == "binance":
                # 检查用户是否绑定了该 Binance 小号
                from app.models.hyperliquid_models import BinanceKolAccount

                kol_account = (
                    db.query(BinanceKolAccount)
                    .filter(
                        BinanceKolAccount.id == request.kol_account_id,
                        BinanceKolAccount.user_id == current_user.id,
                        BinanceKolAccount.is_active == True,
                    )
                    .first()
                )
                if not kol_account:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST, detail="该功能正在紧急开发中，敬请期待"
                    )
            else:  # gate
                # 检查用户是否绑定了该 Gate 小号
                from app.models.hyperliquid_models import GateKolAccount

                kol_account = (
                    db.query(GateKolAccount)
                    .filter(
                        GateKolAccount.id == request.kol_account_id,
                        GateKolAccount.user_id == current_user.id,
                        GateKolAccount.is_active == True,
                    )
                    .first()
                )
                if not kol_account:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST, detail="该功能正在紧急开发中，敬请期待"
                    )

        config = HLCopyConfig(
            user_id=current_user.id,
            wallet_id=wallet.id,
            funding_wallet_id=funding_wallet.id if funding_wallet else None,
            name=request.name,
            status=CopyStatus.ACTIVE,
            copy_mode=request.copy_mode,
            copy_ratio=request.copy_ratio,
            fixed_amount=request.fixed_amount,
            max_position_size=request.max_position_size,
            min_position_size=request.min_position_size,
            stop_loss_percent=request.stop_loss_percent,
            take_profit_percent=request.take_profit_percent,
            copy_long=request.copy_long,
            copy_short=request.copy_short,
            max_leverage=request.max_leverage,
            allowed_symbols=request.allowed_symbols,
            blocked_symbols=request.blocked_symbols,
            source_platform=request.source_platform,
            execution_mode=execution_mode,
            activation_required_snapshot=activation_required_snapshot,
            agent_address_snapshot=agent_address_snapshot,
            kol_account_id=request.kol_account_id,
            kol_id=request.kol_id,
            started_at=datetime.now(),
        )

        db.add(config)
        db.commit()
        db.refresh(config)

        try:
            master = get_follow_master()
            await master.add_config(config.id)  # type: ignore[assignment]
            logger.debug(f"跟单配置已创建并启动: config_id={config.id}")
        except Exception as e:
            logger.warning(f"跟单配置创建成功，但启动失败: {e}")

        logger.info(f"用户 {current_user.username} 创建跟单配置: wallet={wallet.address[:8]}...")

        # 通知 follower KOL 配置变更
        kol_id = config.kol_id or wallet.id
        platform = config.source_platform or "hyperliquid"
        notify_kol_change(kol_id, platform, action="create")

        # 提取值以避免类型检查问题
        config_id: int = config.id  # type: ignore[assignment]
        config_status: str = str(config.status.value)
        config_name: Optional[str] = str(config.name) if config.name else None  # type: ignore[assignment]
        max_pos: Optional[float] = float(config.max_position_size) if config.max_position_size else None  # type: ignore[assignment]
        min_pos: Optional[float] = float(config.min_position_size) if config.min_position_size else None  # type: ignore[assignment]
        stop_loss: Optional[float] = float(config.stop_loss_percent) if config.stop_loss_percent else None  # type: ignore[assignment]
        take_profit: Optional[float] = float(config.take_profit_percent) if config.take_profit_percent else None  # type: ignore[assignment]
        max_lev: Optional[float] = float(config.max_leverage) if config.max_leverage is not None else None  # type: ignore[assignment]
        allowed: List[str] = list(config.allowed_symbols) if config.allowed_symbols else []  # type: ignore[assignment]
        blocked: List[str] = list(config.blocked_symbols) if config.blocked_symbols else []  # type: ignore[assignment]
        source: str = str(config.source_platform) if config.source_platform else "hyperliquid"  # type: ignore[assignment]
        config_execution_mode: str = (
            str(config.execution_mode) if getattr(config, "execution_mode", None) else CopyExecutionMode.BINANCE.value
        )
        symbol: str = ""  # type: ignore[assignment]
        total_copied: int = int(config.total_copied_trades) if config.total_copied_trades is not None else 0  # type: ignore[assignment]
        successful: int = int(config.successful_trades) if config.successful_trades is not None else 0  # type: ignore[assignment]
        failed: int = int(config.failed_trades) if config.failed_trades is not None else 0  # type: ignore[assignment]
        total_pnl_val: float = float(config.total_pnl) if config.total_pnl is not None else 0.0  # type: ignore[assignment]
        created_at_val = config.created_at
        started_at_val = config.started_at
        stopped_at_val = config.stopped_at
        started_at_str: Optional[str] = started_at_val.isoformat() if started_at_val else None  # type: ignore[assignment]
        stopped_at_str: Optional[str] = stopped_at_val.isoformat() if stopped_at_val else None  # type: ignore[assignment]

        return CopyConfigResponse(
            id=config_id,
            wallet_address=wallet.address,  # type: ignore[assignment]
            name=config_name,
            status=config_status,
            copy_ratio=config.copy_ratio,  # type: ignore[assignment]
            max_position_size=max_pos,
            min_position_size=min_pos,
            stop_loss_percent=stop_loss,
            take_profit_percent=take_profit,
            copy_long=config.copy_long if config.copy_long is not None else True,  # type: ignore[assignment]
            copy_short=config.copy_short if config.copy_short is not None else True,  # type: ignore[assignment]
            max_leverage=max_lev if max_lev is not None else 1.0,
            allowed_symbols=allowed,
            blocked_symbols=blocked,
            source_platform=source,
            execution_mode=config_execution_mode,
            total_copied_trades=total_copied,
            successful_trades=successful,
            failed_trades=failed,
            total_pnl=total_pnl_val,
            created_at=created_at_val.isoformat(),
            started_at=started_at_str,
            stopped_at=stopped_at_str,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"创建跟单配置失败: {e}")
        db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"创建失败: {str(e)}")


@router.get("/list", response_model=List[CopyConfigResponse])
async def list_copy_configs(current_user: HLUser = Depends(get_current_hl_user), db: Session = Depends(get_db)):

    try:
        configs = (
            db.query(HLCopyConfig)
            .options(joinedload(HLCopyConfig.wallet))
            .filter(HLCopyConfig.user_id == current_user.id, HLCopyConfig.status != CopyStatus.STOPPED)
            .order_by(HLCopyConfig.created_at.desc())
            .all()
        )

        result = []
        for config in configs:
            wallet = config.wallet
            if not wallet or not hasattr(wallet, "address") or wallet.address is None:
                logger.warning(f"跟单配置 {config.id} 的钱包不存在或无效，跳过")
                continue

            trader_wallet = getattr(current_user, "hl_wallet_address", None)

            # 提取值以避免类型检查问题
            config_id: int = config.id  # type: ignore[assignment]
            config_status: str = str(config.status.value)
            config_name: Optional[str] = str(config.name) if config.name else None  # type: ignore[assignment]
            max_pos: Optional[float] = float(config.max_position_size) if config.max_position_size else None  # type: ignore[assignment]
            min_pos: Optional[float] = float(config.min_position_size) if config.min_position_size else None  # type: ignore[assignment]
            stop_loss: Optional[float] = float(config.stop_loss_percent) if config.stop_loss_percent else None  # type: ignore[assignment]
            take_profit: Optional[float] = float(config.take_profit_percent) if config.take_profit_percent else None  # type: ignore[assignment]
            max_lev: Optional[float] = float(config.max_leverage) if config.max_leverage is not None else None  # type: ignore[assignment]
            allowed: List[str] = list(config.allowed_symbols) if config.allowed_symbols else []  # type: ignore[assignment]
            blocked: List[str] = list(config.blocked_symbols) if config.blocked_symbols else []  # type: ignore[assignment]
            source: str = str(config.source_platform) if config.source_platform else "hyperliquid"  # type: ignore[assignment]
            config_execution_mode: str = (
                str(config.execution_mode)
                if getattr(config, "execution_mode", None)
                else CopyExecutionMode.BINANCE.value
            )
            symbol: str = ""  # type: ignore[assignment]
            total_copied: int = int(config.total_copied_trades) if config.total_copied_trades is not None else 0  # type: ignore[assignment]
            successful: int = int(config.successful_trades) if config.successful_trades is not None else 0  # type: ignore[assignment]
            failed: int = int(config.failed_trades) if config.failed_trades is not None else 0  # type: ignore[assignment]
            total_pnl_val: float = float(config.total_pnl) if config.total_pnl is not None else 0.0  # type: ignore[assignment]
            created_at_val = config.created_at
            started_at_val = config.started_at
            stopped_at_val = config.stopped_at
            started_at_str: Optional[str] = started_at_val.isoformat() if started_at_val else None  # type: ignore[assignment]
            stopped_at_str: Optional[str] = stopped_at_val.isoformat() if stopped_at_val else None  # type: ignore[assignment]

            result.append(
                CopyConfigResponse(
                    id=config_id,
                    wallet_address=wallet.address,
                    trader_wallet=trader_wallet,
                    name=config_name,
                    status=config_status,
                    network="mainnet",
                    copy_ratio=config.copy_ratio,  # type: ignore[assignment]
                    max_position_size=max_pos,
                    min_position_size=min_pos,
                    stop_loss_percent=stop_loss,
                    take_profit_percent=take_profit,
                    copy_long=config.copy_long if config.copy_long is not None else True,  # type: ignore[assignment]
                    copy_short=config.copy_short if config.copy_short is not None else True,  # type: ignore[assignment]
                    max_leverage=max_lev if max_lev is not None else 1.0,
                    allowed_symbols=allowed,
                    blocked_symbols=blocked,
                    source_platform=source,
                    execution_mode=config_execution_mode,
                    total_copied_trades=total_copied,
                    successful_trades=successful,
                    failed_trades=failed,
                    total_pnl=total_pnl_val,
                    created_at=created_at_val.isoformat(),
                    started_at=started_at_str,
                    stopped_at=stopped_at_str,
                )
            )

        return result

    except Exception as e:
        logger.exception(f"获取跟单配置列表失败: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"获取失败: {str(e)}")


@router.get("/admin/list")
async def admin_list_all_copy_configs(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    status: Optional[str] = Query(None),
    user_id: Optional[int] = Query(None),
    search: Optional[str] = Query(None),
    current_admin: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db),
):
    try:
        query = db.query(HLCopyConfig)

        if status:
            query = query.filter(HLCopyConfig.status == status)
        if user_id:
            query = query.filter(HLCopyConfig.user_id == user_id)
        if search:
            query = query.join(HLWallet).filter(HLWallet.address.ilike(f"%{search}%"))

        total = query.count()
        configs = query.order_by(HLCopyConfig.created_at.desc()).offset((page - 1) * limit).limit(limit).all()

        result = []
        # 批量查询 users
        user_ids = list({c.user_id for c in configs if c.user_id})
        users_map = {u.id: u for u in db.query(HLUser).filter(HLUser.id.in_(user_ids)).all()}

        for config in configs:
            user = users_map.get(config.user_id)
            # 提取值以避免类型检查问题
            config_id: int = config.id  # type: ignore[assignment]
            config_user_id: int = config.user_id  # type: ignore[assignment]
            config_status: str = str(config.status.value) if config.status else "unknown"  # type: ignore[assignment]
            max_pos: Optional[float] = float(config.max_position_size) if config.max_position_size else None  # type: ignore[assignment]
            min_pos: Optional[float] = float(config.min_position_size) if config.min_position_size else None  # type: ignore[assignment]
            stop_loss: Optional[float] = float(config.stop_loss_percent) if config.stop_loss_percent else None  # type: ignore[assignment]
            take_profit: Optional[float] = float(config.take_profit_percent) if config.take_profit_percent else None  # type: ignore[assignment]
            max_lev: Optional[float] = float(config.max_leverage) if config.max_leverage is not None else None  # type: ignore[assignment]
            total_copied: int = int(config.total_copied_trades) if config.total_copied_trades is not None else 0  # type: ignore[assignment]
            successful: int = int(config.successful_trades) if config.successful_trades is not None else 0  # type: ignore[assignment]
            failed: int = int(config.failed_trades) if config.failed_trades is not None else 0  # type: ignore[assignment]
            total_pnl_val: float = float(config.total_pnl) if config.total_pnl else 0.0  # type: ignore[assignment]
            created_at_val = config.created_at
            created_at_str: Optional[str] = created_at_val.isoformat() if created_at_val else None  # type: ignore[assignment]
            wallet_addr: str = config.wallet.address if config.wallet else "-"
            username_val: str = user.username if user else "-"  # type: ignore[assignment]

            result.append(
                {
                    "id": config_id,
                    "user_id": config_user_id,
                    "username": username_val,
                    "wallet_address": wallet_addr,
                    "status": config_status,
                    "copy_ratio": config.copy_ratio,
                    "max_position_size": max_pos,
                    "min_position_size": min_pos,
                    "stop_loss_percent": stop_loss,
                    "take_profit_percent": take_profit,
                    "copy_long": config.copy_long,
                    "copy_short": config.copy_short,
                    "max_leverage": max_lev,
                    "total_copied_trades": total_copied,
                    "successful_trades": successful,
                    "failed_trades": failed,
                    "total_pnl": total_pnl_val,
                    "created_at": created_at_str,
                }
            )
        return {"success": True, "data": result, "total": total, "page": page, "limit": limit}
    except Exception as e:
        logger.exception(f"管理员获取跟单配置列表失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取失败: {str(e)}")


@router.get("/admin/users")
async def admin_list_users(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    search: Optional[str] = Query(None),
    is_premium: Optional[bool] = Query(None),
    current_admin: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db),
):
    """[管理员] 获取所有跟单用户"""
    try:
        query = db.query(HLUser)

        if search:
            query = query.filter(or_(HLUser.username.ilike(f"%{search}%"), HLUser.email.ilike(f"%{search}%")))

        if is_premium is not None:
            query = query.filter(HLUser.is_premium == is_premium)

        total = query.count()
        users = query.order_by(HLUser.created_at.desc()).offset((page - 1) * limit).limit(limit).all()

        result = []
        # 批量查询所有 configs
        user_id_list = [u.id for u in users]
        all_configs = db.query(HLCopyConfig).filter(HLCopyConfig.user_id.in_(user_id_list)).all()
        from collections import defaultdict
        configs_by_user: dict = defaultdict(list)
        for c in all_configs:
            configs_by_user[c.user_id].append(c)

        for user in users:
            user_configs = configs_by_user.get(user.id, [])
            config_count = len(user_configs)
            configs = user_configs
            # 提取值以避免类型检查问题
            config_summary = []
            for c in configs:
                c_id: int = c.id  # type: ignore[assignment]
                c_wallet: str = (c.wallet.address[:8] + "...") if c.wallet else "-"  # type: ignore[union-attr]
                c_status: str = str(c.status.value) if c.status else "unknown"  # type: ignore[assignment]
                config_summary.append({"id": c_id, "wallet": c_wallet, "status": c_status, "copy_ratio": c.copy_ratio})

            user_id_val: int = user.id  # type: ignore[assignment]
            premium_expires: Optional[str] = user.premium_expires_at.isoformat() if user.premium_expires_at else None  # type: ignore[union-attr]
            binance_key: Optional[str] = (user.binance_api_key[:8] + "...") if user.binance_api_key else None  # type: ignore[union-attr]
            last_login: Optional[str] = user.last_login_at.isoformat() if user.last_login_at else None  # type: ignore[union-attr]
            created_at_str: str = user.created_at.isoformat()  # type: ignore[union-attr]

            result.append(
                {
                    "id": user_id_val,
                    "username": user.username,
                    "email": user.email,
                    "is_active": user.is_active,
                    "is_premium": user.is_premium,
                    "premium_expires_at": premium_expires,
                    "has_binance_config": user.has_binance_config,
                    "binance_api_key": binance_key,
                    "config_count": config_count,
                    "configs": config_summary,
                    "last_login": last_login,
                    "created_at": created_at_str,
                }
            )
        return {"success": True, "data": result, "total": total, "page": page, "limit": limit}
    except Exception as e:
        logger.exception(f"管理员获取用户列表失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取失败: {str(e)}")


@router.get("/admin/trades")
async def admin_list_trades(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    status_filter: Optional[str] = Query(None),
    symbol: Optional[str] = Query(None),
    start_time: Optional[str] = Query(None),
    end_time: Optional[str] = Query(None),
    current_admin: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db),
):
    """[管理员] 获取所有跟单记录"""
    try:
        query = db.query(HLCopyTrade)

        if status_filter:
            statuses = [item.strip() for item in status_filter.split(",") if item.strip()]
            if statuses:
                query = query.filter(HLCopyTrade.status.in_(statuses))

        if symbol:
            query = query.filter(HLCopyTrade.symbol.ilike(f"%{symbol.strip()}%"))

        if start_time:
            try:
                start_dt = datetime.fromisoformat(start_time.replace("Z", "+00:00"))
                query = query.filter(HLCopyTrade.created_at >= start_dt)
            except ValueError:
                raise HTTPException(status_code=400, detail="开始时间格式无效")

        if end_time:
            try:
                end_dt = datetime.fromisoformat(end_time.replace("Z", "+00:00"))
                query = query.filter(HLCopyTrade.created_at <= end_dt)
            except ValueError:
                raise HTTPException(status_code=400, detail="结束时间格式无效")

        total = query.count()
        trades = query.order_by(HLCopyTrade.created_at.desc()).offset((page - 1) * limit).limit(limit).all()
        result = []
        for trade in trades:
            # 提取值以避免类型检查问题
            trade_id: int = trade.id  # type: ignore[assignment]
            trade_config_id: int = trade.config_id  # type: ignore[assignment]
            trade_price: float = float(trade.price) if trade.price else 0.0  # type: ignore[assignment]
            trade_leverage: float = float(trade.leverage) if trade.leverage else 0.0  # type: ignore[assignment]
            trade_pnl: float = float(trade.pnl) if trade.pnl else 0.0  # type: ignore[assignment]
            trade_size: float = float(trade.size) if trade.size else 0.0  # type: ignore[assignment]
            created_at_val = trade.created_at
            created_at_str: str = created_at_val.isoformat() if created_at_val else ""  # type: ignore[assignment]
            executed_at_val = trade.executed_at
            executed_at_str: Optional[str] = executed_at_val.isoformat() if executed_at_val else None  # type: ignore[assignment]

            result.append(
                {
                    "id": trade_id,
                    "config_id": trade_config_id,
                    "source_wallet": trade.source_wallet,
                    "symbol": trade.symbol,
                    "side": trade.side,
                    "size": trade_size,
                    "price": trade_price,
                    "leverage": trade_leverage,
                    "status": trade.status,
                    "pnl": trade_pnl,
                    "error_message": trade.error_message,
                    "created_at": created_at_str,
                    "executed_at": executed_at_str,
                }
            )
        return {"success": True, "data": result, "total": total, "page": page, "limit": limit}
    except Exception as e:
        logger.exception(f"管理员获取跟单记录失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取失败: {str(e)}")


@router.get("/admin/wallets")
async def admin_list_wallets(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    search: Optional[str] = Query(None),
    current_admin: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db),
):
    """[管理员] 获取所有被跟单的钱包（只返回有跟单配置的钱包）"""
    try:
        # 只查询有跟单配置的钱包
        wallet_ids_query = db.query(HLCopyConfig.wallet_id).distinct()
        all_wallet_ids = [w[0] for w in wallet_ids_query.all() if w[0]]

        if not all_wallet_ids:
            return {"success": True, "data": [], "total": 0, "page": page, "limit": limit}

        query = db.query(HLWallet).filter(HLWallet.id.in_(all_wallet_ids))

        if search:
            query = query.filter(HLWallet.address.ilike(f"%{search}%"))

        total = query.count()

        wallets = query.order_by(HLWallet.id.desc()).offset((page - 1) * limit).limit(limit).all()

        # 批量查询所有相关 configs 和 users
        wallet_id_list = [w.id for w in wallets]
        configs_all = (
            db.query(HLCopyConfig)
            .filter(HLCopyConfig.wallet_id.in_(wallet_id_list))
            .all()
        )
        user_ids = list({c.user_id for c in configs_all if c.user_id})
        users_map = {
            u.id: u
            for u in db.query(HLUser).filter(HLUser.id.in_(user_ids)).all()
        }
        # 按 wallet_id 分组
        from collections import defaultdict
        configs_by_wallet: dict = defaultdict(list)
        for c in configs_all:
            configs_by_wallet[c.wallet_id].append(c)

        result = []
        for wallet in wallets:
            followers = []
            for config in configs_by_wallet.get(wallet.id, []):
                user = users_map.get(config.user_id)
                if user:
                    if config.status:
                        config_status = str(config.status.value) if hasattr(config.status, 'value') else str(config.status)
                    else:
                        config_status = "unknown"
                    followers.append({
                        "user_id": user.id,
                        "username": user.username,
                        "status": config_status,
                        "copy_ratio": config.copy_ratio,
                    })

            display_addr: str = wallet.display_address or (wallet.address[:8] + "...")  # type: ignore[union-attr]
            if wallet.category:
                category = str(wallet.category.value) if hasattr(wallet.category, 'value') else str(wallet.category)
            else:
                category = "all"

            # 从 stats_all JSON 解析 pnl / roi
            stats_all = wallet.stats_all or {}
            total_pnl_val = float(stats_all.get('pnl') or stats_all.get('total_realized_pnl') or 0)
            roi_val = float(stats_all.get('roi') or 0)

            result.append({
                "id": wallet.id,
                "address": wallet.address,
                "display_address": display_addr,
                "category": category,
                "follower_count": len(followers),
                "followers": followers,
                "total_pnl": total_pnl_val,
                "roi": roi_val,
            })
        return {"success": True, "data": result, "total": total, "page": page, "limit": limit}
    except Exception as e:
        logger.exception(f"管理员获取钱包列表失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取失败: {str(e)}")


@router.post("/admin/user/{user_id}/premium")
async def admin_grant_premium(
    user_id: int, current_admin: User = Depends(get_current_admin_user), db: Session = Depends(get_db)
):
    """[管理员] 开通/续费年度会员"""
    user = db.query(HLUser).filter(HLUser.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")

    try:
        now = datetime.now(timezone.utc)

        # 提取值以避免类型检查问题
        user_is_premium = bool(user.is_premium) if user.is_premium is not None else False  # type: ignore[assignment]
        user_expires_at = user.premium_expires_at  # type: ignore[assignment]

        # 如果已是会员且未过期，在原有基础上续费
        if user_is_premium and user_expires_at is not None and user_expires_at > now:  # type: ignore[assignment]
            new_expiry = user_expires_at + timedelta(days=365)
        else:
            new_expiry = now + timedelta(days=365)

        setattr(user, "is_premium", True)
        setattr(user, "premium_expires_at", new_expiry)
        db.commit()

        logger.info(f"管理员 {current_admin.username} 为用户 {user.username} 开通年度会员，到期时间: {new_expiry}")
        return {"success": True, "message": f"已为 {user.username} 开通年度会员", "expires_at": new_expiry.isoformat()}
    except Exception as e:
        logger.exception(f"开通会员失败: {e}")
        raise HTTPException(status_code=500, detail=f"开通失败: {str(e)}")


@router.post("/admin/config/{config_id}/start")
async def admin_start_copy(
    config_id: int, current_admin: User = Depends(get_current_admin_user), db: Session = Depends(get_db)
):
    """[管理员] 启动跟单配置"""
    config = db.query(HLCopyConfig).filter(HLCopyConfig.id == config_id).first()
    if not config:
        raise HTTPException(status_code=404, detail="配置不存在")
    try:
        master = get_follow_master()
        config_id_val: int = config.id  # type: ignore[assignment]
        await master.add_config(config_id_val)
        return {"success": True, "message": "跟单已启动"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"启动失败: {str(e)}")


@router.post("/admin/config/{config_id}/stop")
async def admin_stop_copy(
    config_id: int, current_admin: User = Depends(get_current_admin_user), db: Session = Depends(get_db)
):
    """[管理员] 停止跟单配置"""
    config = db.query(HLCopyConfig).filter(HLCopyConfig.id == config_id).first()
    if not config:
        raise HTTPException(status_code=404, detail="配置不存在")
    try:
        master = get_follow_master()
        config_id_val: int = config.id  # type: ignore[assignment]
        await master.pause_config(config_id_val)
        return {"success": True, "message": "跟单已暂停"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"停止失败: {str(e)}")


@router.delete("/admin/config/{config_id}")
async def admin_delete_copy_config(
    config_id: int, current_admin: User = Depends(get_current_admin_user), db: Session = Depends(get_db)
):
    """[管理员] 删除跟单配置（软删除）"""
    config = db.query(HLCopyConfig).filter(HLCopyConfig.id == config_id).first()
    if not config:
        raise HTTPException(status_code=404, detail="配置不存在")
    try:
        master = get_follow_master()
        await master.stop_config(config.id)  # type: ignore[assignment]
        # 软删除：设置状态为 STOPPED，保留交易和仓位记录
        config.status = CopyStatus.STOPPED  # type: ignore[assignment]
        config.stopped_at = datetime.now()  # type: ignore[assignment]
        db.commit()
        logger.info(f"[管理员] 跟单配置 {config_id} 已停止（软删除），交易和仓位记录已保留")
        return {"success": True, "message": "配置已删除（交易记录已保留）"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"删除失败: {str(e)}")


@router.get("/{config_id}", response_model=CopyConfigResponse)
async def get_copy_config(
    config_id: int, current_user: HLUser = Depends(get_current_hl_user), db: Session = Depends(get_db)
):
    try:
        config = (
            db.query(HLCopyConfig)
            .options(joinedload(HLCopyConfig.wallet))
            .filter(HLCopyConfig.id == config_id, HLCopyConfig.user_id == current_user.id)
            .first()
        )

        if not config:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="配置不存在")

        wallet = config.wallet
        if not wallet or not hasattr(wallet, "address") or wallet.address is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="配置关联的钱包不存在")

        # 提取值以避免类型检查问题
        config_id_val: int = config.id  # type: ignore[assignment]
        config_status: str = str(config.status.value)  # type: ignore[assignment]
        config_name: Optional[str] = str(config.name) if config.name else None  # type: ignore[assignment]
        max_pos: Optional[float] = float(config.max_position_size) if config.max_position_size else None  # type: ignore[assignment]
        min_pos: Optional[float] = float(config.min_position_size) if config.min_position_size else None  # type: ignore[assignment]
        stop_loss: Optional[float] = float(config.stop_loss_percent) if config.stop_loss_percent else None  # type: ignore[assignment]
        take_profit: Optional[float] = float(config.take_profit_percent) if config.take_profit_percent else None  # type: ignore[assignment]
        max_lev: Optional[float] = float(config.max_leverage) if config.max_leverage is not None else None  # type: ignore[assignment]
        allowed: List[str] = list(config.allowed_symbols) if config.allowed_symbols else []  # type: ignore[assignment]
        blocked: List[str] = list(config.blocked_symbols) if config.blocked_symbols else []  # type: ignore[assignment]
        source: str = str(config.source_platform) if config.source_platform else "hyperliquid"  # type: ignore[assignment]
        config_execution_mode: str = (
            str(config.execution_mode) if getattr(config, "execution_mode", None) else CopyExecutionMode.BINANCE.value
        )
        symbol: str = ""  # type: ignore[assignment]
        total_copied: int = int(config.total_copied_trades) if config.total_copied_trades is not None else 0  # type: ignore[assignment]
        successful: int = int(config.successful_trades) if config.successful_trades is not None else 0  # type: ignore[assignment]
        failed: int = int(config.failed_trades) if config.failed_trades is not None else 0  # type: ignore[assignment]
        total_pnl_val: float = float(config.total_pnl) if config.total_pnl is not None else 0.0  # type: ignore[assignment]
        created_at_val = config.created_at
        started_at_val = config.started_at
        stopped_at_val = config.stopped_at
        started_at_str: Optional[str] = started_at_val.isoformat() if started_at_val else None  # type: ignore[assignment]
        stopped_at_str: Optional[str] = stopped_at_val.isoformat() if stopped_at_val else None  # type: ignore[assignment]

        return CopyConfigResponse(
            id=config_id_val,
            wallet_address=wallet.address,
            name=config_name,
            status=config_status,
            copy_ratio=config.copy_ratio,  # type: ignore[assignment]
            max_position_size=max_pos,
            min_position_size=min_pos,
            stop_loss_percent=stop_loss,
            take_profit_percent=take_profit,
            copy_long=config.copy_long if config.copy_long is not None else True,  # type: ignore[assignment]
            copy_short=config.copy_short if config.copy_short is not None else True,  # type: ignore[assignment]
            max_leverage=max_lev if max_lev is not None else 1.0,
            allowed_symbols=allowed,
            blocked_symbols=blocked,
            source_platform=source,
            execution_mode=config_execution_mode,
            total_copied_trades=total_copied,
            successful_trades=successful,
            failed_trades=failed,
            total_pnl=total_pnl_val,
            created_at=created_at_val.isoformat(),
            started_at=started_at_str,
            stopped_at=stopped_at_str,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"获取跟单配置失败: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"获取失败: {str(e)}")


@router.put("/{config_id}")
async def update_copy_config(
    config_id: int,
    request: UpdateCopyConfigRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    db: Session = Depends(get_db),
):
    try:
        config = (
            db.query(HLCopyConfig).filter(HLCopyConfig.id == config_id, HLCopyConfig.user_id == current_user.id).first()
        )

        if not config:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="配置不存在")

        if request.copy_ratio is not None:
            setattr(config, "copy_ratio", request.copy_ratio)
        if request.max_position_size is not None:
            setattr(config, "max_position_size", request.max_position_size)
        if request.min_position_size is not None:
            setattr(config, "min_position_size", request.min_position_size)
        if request.stop_loss_percent is not None:
            setattr(config, "stop_loss_percent", request.stop_loss_percent)
        if request.take_profit_percent is not None:
            setattr(config, "take_profit_percent", request.take_profit_percent)
        if request.copy_long is not None:
            setattr(config, "copy_long", request.copy_long)
        if request.copy_short is not None:
            setattr(config, "copy_short", request.copy_short)
        if request.max_leverage is not None:
            setattr(config, "max_leverage", request.max_leverage)
        if request.allowed_symbols is not None:
            setattr(config, "allowed_symbols", request.allowed_symbols)
        if request.blocked_symbols is not None:
            setattr(config, "blocked_symbols", request.blocked_symbols)

        db.commit()

        # 更新内存中的配置缓存
        if config.status == CopyStatus.ACTIVE.value:
            master = get_follow_master()
            await master.update_config(config.id)

        return {"success": True, "message": "配置更新成功"}

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"更新跟单配置失败: {e}")
        db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"更新失败: {str(e)}")


@router.post("/{config_id}/start")
async def start_copy(
    config_id: int, current_user: HLUser = Depends(get_current_hl_user), db: Session = Depends(get_db)
):
    try:
        if not current_user.is_demo:  # type: ignore[assignment]
            if not current_user.has_binance_config:  # type: ignore[assignment]
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="请先配置币安 API Key 和 Secret（POST /api/v1/hyperliquid/auth/binance-config）",
                )
        else:
            logger.info(f"[DEMO] 用户 {current_user.username} 启动跟单（模拟模式）")

        config = (
            db.query(HLCopyConfig).filter(HLCopyConfig.id == config_id, HLCopyConfig.user_id == current_user.id).first()
        )

        if not config:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="跟单配置不存在")

        master = get_follow_master()
        await master.add_config(config.id)  # type: ignore[assignment]

        # 首次开启跟单时记录初始权益
        from app.models.risk_config import AccountRiskConfig

        risk_config = db.query(AccountRiskConfig).filter(AccountRiskConfig.user_id == current_user.id).first()

        current_balance = current_user.binance_balance or 0

        if not risk_config:
            # 创建新的风控配置
            risk_config = AccountRiskConfig(user_id=current_user.id, initial_balance=current_balance)
            db.add(risk_config)
        elif not risk_config.initial_balance or risk_config.initial_balance <= 0:
            # 如果没有初始权益，记录当前余额
            risk_config.initial_balance = current_balance

        if risk_config:
            db.commit()

        # 通知 follower KOL 配置变更
        kol_id = config.kol_id or config.wallet_id
        platform = config.source_platform or "hyperliquid"
        notify_kol_change(kol_id, platform, action="start")

        return {"success": True, "message": "跟单已启动"}

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"启动跟单失败: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"启动失败: {str(e)}")


@router.post("/{config_id}/stop")
async def stop_copy(config_id: int, current_user: HLUser = Depends(get_current_hl_user), db: Session = Depends(get_db)):
    try:
        config = (
            db.query(HLCopyConfig).filter(HLCopyConfig.id == config_id, HLCopyConfig.user_id == current_user.id).first()
        )

        if not config:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="配置不存在")

        master = get_follow_master()
        await master.stop_config(config.id)  # type: ignore[assignment]

        # 通知 follower KOL 配置变更
        kol_id = config.kol_id or config.wallet_id
        platform = config.source_platform or "hyperliquid"
        notify_kol_change(kol_id, platform, action="stop")

        return {"success": True, "message": "跟单已停止"}

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"停止跟单失败: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"停止失败: {str(e)}")


@router.post("/{config_id}/pause")
async def pause_copy(
    config_id: int, current_user: HLUser = Depends(get_current_hl_user), db: Session = Depends(get_db)
):
    try:
        config = (
            db.query(HLCopyConfig).filter(HLCopyConfig.id == config_id, HLCopyConfig.user_id == current_user.id).first()
        )

        if not config:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="配置不存在")
        master = get_follow_master()
        await master.pause_config(config.id)  # type: ignore[assignment]

        return {"success": True, "message": "跟单已暂停"}

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"暂停跟单失败: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"暂停失败: {str(e)}")


@router.get("/{config_id}/status")
async def get_copy_config_status(
    config_id: int, current_user: HLUser = Depends(get_current_hl_user), db: Session = Depends(get_db)
):
    try:
        config = (
            db.query(HLCopyConfig).filter(HLCopyConfig.id == config_id, HLCopyConfig.user_id == current_user.id).first()
        )

        if not config:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="配置不存在")

        master = get_follow_master()
        health = master.health_check()
        config_status_val: str = str(config.status.value)  # type: ignore[union-attr]
        status_info = {
            "config_id": config_id,
            "config_status": config_status_val,
            "system_healthy": health["healthy"],
            "websocket_connected": health["websocket_connected"],
        }

        return {"success": True, "data": status_info}

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"获取跟单状态失败: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"获取失败: {str(e)}")


@router.delete("/{config_id}")
async def delete_copy_config(
    config_id: int, current_user: HLUser = Depends(get_current_hl_user), db: Session = Depends(get_db)
):
    try:
        config = (
            db.query(HLCopyConfig).filter(HLCopyConfig.id == config_id, HLCopyConfig.user_id == current_user.id).first()
        )

        if not config:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="配置不存在")

        config_status_val = str(config.status.value)  # type: ignore[union-attr]
        if config_status_val == CopyStatus.ACTIVE.value:
            master = get_follow_master()
            await master.stop_config(config.id)  # type: ignore[assignment]
        else:
            setattr(config, "status", CopyStatus.STOPPED)
            setattr(config, "stopped_at", datetime.now())
            db.commit()

        logger.info(f"跟单配置 {config_id} 已停止")

        # 通知 follower KOL 配置变更
        kol_id = config.kol_id or config.wallet_id
        platform = config.source_platform or "hyperliquid"
        notify_kol_change(kol_id, platform, action="delete")

        return {"success": True, "message": "配置已删除"}

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"删除跟单配置失败: {e}")
        db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"删除失败: {str(e)}")


class CopyTradeResponse(BaseModel):
    id: int
    config_id: int
    source_wallet: str
    symbol: str
    side: str
    size: float
    price: float
    leverage: float
    status: str
    entry_price: Optional[float]
    exit_price: Optional[float]
    pnl: float
    error_message: Optional[str]
    created_at: str
    executed_at: Optional[str]


class PositionListResponse(BaseModel):
    id: int
    symbol: str
    side: str
    status: str
    total_size: float
    avg_entry_price: float
    avg_exit_price: Optional[float]
    realized_pnl: float
    unrealized_pnl: float
    opened_at: Optional[str]
    closed_at: Optional[str]
    holding_time: Optional[str]


class TradeListResponse(BaseModel):
    id: int
    position_id: Optional[int]
    symbol: str
    side: str
    size: float
    price: Optional[float]
    fee: float
    trade_type: Optional[str]
    status: str
    executed_at: Optional[str]


class StatsDetailResponse(BaseModel):
    total_pnl: float
    win_rate: float
    total_trades: int
    winning_trades: int
    losing_trades: int
    avg_pnl: float
    max_profit: float
    max_loss: float
    total_volume: float
    period: str


class PaginatedPositionResponse(BaseModel):
    success: bool
    data: List[PositionListResponse]
    total: int
    page: int
    limit: int


class PaginatedTradeResponse(BaseModel):
    success: bool
    data: List[TradeListResponse]
    total: int
    page: int
    limit: int


@router.get("/{config_id}/trades", response_model=List[CopyTradeResponse])
async def get_copy_trades(
    config_id: int,
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=100),
    status_filter: Optional[str] = Query(None),
    current_user: HLUser = Depends(get_current_hl_user),
    db: Session = Depends(get_db),
):
    try:
        config = (
            db.query(HLCopyConfig).filter(HLCopyConfig.id == config_id, HLCopyConfig.user_id == current_user.id).first()
        )

        if not config:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="配置不存在")

        query = db.query(HLCopyTrade).filter(HLCopyTrade.config_id == config_id)

        if status_filter:
            query = query.filter(HLCopyTrade.status == status_filter)

        trades = query.order_by(HLCopyTrade.created_at.desc()).offset((page - 1) * limit).limit(limit).all()

        result = []
        for trade in trades:
            # 提取值以避免类型检查问题
            trade_id: int = trade.id  # type: ignore[assignment]
            trade_config_id: int = trade.config_id  # type: ignore[assignment]
            trade_size: float = float(trade.size) if trade.size else 0.0  # type: ignore[assignment]
            trade_price: float = float(trade.price) if trade.price else 0.0  # type: ignore[assignment]
            trade_leverage: float = float(trade.leverage) if trade.leverage else 0.0  # type: ignore[assignment]
            trade_entry_price: Optional[float] = float(trade.entry_price) if trade.entry_price else None  # type: ignore[assignment]
            trade_exit_price: Optional[float] = float(trade.exit_price) if trade.exit_price else None  # type: ignore[assignment]
            trade_pnl: float = float(trade.pnl) if trade.pnl else 0.0  # type: ignore[assignment]
            created_at_val = trade.created_at
            created_at_str: str = created_at_val.isoformat() if created_at_val else ""  # type: ignore[assignment]
            executed_at_val = trade.executed_at
            executed_at_str: Optional[str] = executed_at_val.isoformat() if executed_at_val else None  # type: ignore[assignment]

            result.append(
                CopyTradeResponse(
                    id=trade_id,
                    config_id=trade_config_id,
                    source_wallet=trade.source_wallet,  # type: ignore[assignment]
                    symbol=trade.symbol,  # type: ignore[assignment]
                    side=trade.side,  # type: ignore[assignment]
                    size=trade_size,
                    price=trade_price,
                    leverage=trade_leverage,
                    status=trade.status,  # type: ignore[assignment]
                    entry_price=trade_entry_price,
                    exit_price=trade_exit_price,
                    pnl=trade_pnl,
                    error_message=trade.error_message,  # type: ignore[assignment]
                    created_at=created_at_str,
                    executed_at=executed_at_str,
                )
            )
        return result

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"获取跟单记录失败: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"获取失败: {str(e)}")


class CopyStatsResponse(BaseModel):
    total_configs: int
    active_configs: int
    paused_configs: int
    total_trades: int
    successful_trades: int
    failed_trades: int
    total_pnl: float
    today_trades: int
    today_pnl: float


@router.get("/stats/summary")
async def get_copy_stats(current_user: HLUser = Depends(get_current_hl_user), db: Session = Depends(get_db)):
    try:
        configs = db.query(HLCopyConfig).filter(HLCopyConfig.user_id == current_user.id).all()

        total_configs = len(configs)
        active_configs = sum(1 for c in configs if str(c.status.value) == CopyStatus.ACTIVE.value)  # type: ignore[union-attr]
        paused_configs = sum(1 for c in configs if str(c.status.value) == CopyStatus.PAUSED.value)  # type: ignore[union-attr]

        total_trades = sum(int(c.total_copied_trades) if c.total_copied_trades else 0 for c in configs)  # type: ignore[arg-type]
        successful_trades = sum(int(c.successful_trades) if c.successful_trades else 0 for c in configs)  # type: ignore[arg-type]
        failed_trades = sum(int(c.failed_trades) if c.failed_trades else 0 for c in configs)  # type: ignore[arg-type]
        total_pnl = sum(float(c.total_pnl) if c.total_pnl else 0.0 for c in configs)  # type: ignore[arg-type]

        today = date.today()
        today_trades_query = (
            db.query(HLCopyTrade)
            .filter(HLCopyTrade.config_id.in_([c.id for c in configs]), func.date(HLCopyTrade.created_at) == today)
            .all()
        )

        today_trades = len(today_trades_query)
        today_pnl = sum(t.pnl or 0 for t in today_trades_query)

        return {
            "success": True,
            "data": CopyStatsResponse(
                total_configs=total_configs,
                active_configs=active_configs,
                paused_configs=paused_configs,
                total_trades=total_trades,
                successful_trades=successful_trades,
                failed_trades=failed_trades,
                total_pnl=total_pnl,
                today_trades=today_trades,
                today_pnl=today_pnl,  # type: ignore[assignment]
            ),
        }

    except Exception as e:
        logger.exception(f"获取跟单统计失败: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"获取失败: {str(e)}")


@router.get("/{config_id}/positions", response_model=PaginatedPositionResponse)
async def get_positions_list(
    config_id: int,
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    status_filter: Optional[str] = Query(None),
    start_time: Optional[str] = Query(None),
    end_time: Optional[str] = Query(None),
    current_user: HLUser = Depends(get_current_hl_user),
    db: Session = Depends(get_db),
):
    try:
        # 验证配置归属
        config = (
            db.query(HLCopyConfig).filter(HLCopyConfig.id == config_id, HLCopyConfig.user_id == current_user.id).first()
        )

        if not config:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="配置不存在")

        # 构建查询
        query = db.query(HLCopyPosition).filter(HLCopyPosition.config_id == config_id)

        # 状态过滤
        if status_filter:
            query = query.filter(HLCopyPosition.status == status_filter)

        # 时间范围过滤
        if start_time:
            try:
                start_dt = datetime.fromisoformat(start_time.replace("Z", "+00:00"))
                query = query.filter(HLCopyPosition.opened_at >= start_dt)
            except ValueError:
                pass

        if end_time:
            try:
                end_dt = datetime.fromisoformat(end_time.replace("Z", "+00:00"))
                query = query.filter(HLCopyPosition.opened_at <= end_dt)
            except ValueError:
                pass

        # 获取总数
        total = query.count()

        # 分页查询
        positions = query.order_by(HLCopyPosition.opened_at.desc()).offset((page - 1) * limit).limit(limit).all()

        # 构建响应
        data = []
        for pos in positions:
            # 提取值以避免类型检查问题
            pos_id: int = pos.id  # type: ignore[assignment]
            pos_total_size: float = float(pos.total_size) if pos.total_size else 0.0  # type: ignore[assignment]
            pos_avg_entry: float = float(pos.avg_entry_price) if pos.avg_entry_price else 0.0  # type: ignore[assignment]
            pos_avg_exit: Optional[float] = (
                float(pos.avg_exit_price) if pos.avg_exit_price and pos.status == "closed" else None
            )  # type: ignore[assignment]
            pos_realized_pnl: float = float(pos.realized_pnl) if pos.realized_pnl else 0.0  # type: ignore[assignment]
            pos_status: str = pos.status  # type: ignore[assignment]
            pos_unrealized_pnl: float = (
                float(pos.trades[0].unrealized_pnl) if pos.trades and pos.status == "open" else 0.0
            )  # type: ignore[union-attr]
            opened_at_val = pos.opened_at
            opened_at_str: Optional[str] = opened_at_val.isoformat() if opened_at_val else None  # type: ignore[assignment]
            closed_at_val = pos.closed_at
            closed_at_str: Optional[str] = closed_at_val.isoformat() if closed_at_val else None  # type: ignore[assignment]

            data.append(
                PositionListResponse(
                    id=pos_id,
                    symbol=pos.symbol,  # type: ignore[assignment]
                    side=pos.side,  # type: ignore[assignment]
                    status=pos_status,
                    total_size=pos_total_size,
                    avg_entry_price=pos_avg_entry,
                    avg_exit_price=pos_avg_exit,
                    realized_pnl=pos_realized_pnl,
                    unrealized_pnl=pos_unrealized_pnl,
                    opened_at=opened_at_str,
                    closed_at=closed_at_str,
                    holding_time=pos.holding_time,  # type: ignore[assignment]
                )
            )

        return PaginatedPositionResponse(success=True, data=data, total=total, page=page, limit=limit)

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"获取仓位列表失败: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"获取失败: {str(e)}")


@router.get("/{config_id}/trades/list", response_model=PaginatedTradeResponse)
async def get_trades_list(
    config_id: int,
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    position_id: Optional[int] = Query(None),
    current_user: HLUser = Depends(get_current_hl_user),
    db: Session = Depends(get_db),
):
    try:
        # 验证配置归属
        config = (
            db.query(HLCopyConfig).filter(HLCopyConfig.id == config_id, HLCopyConfig.user_id == current_user.id).first()
        )

        if not config:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="配置不存在")

        # 构建查询
        query = db.query(HLCopyTrade).filter(HLCopyTrade.config_id == config_id)

        # 仓位ID过滤
        if position_id:
            query = query.filter(HLCopyTrade.position_id == position_id)

        # 获取总数
        total = query.count()

        # 分页查询
        trades = query.order_by(HLCopyTrade.created_at.desc()).offset((page - 1) * limit).limit(limit).all()

        # 构建响应
        data = []
        for trade in trades:
            # 提取值以避免类型检查问题
            trade_id: int = trade.id  # type: ignore[assignment]
            trade_size: float = float(trade.size) if trade.size else 0.0  # type: ignore[assignment]
            trade_price: float = float(trade.price) if trade.price else 0.0  # type: ignore[assignment]
            trade_fee: float = float(trade.fee) if trade.fee else 0.0  # type: ignore[assignment]
            executed_at_val = trade.executed_at
            executed_at_str: Optional[str] = executed_at_val.isoformat() if executed_at_val else None  # type: ignore[assignment]

            data.append(
                TradeListResponse(
                    id=trade_id,
                    position_id=trade.position_id,  # type: ignore[assignment]
                    symbol=trade.symbol,  # type: ignore[assignment]
                    side=trade.side,  # type: ignore[assignment]
                    size=trade_size,
                    price=trade_price,
                    fee=trade_fee,
                    trade_type=trade.trade_type,  # type: ignore[assignment]
                    status=trade.status,  # type: ignore[assignment]
                    executed_at=executed_at_str,
                )
            )

        return PaginatedTradeResponse(success=True, data=data, total=total, page=page, limit=limit)

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"获取交易列表失败: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"获取失败: {str(e)}")


@router.get("/{config_id}/stats/detail")
async def get_stats_detail(
    config_id: int,
    period: str = Query("all"),
    current_user: HLUser = Depends(get_current_hl_user),
    db: Session = Depends(get_db),
):
    try:
        # 验证配置归属
        config = (
            db.query(HLCopyConfig).filter(HLCopyConfig.id == config_id, HLCopyConfig.user_id == current_user.id).first()
        )

        if not config:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="配置不存在")

        valid_periods = ["24h", "7d", "30d", "all"]
        if period not in valid_periods:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=f"无效的时间周期，有效值: {', '.join(valid_periods)}"
            )

        stats = StatisticsService.get_stats_by_period(config_id, period, db)

        return {
            "success": True,
            "data": StatsDetailResponse(
                total_pnl=stats["total_pnl"],
                win_rate=stats["win_rate"],
                total_trades=stats["total_trades"],
                winning_trades=stats["winning_trades"],
                losing_trades=stats["losing_trades"],
                avg_pnl=stats["avg_pnl"],
                max_profit=stats["max_profit"],
                max_loss=stats["max_loss"],
                total_volume=stats["total_volume"],
                period=stats["period"],
            ),
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"获取统计数据详情失败: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"获取失败: {str(e)}")


@router.get("/{config_id}/stats/all-periods")
async def get_all_period_stats(
    config_id: int, current_user: HLUser = Depends(get_current_hl_user), db: Session = Depends(get_db)
):
    try:
        # 验证配置归属
        config = (
            db.query(HLCopyConfig).filter(HLCopyConfig.id == config_id, HLCopyConfig.user_id == current_user.id).first()
        )

        if not config:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="配置不存在")

        all_stats = StatisticsService.get_all_period_stats(config_id, db)

        return {"success": True, "data": all_stats}

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"获取所有周期统计数据失败: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"获取失败: {str(e)}")


@router.get("/all/trades")
async def get_all_copy_trades(
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=100),
    status_filter: Optional[str] = Query(None),
    current_user: HLUser = Depends(get_current_hl_user),
    db: Session = Depends(get_db),
):
    """
    获取用户所有跟单记录（跨配置）
    """
    try:
        # 获取用户的所有配置ID
        config_ids = [c.id for c in db.query(HLCopyConfig).filter(HLCopyConfig.user_id == current_user.id).all()]

        if not config_ids:
            return {"success": True, "data": [], "total": 0}

        # 查询所有跟单记录
        query = db.query(HLCopyTrade).filter(HLCopyTrade.config_id.in_(config_ids))

        if status_filter:
            query = query.filter(HLCopyTrade.status == status_filter)

        total = query.count()
        trades = query.order_by(HLCopyTrade.created_at.desc()).offset((page - 1) * limit).limit(limit).all()

        return {
            "success": True,
            "data": [
                {
                    "id": trade.id,
                    "config_id": trade.config_id,
                    "source_wallet": trade.source_wallet,
                    "symbol": trade.symbol,
                    "side": trade.side,
                    "size": trade.size,
                    "price": trade.price or 0,
                    "leverage": trade.leverage,
                    "status": trade.status,
                    "entry_price": trade.entry_price,
                    "exit_price": trade.exit_price,
                    "pnl": trade.pnl or 0,
                    "error_message": trade.error_message,
                    "created_at": trade.created_at.isoformat() if trade.created_at else "",  # type: ignore[assignment]
                    "executed_at": trade.executed_at.isoformat() if trade.executed_at else None,  # type: ignore[assignment]
                }
                for trade in trades
            ],
            "total": total,
            "page": page,
            "limit": limit,
        }

    except Exception as e:
        logger.exception(f"获取所有跟单记录失败: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"获取失败: {str(e)}")


# ==================== 交易页面 API（POST方式，支持分页） ====================


class PageRequest(BaseModel):
    """分页请求"""

    page: int = Field(1, ge=1, description="页码")
    pageSize: int = Field(10, ge=1, le=100, description="每页数量")


def _parse_json(val):
    """解析 JSON 字段"""
    if isinstance(val, dict):
        return val
    if isinstance(val, str):
        import json
        try:
            return json.loads(val)
        except (json.JSONDecodeError, TypeError):
            return {}
    return {}


async def _get_kol_positions_by_coin(db: Session, configs: list) -> tuple:
    """获取所有跟单 KOL 的持仓，按平台区分

    Returns:
        (kol_positions_by_coin, kol_info_dict)
        kol_positions_by_coin: {coin: {kol_id: avatar_url}}
        kol_info_dict: {kol_id: {avatar, name, platform}}
    """
    kol_positions_by_coin = {}  # {coin: {kol_id: avatar_url}}
    kol_info = {}  # {kol_id: {avatar, name, platform}}

    # 按平台分组
    hl_addresses = []
    binance_ids = []
    gate_ids = []

    for config in configs:
        platform = config.source_platform or "hyperliquid"
        if platform == "hyperliquid":
            if config.wallet:
                hl_addresses.append(config.wallet.address)
                kol_info[config.wallet.address] = {
                    'avatar': getattr(config.wallet, 'avatar_url', '') or '',
                    'name': config.wallet.display_address or f"{config.wallet.address[:6]}...{config.wallet.address[-4:]}",
                    'platform': 'hyperliquid'
                }
        elif platform == "binance" and config.kol_id:
            binance_ids.append(str(config.kol_id))  # 转换为字符串
        elif platform == "gate" and config.kol_id:
            gate_ids.append(str(config.kol_id))  # 转换为字符串

    # Hyperliquid: 从 HLWallet.stats_all 获取持仓
    if hl_addresses:
        kol_wallets_data = db.query(HLWallet).filter(HLWallet.address.in_(hl_addresses)).all()
        for wallet in kol_wallets_data:
            stats_all = _parse_json(wallet.stats_all) if wallet.stats_all else {}
            user_state = stats_all.get('hyper_user_state', {})
            asset_positions = user_state.get('asset_positions', []) if isinstance(user_state, dict) else []
            for pos in asset_positions:
                if isinstance(pos, dict):
                    position = pos.get('position', {})
                    if isinstance(position, dict):
                        coin = position.get('coin', '')
                        if coin:
                            if coin not in kol_positions_by_coin:
                                kol_positions_by_coin[coin] = {}
                            kol_positions_by_coin[coin][wallet.address] = kol_info.get(wallet.address, {}).get('avatar', '')

    # Binance: 从 BinanceKolAccount 获取 kol_account_id，再查 BinancePortfolioData 获取头像
    if binance_ids:
        # 先通过 kol_id (BinanceKolAccount.id) 获取 kol_account_id (portfolio_id)
        binance_accounts = db.query(BinanceKolAccount).filter(
            BinanceKolAccount.id.in_(binance_ids)
        ).all()
        portfolio_ids = [acc.kol_account_id for acc in binance_accounts if acc.kol_account_id]

        if portfolio_ids:
            binance_data = db.query(BinancePortfolioData).filter(
                BinancePortfolioData.portfolio_id.in_(portfolio_ids)
            ).all()
            # 建立 kol_id -> portfolio_id 的映射
            kol_id_to_portfolio = {str(acc.kol_account_id): acc.id for acc in binance_accounts if acc.kol_account_id}

            for data in binance_data:
                # key 用 portfolio_id
                kol_info[data.portfolio_id] = {
                    'avatar': data.avatar_url or '',
                    'name': data.nickname or data.portfolio_id,
                    'platform': 'binance'
                }
                # 同时用 kol_id (整数) 作为 key 存储，方便后续查找
                for kol_id_int, portfolio_id in kol_id_to_portfolio.items():
                    if str(portfolio_id) == data.portfolio_id:
                        kol_info[f"binance_{kol_id_int}"] = {
                            'avatar': data.avatar_url or '',
                            'name': data.nickname or data.portfolio_id,
                            'platform': 'binance'
                        }
            # Binance 持仓需要 API 查询，暂时无法直接获取

    # Gate: 从 GateKolAccount 获取 kol_account_id，再查 GatePortfolioData 获取头像
    if gate_ids:
        # 先通过 kol_id (GateKolAccount.id) 获取 kol_account_id (leader_id)
        gate_accounts = db.query(GateKolAccount).filter(
            GateKolAccount.id.in_(gate_ids)
        ).all()
        leader_ids = [acc.kol_account_id for acc in gate_accounts if acc.kol_account_id]

        if leader_ids:
            gate_data = db.query(GatePortfolioData).filter(
                GatePortfolioData.portfolio_id.in_(leader_ids)
            ).all()
            for data in gate_data:
                kol_info[data.portfolio_id] = {
                    'avatar': data.avatar_url or '',
                    'name': data.nickname or data.portfolio_id,
                    'platform': 'gate'
                }
                # Gate 持仓需要 API 查询，暂时无法直接获取

    return kol_positions_by_coin, kol_info


@router.post("/trading/my-follows")
async def get_my_follows(
    request: PageRequest, current_user: HLUser = Depends(get_current_hl_user), db: Session = Depends(get_db)
):
    """
    获取我的跟单（当前持仓）
    """
    try:
        # 获取用户的所有配置ID
        config_ids = [c.id for c in db.query(HLCopyConfig).filter(HLCopyConfig.user_id == current_user.id).all()]

        if not config_ids:
            return {"success": True, "data": [], "total": 0, "page": request.page, "pageSize": request.pageSize}

        # 查询 open 状态的仓位（HLCopyPosition），且 total_size > 0
        query = db.query(HLCopyPosition).filter(
            HLCopyPosition.config_id.in_(config_ids),
            HLCopyPosition.status == "open",
            HLCopyPosition.total_size > 0,  # 只显示有持仓的
        )

        total = query.count()
        positions = (
            query.order_by(HLCopyPosition.opened_at.desc())
            .offset((request.page - 1) * request.pageSize)
            .limit(request.pageSize)
            .all()
        )

        # ========== 预加载 KOL 持仓数据用于 kolAvatars ==========
        configs = (
            db.query(HLCopyConfig)
            .options(joinedload(HLCopyConfig.wallet))
            .filter(HLCopyConfig.id.in_(config_ids))
            .all()
        )

        # 获取 KOL 持仓和头像信息
        kol_positions_by_coin, kol_info = await _get_kol_positions_by_coin(db, configs)

        result = []
        for pos in positions:
            # 获取关联的配置信息
            config = next((c for c in configs if c.id == pos.config_id), None)
            if not config:
                config = db.query(HLCopyConfig).filter(HLCopyConfig.id == pos.config_id).first()

            kol_name = "--"
            if config:
                platform = config.source_platform or "hyperliquid"
                if platform == "hyperliquid" and config.wallet:
                    kol_name = config.wallet.address[:8] + "..."
                elif platform == "binance" and config.kol_id:
                    kol_name = config.kol_id
                elif platform == "gate" and config.kol_id:
                    kol_name = config.kol_id

            symbol = pos.symbol or ""
            coin = get_hyperliquid_coin_name(symbol)  # type: ignore[assignment]

            # 只返回数据库中的基础数据，实时数据由前端通过 Hyperliquid WebSocket 计算
            leverage = pos.max_leverage or 1
            if leverage < 1:  # type: ignore[assignment]
                leverage = 1  # 杠杆最小为 1
            entry_price = pos.avg_entry_price or 0
            size = pos.total_size or 0

            # 计算保证金（基于入场价格）
            entry_value = size * entry_price
            margin_used = entry_value / leverage if leverage > 0 else entry_value  # type: ignore[assignment]

            # 计算强平价格
            # 公式：
            # 多头: liqPrice = entryPrice - (availableBalance + positionMargin - maintenanceMargin) / positionSize
            # 空头: liqPrice = entryPrice + (availableBalance + positionMargin - maintenanceMargin) / positionSize
            # 其中：maintenanceMargin = positionValue × maintenanceMarginRate
            liq_price = 0
            if entry_price > 0 and size > 0:  # type: ignore[assignment]
                maint_margin_rate = 0.004  # 0.4% 维持保证金率
                maint_margin = entry_value * maint_margin_rate  # 维持保证金

                # 获取用户可用余额（Demo 用户用 demo_balance，真实用户用 binance_balance）
                if current_user.is_demo:  # type: ignore[assignment]
                    available_balance = float(current_user.demo_balance or 10000.0)  # type: ignore[assignment]
                else:
                    available_balance = float(current_user.binance_balance or 0)  # type: ignore[assignment]

                # 可亏损金额 = 可用余额 + 仓位保证金 - 维持保证金
                max_loss = available_balance + margin_used - maint_margin

                if max_loss > 0:  # type: ignore[assignment]
                    # 每单位价格变动的盈亏 = size
                    price_move = max_loss / size

                    if pos.side and pos.side.upper() == "LONG":  # type: ignore[assignment]
                        # 多头强平价格（价格下跌触发）
                        liq_price = entry_price - price_move
                    else:
                        # 空头强平价格（价格上涨触发）
                        liq_price = entry_price + price_move

                    # 确保强平价格为正数
                    liq_price = max(0, liq_price)
                else:
                    # 可亏损金额 <= 0，说明已经接近强平
                    liq_price = entry_price  # 当前价格就是强平价格

            # 计算该仓位所有交易的手续费之和
            total_fee = db.query(func.sum(HLCopyTrade.fee)).filter(HLCopyTrade.position_id == pos.id).scalar() or 0

            # 格式化数量显示（动态精度）
            if size >= 1:  # type: ignore[assignment]
                quantity_display = round(size, 4)  # type: ignore[assignment]
            elif size >= 0.01:  # type: ignore[assignment]
                quantity_display = round(size, 6)  # type: ignore[assignment]
            else:
                quantity_display = round(size, 8)  # type: ignore[assignment]

            # 获取持有相同币种的其他 KOL 头像（排除当前 KOL）
            kol_avatars = []
            current_platform = config.source_platform if config else 'hyperliquid'
            current_kol_id = None

            # 获取当前 KOL 的 ID
            if current_platform == 'hyperliquid' and config and config.wallet:
                current_kol_id = config.wallet.address
            elif current_platform == 'binance' and config:
                current_kol_id = str(config.kol_id) if config.kol_id else None
            elif current_platform == 'gate' and config:
                current_kol_id = str(config.kol_id) if config.kol_id else None

            # 从 kol_positions_by_coin 获取持有该币种的所有 KOL 头像
            if coin in kol_positions_by_coin:
                for kol_id, avatar in kol_positions_by_coin[coin].items():
                    # 排除当前 KOL
                    if kol_id != current_kol_id and avatar:
                        kol_avatars.append(avatar)

            result.append(
                {
                    "id": pos.id,
                    "kol": kol_name,
                    "coin": coin,
                    "coinIcon": get_coin_icon_url(coin),
                    "leverage": leverage,
                    "direction": pos.side.lower() if pos.side else "long",  # type: ignore[assignment]
                    "pnl": None,  # 前端通过 WebSocket 实时计算
                    "roe": None,  # 前端通过 WebSocket 实时计算
                    "quantity": quantity_display,
                    "positionValue": None,  # 前端通过 WebSocket 实时计算: size × markPrice
                    "entryPrice": entry_price,
                    "markPrice": None,  # 前端通过 Hyperliquid WebSocket 获取
                    "liqPrice": round(liq_price, 4),  # 估算强平价格    # type: ignore[assignment]
                    "margin": round(margin_used, 2),  # type: ignore[assignment]
                    "fundingFee": round(total_fee, 4),  # 该仓位所有交易的手续费之和
                    "kolAvatars": kol_avatars,  # 其他持有该币种的 KOL 头像列表
                }
            )

        return {"success": True, "data": result, "total": total, "page": request.page, "pageSize": request.pageSize}

    except Exception as e:
        logger.exception(f"获取我的跟单失败: {e}")
        return {"success": False, "data": [], "error": str(e)}


@router.get("/trading/following-list")
async def get_following_list(
    current_user: HLUser = Depends(get_current_hl_user), db: Session = Depends(get_db)
):
    """
    获取正在跟单列表（当前用户跟单的KOL列表，支持多平台）
    返回每个KOL的投资额、占比、盈亏等信息
    """
    try:
        # 导入需要的模型
        from app.models.hyperliquid_models import BinancePortfolioData, GatePortfolioData

        # 获取用户所有 active/paused 状态的跟单配置
        configs = (
            db.query(HLCopyConfig)
            .options(joinedload(HLCopyConfig.wallet))
            .filter(
                HLCopyConfig.user_id == current_user.id,
                HLCopyConfig.status.in_([CopyStatus.ACTIVE, CopyStatus.PAUSED])
            )
            .all()
        )

        if not configs:
            return {"success": True, "data": [], "total": 0}

        result = []
        total_investment = 0.0

        for config in configs:
            platform = config.source_platform or "hyperliquid"
            investment = 0.0
            pnl = 0.0
            roi = 0.0
            kol_name = ""
            kol_address = ""
            kol_avatar = ""
            category = "Hyperliquid"

            if platform == "hyperliquid":
                # Hyperliquid 平台
                wallet = config.wallet
                if not wallet:
                    continue
                kol_address = wallet.address
                kol_name = wallet.display_address or f"{wallet.address[:6]}...{wallet.address[-4:]}"
                if wallet.nickname:
                    kol_name = wallet.nickname
                # 头像
                kol_avatar = getattr(wallet, 'avatar_url', '') or ''
                category = "Hyperliquid"

                # 获取持仓计算投资额
                positions = (
                    db.query(HLCopyPosition)
                    .filter(
                        HLCopyPosition.config_id == config.id,
                        HLCopyPosition.status == "open",
                        HLCopyPosition.total_size > 0
                    )
                    .all()
                )
                for pos in positions:
                    entry_price = pos.avg_entry_price or 0
                    size = pos.total_size or 0
                    leverage = pos.max_leverage or 1
                    if leverage < 1:
                        leverage = 1
                    position_value = size * entry_price
                    margin = position_value / leverage if leverage > 0 else position_value
                    investment += margin

                # 获取KOL的盈亏数据
                stats_all = wallet.stats_all
                if stats_all:
                    import json
                    if isinstance(stats_all, str):
                        stats_all = json.loads(stats_all)
                    if stats_all:
                        pnl = float(stats_all.get('pnl', 0) or 0)

            elif platform == "binance":
                # Binance 平台
                kol_id = config.kol_id
                if not kol_id:
                    continue
                kol_address = kol_id
                category = "Binance KOL"

                # 从 BinancePortfolioData 获取KOL信息
                kol_data = (
                    db.query(BinancePortfolioData)
                    .filter(BinancePortfolioData.portfolio_id == kol_id)
                    .first()
                )
                if kol_data:
                    kol_name = kol_data.nickname or kol_id
                    kol_avatar = kol_data.avatar_url or ''

                # 获取该配置的投资额（需要查询用户的币安跟单持仓）
                # TODO: 需要根据实际业务逻辑获取
                # 暂时用 fixed_amount 或 copy_ratio * 用户余额估算
                if config.fixed_amount:
                    investment = config.fixed_amount
                elif config.copy_ratio and current_user.binance_balance:
                    investment = config.copy_ratio * float(current_user.binance_balance)

                # 获取盈亏数据
                if kol_data and kol_data.pnl_data:
                    pnl_data = kol_data.pnl_data
                    if isinstance(pnl_data, str):
                        import json
                        pnl_data = json.loads(pnl_data)
                    pnl = float(pnl_data.get('30d', 0) or 0)

            elif platform == "gate":
                # Gate 平台
                kol_id = config.kol_id
                if not kol_id:
                    continue
                kol_address = kol_id
                category = "Gate AI"

                # 从 GatePortfolioData 获取KOL信息
                kol_data = (
                    db.query(GatePortfolioData)
                    .filter(GatePortfolioData.leader_id == kol_id)
                    .first()
                )
                if kol_data:
                    kol_name = kol_data.nickname or kol_id
                    kol_avatar = kol_data.avatar_url or ''

                # 获取投资额
                if config.fixed_amount:
                    investment = config.fixed_amount
                elif config.copy_ratio and current_user.binance_balance:
                    investment = config.copy_ratio * float(current_user.binance_balance)

                # 获取盈亏数据
                if kol_data and kol_data.pnl_data:
                    pnl_data = kol_data.pnl_data
                    if isinstance(pnl_data, str):
                        import json
                        pnl_data = json.loads(pnl_data)
                    pnl = float(pnl_data.get('30d', 0) or 0)

            # 计算ROI
            if investment > 0:
                roi = (pnl / investment) * 100

            total_investment += investment

            result.append({
                "configId": config.id,
                "kolAddress": kol_address,
                "kolName": kol_name,
                "kolAvatar": kol_avatar,
                "category": category,
                "investment": round(investment, 2),
                "proportion": 0,  # 稍后计算
                "pnl": round(pnl, 2),
                "roi": round(roi, 2),
                "status": config.status.value,
            })

        # 计算占比
        for item in result:
            if total_investment > 0:
                item["proportion"] = round(item["investment"] / total_investment * 100, 0)

        # 按投资额降序排序
        result.sort(key=lambda x: x["investment"], reverse=True)

        return {"success": True, "data": result, "total": len(result)}

    except Exception as e:
        logger.exception(f"获取正在跟单列表失败: {e}")
        return {"success": False, "data": [], "error": str(e)}


@router.post("/trading/history-performance")
async def get_history_performance(
    request: PageRequest, current_user: HLUser = Depends(get_current_hl_user), db: Session = Depends(get_db)
):
    """
    获取历史战绩
    """
    try:
        config_ids = [c.id for c in db.query(HLCopyConfig).filter(HLCopyConfig.user_id == current_user.id).all()]

        if not config_ids:
            return {"success": True, "data": [], "total": 0, "page": request.page, "pageSize": request.pageSize}

        # 查询已平仓的 Position
        query = db.query(HLCopyPosition).filter(
            HLCopyPosition.config_id.in_(config_ids), HLCopyPosition.status == "closed"
        )

        total = query.count()
        positions = (
            query.order_by(HLCopyPosition.closed_at.desc())
            .offset((request.page - 1) * request.pageSize)
            .limit(request.pageSize)
            .all()
        )

        result_data = []
        for pos in positions:
            coin = get_hyperliquid_coin_name(pos.symbol or "")  # type: ignore[assignment]
            # 净盈亏 = 已实现盈亏 - 手续费
            realized_pnl = pos.realized_pnl or 0
            total_fee = pos.total_fee or 0
            net_pnl = realized_pnl - total_fee

            result_data.append(
                {
                    "id": pos.id,
                    "openTime": format_utc_time(pos.opened_at),  # type: ignore[assignment]
                    "closeTime": format_utc_time(pos.closed_at),  # type: ignore[assignment]
                    "coin": coin,
                    "coinIcon": get_coin_icon_url(coin),
                    "direction": pos.side.lower() if pos.side else "long",  # type: ignore[assignment]
                    "totalVolume": pos.total_volume or 0,
                    "maxPosition": pos.max_size or 0,
                    "maxLeverage": pos.max_leverage or 1,
                    "pnl": net_pnl,  # 净盈亏（已扣除手续费）
                    "holdingTime": pos.holding_time or "--",
                    "fee": total_fee,
                    "tradeCount": pos.trade_count or 1,
                    "avgEntryPrice": pos.avg_entry_price or 0,
                    "avgExitPrice": pos.avg_exit_price or 0,
                }
            )

        return {
            "success": True,
            "data": result_data,
            "total": total,
            "page": request.page,
            "pageSize": request.pageSize,
        }

    except Exception as e:
        logger.exception(f"获取历史战绩失败: {e}")
        return {"success": False, "data": [], "error": str(e)}


@router.post("/trading/current-orders")
async def get_current_orders(
    request: PageRequest, current_user: HLUser = Depends(get_current_hl_user), db: Session = Depends(get_db)
):
    """
    获取当前委托（未成交的止盈止损单）
    """
    try:
        config_ids = [c.id for c in db.query(HLCopyConfig).filter(HLCopyConfig.user_id == current_user.id).all()]

        if not config_ids:
            return {"success": True, "data": [], "total": 0, "page": request.page, "pageSize": request.pageSize}

        # 查询 pending 状态的止盈止损单和限价单（排除市价单）
        query = db.query(HLCopyTrade).filter(
            HLCopyTrade.config_id.in_(config_ids),
            HLCopyTrade.status == "pending",
            HLCopyTrade.order_type.in_(["TakeProfit", "StopLoss", "Limit"]),
        )

        total = query.count()
        trades = (
            query.order_by(HLCopyTrade.created_at.desc())
            .offset((request.page - 1) * request.pageSize)
            .limit(request.pageSize)
            .all()
        )

        # 订单类型显示映射
        order_type_map = {
            "TakeProfit": "止盈",
            "StopLoss": "止损",
            "Limit": "限价",
        }

        # 构建返回数据
        data = []
        for trade in trades:
            # 提取币种名称（转换为 Hyperliquid 币名）
            coin = get_hyperliquid_coin_name(trade.symbol or "")  # type: ignore[assignment]

            # 对于 closePosition 模式的止盈止损单，从关联仓位获取数量
            display_size = trade.size or 0
            if display_size == 0 and trade.position_id:  # type: ignore[assignment]
                position = db.query(HLCopyPosition).filter(HLCopyPosition.id == trade.position_id).first()
                if position:
                    display_size = position.total_size or 0

            # 根据数量大小决定小数位数（动态精度）
            if display_size >= 1:  # type: ignore[assignment]
                quantity_display = round(display_size, 4)  # type: ignore[assignment]
            elif display_size >= 0.01:  # type: ignore[assignment]
                quantity_display = round(display_size, 6)  # type: ignore[assignment]
            else:
                quantity_display = round(display_size, 8)  # type: ignore[assignment]

            # 订单价值 = 数量 × 价格（止盈止损单是平仓单，不乘杠杆）
            order_value = display_size * (trade.price or 0)

            # 确定交易方向
            if trade.position_side:  # type: ignore[assignment]
                direction = trade.position_side.lower()
            elif trade.trade_type in ("open", "add"):
                direction = "long" if trade.side == "BUY" else "short"  # type: ignore[assignment]
            else:
                # 平仓/减仓：从持仓记录获取
                if position:
                    direction = position.side.lower()
                else:
                    direction = "short" if trade.side == "BUY" else "long"  # type: ignore[assignment]

            data.append(
                {
                    "id": trade.id,
                    "time": format_utc_time(trade.created_at),  # type: ignore[assignment]
                    "market": coin,
                    "coinIcon": get_coin_icon_url(coin),
                    "direction": direction,
                    "type": order_type_map.get(trade.order_type, trade.order_type or "限价"),  # type: ignore[assignment]
                    "tradeType": trade.trade_type or "close",
                    "quantity": quantity_display,
                    "originalSize": trade.original_size or display_size,
                    "orderValue": order_value,
                    "price": trade.price or 0,
                    "priceDisplay": f"${trade.price:.2f}" if trade.price else "--",  # type: ignore[assignment]
                    "reduceOnly": trade.reduce_only or True,
                    "triggerCondition": trade.trigger_condition or "--",
                    "tpSl": trade.tp_sl or "--",
                    "binanceOrderId": trade.binance_order_id,
                }
            )

        return {"success": True, "data": data, "total": total, "page": request.page, "pageSize": request.pageSize}

    except Exception as e:
        logger.exception(f"获取当前委托失败: {e}")
        return {"success": False, "data": [], "error": str(e)}


@router.post("/trading/recent-activity")
async def get_recent_activity(
    request: PageRequest, current_user: HLUser = Depends(get_current_hl_user), db: Session = Depends(get_db)
):
    """
    获取最近活动
    """
    try:
        config_ids = [c.id for c in db.query(HLCopyConfig).filter(HLCopyConfig.user_id == current_user.id).all()]

        if not config_ids:
            return {"success": True, "data": [], "total": 0, "page": request.page, "pageSize": request.pageSize}

        query = db.query(HLCopyTrade).filter(
            HLCopyTrade.config_id.in_(config_ids),
            HLCopyTrade.status.in_(["executed", "filled"]),  # 兼容两种状态
        )

        # 限制总数最多2000条
        total = min(query.count(), 2000)

        # 如果请求的页码超出2000条的范围，返回空数据
        max_page = (2000 + request.pageSize - 1) // request.pageSize  # 向上取整
        if request.page > max_page:
            return {"success": True, "data": [], "total": total, "page": request.page, "pageSize": request.pageSize}

        trades = (
            query.order_by(HLCopyTrade.executed_at.desc().nullslast(), HLCopyTrade.created_at.desc())
            .offset((request.page - 1) * request.pageSize)
            .limit(request.pageSize)
            .all()
        )

        # 交易类型映射：open -> 开仓, add -> 加仓, reduce -> 减仓, close -> 平仓
        trade_type_map = {"open": "开仓", "add": "加仓", "reduce": "减仓", "close": "平仓"}

        # 预先计算每个仓位的交易历史，用于计算 start_quantity
        # 按 position_id 分组，获取每个仓位的所有交易（按时间正序）
        position_ids = set(t.position_id for t in trades if t.position_id)  # type: ignore[assignment]
        position_trades_map = {}  # position_id -> [(trade_id, executed_qty, trade_type, executed_at), ...]

        if position_ids:
            # 查询这些仓位的所有已执行交易（按时间正序）
            all_position_trades = (
                db.query(HLCopyTrade)
                .filter(
                    HLCopyTrade.position_id.in_(position_ids),
                    HLCopyTrade.status.in_(["executed", "filled"]),  # 兼容两种状态
                )
                .order_by(HLCopyTrade.executed_at.asc().nullslast(), HLCopyTrade.created_at.asc())
                .all()
            )

            for t in all_position_trades:
                if t.position_id not in position_trades_map:
                    position_trades_map[t.position_id] = []
                position_trades_map[t.position_id].append(
                    {
                        "id": t.id,
                        "executed_qty": t.executed_quantity or t.size or 0,
                        "trade_type": t.trade_type,
                        "side": t.side,
                    }
                )

        # 计算每笔交易的 start_quantity（交易前仓位）
        def calculate_start_quantity(trade) -> float:
            if not trade.position_id:
                return 0.0

            position_trades = position_trades_map.get(trade.position_id, [])
            if not position_trades:
                return 0.0

            # 按时间顺序累加，找到当前交易前的仓位
            running_position = 0.0
            for pt in position_trades:
                if pt["id"] == trade.id:
                    # 找到当前交易，返回此时的仓位（即交易前仓位）
                    return running_position

                # 累加仓位变化
                qty = pt["executed_qty"]
                if pt["trade_type"] in ("open", "add"):
                    running_position += qty
                elif pt["trade_type"] in ("reduce", "close"):
                    running_position = max(0, running_position - qty)

            return running_position

        result_data = []
        for trade in trades:
            coin = trade.symbol.replace("USDT", "") if trade.symbol else ""  # type: ignore[assignment]

            # 计算交易前的仓位数量（起始数量）
            start_quantity = calculate_start_quantity(trade)

            # 计算已实现盈亏
            realized_pnl = _get_trade_pnl(trade, db)

            # 确定交易方向
            if trade.position_side:  # type: ignore[assignment]
                direction = trade.position_side.lower()
            elif trade.trade_type in ("open", "add"):
                # 开仓/加仓：BUY=多，SELL=空
                direction = "long" if trade.side == "BUY" else "short"  # type: ignore[assignment]
            else:
                # 平仓/减仓：从持仓记录获取方向
                position = db.query(HLCopyPosition).filter(HLCopyPosition.id == trade.position_id).first()
                if position:
                    direction = position.side.lower()
                else:
                    # 兜底：反向推断（BUY平空=空，SELL平多=多）
                    direction = "short" if trade.side == "BUY" else "long"  # type: ignore[assignment]

            result_data.append(
                {
                    "market": coin,
                    "coinIcon": get_coin_icon_url(coin),
                    "direction": direction,
                    "tradeType": trade.trade_type or "open",
                    "type": trade_type_map.get(trade.trade_type, "开仓"),  # type: ignore[assignment]
                    "twap": trade.is_twap or False,
                    "price": trade.entry_price or trade.price or 0,
                    "executedQuantity": trade.executed_quantity or trade.size or 0,
                    "startQuantity": start_quantity,
                    "executedValue": trade.order_value or 0,
                    "fee": trade.fee or 0,
                    "realizedPnl": realized_pnl,
                    "completedTime": format_utc_time(
                        trade.executed_at or trade.created_at
                    ),  # 如果executed_at为空，使用created_at # type: ignore[assignment]
                }
            )

        return {
            "success": True,
            "data": result_data,
            "total": total,
            "page": request.page,
            "pageSize": request.pageSize,
        }

    except Exception as e:
        logger.exception(f"获取最近活动失败: {e}")
        return {"success": False, "data": [], "error": str(e)}


@router.post("/trading/history-orders")
async def get_history_orders(
    request: PageRequest, current_user: HLUser = Depends(get_current_hl_user), db: Session = Depends(get_db)
):
    """
    获取历史委托（已成交和已取消的委托，不包含市价单）
    """
    try:
        config_ids = [c.id for c in db.query(HLCopyConfig).filter(HLCopyConfig.user_id == current_user.id).all()]

        if not config_ids:
            return {"success": True, "data": [], "total": 0, "page": request.page, "pageSize": request.pageSize}

        # 只查询已成交和已取消的记录，排除市价单
        query = db.query(HLCopyTrade).filter(
            HLCopyTrade.config_id.in_(config_ids),
            HLCopyTrade.status.in_(["executed", "cancelled"]),
            HLCopyTrade.order_type != "Market",  # 排除市价单
        )

        total = query.count()
        trades = (
            query.order_by(HLCopyTrade.created_at.desc())
            .offset((request.page - 1) * request.pageSize)
            .limit(request.pageSize)
            .all()
        )

        # 订单类型显示映射
        order_type_map = {
            "Limit": "限价",
            "TakeProfit": "止盈",
            "StopLoss": "止损",
        }

        # 状态映射
        status_map = {
            "executed": "已成交",
            "cancelled": "已取消",
        }

        result_data = []
        for trade in trades:
            coin = trade.symbol.replace("USDT", "") if trade.symbol else ""  # type: ignore[assignment]

            # 正确获取方向
            direction = "long"
            if trade.position_side:  # type: ignore[assignment]
                direction = trade.position_side.lower()
            elif trade.trade_type in ["close", "reduce"] and trade.position_id:  # type: ignore[assignment]
                # 对于平仓/减仓，从关联的持仓获取方向
                position = db.query(HLCopyPosition).filter(HLCopyPosition.id == trade.position_id).first()
                if position:
                    direction = position.side.lower()
            else:
                # 对于开仓/加仓，根据side判断
                direction = "long" if trade.side == "BUY" else "short"  # type: ignore[assignment]

            # 格式化数量显示（动态精度）
            trade_size = trade.size or 0
            if trade_size >= 1:  # type: ignore[assignment]
                quantity_display = round(trade_size, 4)  # type: ignore[assignment]
            elif trade_size >= 0.01:  # type: ignore[assignment]
                quantity_display = round(trade_size, 6)  # type: ignore[assignment]
            else:
                quantity_display = round(trade_size, 8)  # type: ignore[assignment]

            result_data.append(
                {
                    "id": trade.id,
                    "time": format_utc_time(trade.created_at),  # type: ignore[assignment]
                    "market": coin,
                    "coinIcon": get_coin_icon_url(coin),
                    "type": order_type_map.get(trade.order_type, trade.order_type or "限价"),  # type: ignore[assignment]
                    "tradeType": trade.trade_type or "open",
                    "direction": direction,
                    "quantity": quantity_display,
                    "filledSize": trade.executed_quantity or 0,
                    "orderValue": trade.order_value or 0,
                    "price": trade.price or 0,
                    "priceDisplay": f"${trade.price:.2f}" if trade.price else "--",  # type: ignore[assignment]
                    "reduceOnly": trade.reduce_only or False,
                    "triggerCondition": trade.trigger_condition or "--",
                    "tpSl": trade.tp_sl or "--",
                    "status": status_map.get(trade.status, trade.status),  # type: ignore[assignment]
                }
            )

        return {
            "success": True,
            "data": result_data,
            "total": total,
            "page": request.page,
            "pageSize": request.pageSize,
        }

    except Exception as e:
        logger.exception(f"获取历史委托失败: {e}")
        return {"success": False, "data": [], "error": str(e)}


# ==================== 管理后台跟单记录 API ====================


@router.post("/admin/copy-trades")
async def get_admin_copy_trades(
    request: PageRequest, current_admin: User = Depends(get_current_admin_user), db: Session = Depends(get_db)
):
    """
    [管理后台] 获取所有跟单记录
    """
    try:
        query = db.query(HLCopyTrade)

        total = query.count()
        trades = (
            query.order_by(HLCopyTrade.created_at.desc())
            .offset((request.page - 1) * request.pageSize)
            .limit(request.pageSize)
            .all()
        )

        # 订单类型显示映射
        order_type_map = {
            "Market": "市价",
            "Limit": "限价",
            "TakeProfit": "止盈",
            "StopLoss": "止损",
        }

        # 状态映射
        status_map = {
            "pending": "待执行",
            "executed": "已成交",
            "cancelled": "已取消",
            "failed": "失败",
        }

        result = []
        for trade in trades:
            # 获取关联配置信息
            config = db.query(HLCopyConfig).filter(HLCopyConfig.id == trade.config_id).first()
            user = db.query(HLUser).filter(HLUser.id == config.user_id).first() if config else None

            # 正确获取方向
            direction = "long"
            if trade.position_side:  # type: ignore[assignment]
                direction = trade.position_side.lower()  # type: ignore[assignment]
            elif trade.trade_type in ["close", "reduce"] and trade.position_id:  # type: ignore[assignment]
                # 对于平仓/减仓，从关联的持仓获取方向
                position = db.query(HLCopyPosition).filter(HLCopyPosition.id == trade.position_id).first()
                if position:
                    direction = position.side.lower()
            else:
                # 对于开仓/加仓，根据side判断
                direction = "long" if trade.side == "BUY" else "short"  # type: ignore[assignment]

            result.append(
                {
                    "id": trade.id,
                    "configId": trade.config_id,
                    "positionId": trade.position_id,
                    "userName": user.username if user else "--",
                    "kolName": trade.kol_name or (trade.source_wallet[:8] + "..." if trade.source_wallet else "--"),  # type: ignore[assignment]
                    "sourceWallet": trade.source_wallet,
                    "binanceOrderId": trade.binance_order_id or "--",
                    "symbol": trade.symbol,
                    "market": trade.symbol.replace("USDT", "") if trade.symbol else "",  # type: ignore[assignment]
                    "orderType": order_type_map.get(trade.order_type, trade.order_type or "市价"),  # type: ignore[assignment]
                    "tradeType": trade.trade_type or "open",
                    "side": trade.side,
                    "direction": direction,
                    "size": trade.size or 0,
                    "executedQuantity": trade.executed_quantity or 0,
                    "price": trade.price or 0,
                    "entryPrice": trade.entry_price or 0,
                    "orderValue": trade.order_value or 0,
                    "leverage": trade.leverage or 1,
                    "status": status_map.get(trade.status, trade.status),  # type: ignore[assignment]
                    "statusRaw": trade.status,
                    "pnl": trade.pnl or 0,
                    "fee": trade.fee or 0,
                    "reduceOnly": trade.reduce_only or False,
                    "errorMessage": trade.error_message or "",
                    "createdAt": format_utc_time(trade.created_at),  # type: ignore[assignment]
                    "executedAt": format_utc_time(trade.executed_at),  # type: ignore[assignment]
                }
            )

        return {"success": True, "data": result, "total": total, "page": request.page, "pageSize": request.pageSize}

    except Exception as e:
        logger.exception(f"获取管理后台跟单记录失败: {e}")
        return {"success": False, "data": [], "error": str(e)}


@router.get("/admin/copy-trades/{trade_id}")
async def get_admin_copy_trade_detail(
    trade_id: int, current_admin: User = Depends(get_current_admin_user), db: Session = Depends(get_db)
):
    """
    [管理后台] 获取跟单记录详情
    """
    try:
        trade = db.query(HLCopyTrade).filter(HLCopyTrade.id == trade_id).first()
        if not trade:
            raise HTTPException(status_code=404, detail="跟单记录不存在")

        # 获取关联信息
        config = db.query(HLCopyConfig).filter(HLCopyConfig.id == trade.config_id).first()
        user = db.query(HLUser).filter(HLUser.id == config.user_id).first() if config else None
        position = (
            db.query(HLCopyPosition).filter(HLCopyPosition.id == trade.position_id).first()
            if trade.position_id
            else None
        )  # type: ignore[assignment]

        return {
            "success": True,
            "data": {
                "id": trade.id,
                "configId": trade.config_id,
                "configName": config.name if config else "--",
                "positionId": trade.position_id,
                "userName": user.username if user else "--",
                "userEmail": user.email if user else "--",
                "kolName": trade.kol_name,
                "sourceWallet": trade.source_wallet,
                "sourceOrderId": trade.source_order_id,
                "binanceOrderId": trade.binance_order_id,
                "symbol": trade.symbol,
                "orderType": trade.order_type,
                "tradeType": trade.trade_type,
                "side": trade.side,
                "positionSide": trade.position_side,
                "size": trade.size,
                "executedQuantity": trade.executed_quantity,
                "price": trade.price,
                "entryPrice": trade.entry_price,
                "exitPrice": trade.exit_price,
                "orderValue": trade.order_value,
                "leverage": trade.leverage,
                "marginType": trade.margin_type,
                "status": trade.status,
                "reduceOnly": trade.reduce_only,
                "triggerCondition": trade.trigger_condition,
                "tpSl": trade.tp_sl,
                "pnl": trade.pnl,
                "fee": trade.fee,
                "errorMessage": trade.error_message,
                "createdAt": trade.created_at.isoformat() if trade.created_at else None,  # type: ignore[assignment]
                "executedAt": trade.executed_at.isoformat() if trade.executed_at else None,  # type: ignore[assignment]
                "closedAt": trade.closed_at.isoformat() if trade.closed_at else None,  # type: ignore[assignment]
                "position": {
                    "id": position.id,
                    "symbol": position.symbol,
                    "side": position.side,
                    "status": position.status,
                    "totalSize": position.total_size,
                    "avgEntryPrice": position.avg_entry_price,
                    "avgExitPrice": position.avg_exit_price,
                    "realizedPnl": position.realized_pnl,
                    "holdingTime": position.holding_time,
                }
                if position
                else None,
            },
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"获取跟单记录详情失败: {e}")
        return {"success": False, "error": str(e)}
