from datetime import datetime, timezone, timedelta
from decimal import Decimal
from typing import Any, Optional
import time

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_async_db
from app.models.hyperliquid_models import HLFundingTrade, HLUser, HLUserWallet, HLWalletAuthStatus, HLTrade
from app.services.hyperliquid.funding.activation_service import WalletActivationService
from app.services.hyperliquid.funding.builder_fee_service import BuilderFeeService
from app.services.hyperliquid.funding.action_service import HyperliquidFundingActionService
from app.services.hyperliquid.funding.wallet_service import FundingWalletService
from app.services.hyperliquid.funding.worker_service import get_wallet_activation_worker_service
from app.api.endpoints.hyperliquid_auth import get_current_hl_user
from app.services.privy.wallet_service import PrivyWalletService
from app.services.shared.kol_notification import notify_wallet_event
from app.utils.logger import setup_logger

logger = setup_logger(__name__)

router = APIRouter()
MIN_FUNDING_TRANSFER_AMOUNTS = {
    "USDC": Decimal("0.01"),
    "ETH": Decimal("0.00001"),
}


class FundingWalletRegisterRequest(BaseModel):
    """资金钱包登记请求。"""

    wallet_address: str = Field(..., min_length=42, max_length=100, description="资金钱包地址")
    chain_type: str = Field(default="ethereum", description="链类型")
    privy_wallet_id: Optional[str] = Field(default=None, description="Privy 钱包 ID")


class FundingWalletAuthStatusResponse(BaseModel):
    """资金钱包授权状态响应。"""

    status: str
    is_authorized: bool
    is_activated: bool


class FundingWalletSessionSignerConfirmRequest(BaseModel):
    """Session Signer 授权确认请求。"""

    wallet_address: str = Field(..., min_length=42, max_length=100, description="资金钱包地址")


class FundingWalletSessionSignerSignatureResponse(BaseModel):
    """Session Signer 授权签名响应。"""

    wallet_address: str
    privy_wallet_id: str
    signer_id: str
    request_url: str
    request_body: dict[str, Any]
    authorization_signature: str


class FundingWalletActivateRequest(BaseModel):
    """资金钱包激活请求。"""

    wallet_address: str = Field(..., min_length=42, max_length=100, description="资金钱包地址")
    amount_usdc: Optional[Decimal] = Field(default=None, gt=0, description="计划激活的 USDC 金额")
    start_step: Optional[str] = Field(default=None, description="可选起始步骤，用于失败后续跑")
    skip_deposit_if_account_ready: bool = Field(
        default=False,
        description="若 Hyperliquid 账户已存在，则跳过 deposit 步骤继续补激活",
    )


class FundingWalletWithdrawRequest(BaseModel):
    """Hyperliquid -> Arbitrum 提现请求。"""

    wallet_address: str = Field(..., min_length=42, max_length=100, description="资金钱包地址")
    amount_usdc: Decimal = Field(..., gt=0, description="提现 USDC 金额")
    destination_address: Optional[str] = Field(default=None, min_length=42, max_length=100, description="Arbitrum 接收地址")


class FundingWalletTransferRequest(BaseModel):
    """Arbitrum 资金钱包外部转账请求。"""

    wallet_address: str = Field(..., min_length=42, max_length=100, description="资金钱包地址")
    destination_address: str = Field(..., min_length=42, max_length=100, description="Arbitrum 接收地址")
    asset: str = Field(..., min_length=3, max_length=20, description="转账资产，目前支持 USDC / ETH")
    amount: Decimal = Field(..., gt=0, description="转账数量")


class FundingWalletResponse(BaseModel):
    """资金钱包响应。"""

    id: int
    wallet_address: str
    privy_wallet_id: Optional[str]
    chain_type: str
    eth_balance: Optional[str]
    usdc_balance: Optional[str]
    is_active: bool
    agent_address: Optional[str]
    agent_valid_until: Optional[str]
    created_at: Optional[str]
    updated_at: Optional[str]
    auth_status: FundingWalletAuthStatusResponse
    total_trades: Optional[int] = None  # 该用户所有资金钱包的成交记录总数（来自 HLTrade）


class FundingWalletListResponse(BaseModel):
    """资金钱包列表响应。"""

    items: list[FundingWalletResponse]
    total: int


class FundingWalletLimitResponse(BaseModel):
    """资金钱包数量限制响应。"""

    wallet_count: int
    wallet_limit: int
    can_create_more: bool


class FundingWalletActivationEventResponse(BaseModel):
    """激活任务事件响应。"""

    id: int
    step: str
    level: str
    message: str
    payload: Optional[dict[str, Any]]
    created_at: Optional[str]


class FundingWalletActivationJobResponse(BaseModel):
    """激活任务响应。"""

    id: int
    wallet_id: int
    wallet_address: str
    user_id: int
    amount_usdc: Optional[str]
    start_step: Optional[str]
    current_step: Optional[str]
    status: str
    error_code: Optional[str]
    retry_count: int
    deposit_tx_hash: Optional[str]
    referral_tx_hash: Optional[str]
    agent_tx_hash: Optional[str]
    builder_fee_tx_hash: Optional[str]
    created_at: Optional[str]
    started_at: Optional[str]
    finished_at: Optional[str]
    events: list[FundingWalletActivationEventResponse] = Field(default_factory=list)


class FundingWalletActivationJobSummaryResponse(BaseModel):
    """激活任务响应"""

    id: int
    wallet_id: int
    wallet_address: str
    user_id: int
    amount_usdc: Optional[str]
    start_step: Optional[str]
    current_step: Optional[str]
    status: str
    error_code: Optional[str]
    retry_count: int
    deposit_tx_hash: Optional[str]
    referral_tx_hash: Optional[str]
    agent_tx_hash: Optional[str]
    builder_fee_tx_hash: Optional[str]
    created_at: Optional[str]
    started_at: Optional[str]
    finished_at: Optional[str]


class FundingWalletWithdrawResponse(BaseModel):
    """Hyperliquid -> Arbitrum 提现响应。"""

    wallet_address: str
    destination_address: str
    amount_usdc: str
    status: str
    message: str
    payload: Optional[dict[str, Any]] = None


class FundingWalletTransferResponse(BaseModel):
    """Arbitrum 资金钱包外部转账响应。"""

    wallet_address: str
    destination_address: str
    asset: str
    amount: str
    status: str
    message: str
    sponsored: bool
    sponsored_count_today: int
    sponsored_daily_limit: int
    payload: Optional[dict[str, Any]] = None


class FundingWalletTransferSponsorStatusResponse(BaseModel):
    """资金钱包外部转账 sponsor 状态响应。"""

    wallet_address: str
    sponsored_count_today: int
    sponsored_daily_limit: int
    remaining_sponsored_transfers: int
    can_sponsor: bool


class FundingWalletBuilderFeeStatusResponse(BaseModel):
    """Builder Fee 审批状态响应。"""

    wallet_address: str
    builder_address: str
    configured_fee_rate: str
    approved_fee_rate: Optional[str]
    approved_builders: list[str]
    builder_approved: bool
    fee_rate_sufficient: bool
    is_active: bool
    checked_at: Optional[str]
    data_source: str


class FundingWalletStrategyStatsResponse(BaseModel):
    """资金钱包策略统计响应。"""

    wallet_address: str
    period: str = "180d"
    win_rate: float
    total_fills: int
    winning_fills: int
    period_start: str
    period_end: str


class FundingWalletTradeHistoryItem(BaseModel):
    """资金钱包交易历史条目。"""

    id: int
    action_type: str
    amount: Optional[str]
    destination: Optional[str]
    tx_hash: Optional[str]
    nonce: Optional[str]
    status: str
    created_at: Optional[str]


class FundingWalletTradeHistoryResponse(BaseModel):
    """资金钱包交易历史响应。"""

    wallet_address: str
    trades: list[FundingWalletTradeHistoryItem]
    total: int
    page: int
    page_size: int
    total_pages: int


def _resolve_auth_status_summary(auth_status: HLWalletAuthStatus) -> tuple[str, bool, bool]:
    activation_status = (auth_status.activation_status or "idle").strip().lower()
    is_authorized = bool(auth_status.session_signer_authorized)
    is_activated = bool(auth_status.all_authorized)

    if activation_status in {"pending", "running"}:
        return "activating", is_authorized, is_activated
    if is_activated or activation_status == "completed":
        return "activated", is_authorized, True
    if activation_status == "failed":
        return "failed", is_authorized, False
    if is_authorized:
        return "authorized", True, False
    return "unauthorized", False, False


def _serialize_auth_status(auth_status: Optional[HLWalletAuthStatus]) -> FundingWalletAuthStatusResponse:
    auth = auth_status or HLWalletAuthStatus(
        session_signer_authorized=False,
        deposit_done=False,
        referral_done=False,
        agent_done=False,
        builder_fee_done=False,
        all_authorized=False,
        activation_status="idle",
    )
    status, is_authorized, is_activated = _resolve_auth_status_summary(auth)
    return FundingWalletAuthStatusResponse(
        status=status,
        is_authorized=is_authorized,
        is_activated=is_activated,
    )


def _serialize_activation_job(job, include_events: bool = True) -> FundingWalletActivationJobResponse:
    wallet = job.wallet
    events = list(job.events or []) if include_events else []
    return FundingWalletActivationJobResponse(
        id=job.id,
        wallet_id=job.wallet_id,
        wallet_address=wallet.wallet_address if wallet else "",
        user_id=job.user_id,
        amount_usdc=str(job.amount_usdc) if job.amount_usdc is not None else None,
        start_step=job.start_step,
        current_step=job.current_step,
        status=job.status or "pending",
        error_code=job.error_code,
        error_message=job.error_message,
        retry_count=job.retry_count or 0,
        deposit_tx_hash=job.deposit_tx_hash,
        referral_tx_hash=job.referral_tx_hash,
        agent_tx_hash=job.agent_tx_hash,
        builder_fee_tx_hash=job.builder_fee_tx_hash,
        created_at=job.created_at.isoformat() if job.created_at else None,
        started_at=job.started_at.isoformat() if job.started_at else None,
        finished_at=job.finished_at.isoformat() if job.finished_at else None,
        events=[
            FundingWalletActivationEventResponse(
                id=event.id,
                step=event.step,
                level=event.level or "info",
                message=event.message,
                payload=event.payload,
                created_at=event.created_at.isoformat() if event.created_at else None,
            )
            for event in events
        ],
    )


def _serialize_activation_job_summary(job) -> FundingWalletActivationJobSummaryResponse:
    wallet = job.wallet
    return FundingWalletActivationJobSummaryResponse(
        id=job.id,
        wallet_id=job.wallet_id,
        wallet_address=wallet.wallet_address if wallet else "",
        user_id=job.user_id,
        amount_usdc=str(job.amount_usdc) if job.amount_usdc is not None else None,
        start_step=job.start_step,
        current_step=job.current_step,
        status=job.status or "pending",
        error_code=job.error_code,
        retry_count=job.retry_count or 0,
        deposit_tx_hash=job.deposit_tx_hash,
        referral_tx_hash=job.referral_tx_hash,
        agent_tx_hash=job.agent_tx_hash,
        builder_fee_tx_hash=job.builder_fee_tx_hash,
        created_at=job.created_at.isoformat() if job.created_at else None,
        started_at=job.started_at.isoformat() if job.started_at else None,
        finished_at=job.finished_at.isoformat() if job.finished_at else None,
    )


def _serialize_builder_fee_status(wallet_address: str, status_data) -> FundingWalletBuilderFeeStatusResponse:
    """序列化 Builder Fee 状态。"""
    return FundingWalletBuilderFeeStatusResponse(
        wallet_address=wallet_address,
        builder_address=status_data.builder_address,
        configured_fee_rate=str(status_data.configured_fee_rate),
        approved_fee_rate=str(status_data.approved_fee_rate) if status_data.approved_fee_rate is not None else None,
        approved_builders=status_data.approved_builders,
        builder_approved=bool(status_data.builder_approved),
        fee_rate_sufficient=bool(status_data.fee_rate_sufficient),
        is_active=bool(status_data.is_active),
        checked_at=status_data.checked_at.isoformat() if getattr(status_data, "checked_at", None) else None,
        data_source=getattr(status_data, "data_source", "remote"),
    )


def _serialize_local_builder_fee_status(wallet: HLUserWallet):
    """把本地授权状态转换成 Builder Fee 快照，默认供页面展示。"""
    auth_status = wallet.auth_status
    builder_fee_done = bool(auth_status.builder_fee_done) if auth_status else False
    return _serialize_builder_fee_status(
        wallet.wallet_address,
        type(
            "LocalBuilderFeeStatus",
            (),
            {
                "builder_address": settings.HYPERLIQUID_BUILDER_ADDRESS.strip().lower(),
                "configured_fee_rate": Decimal(str(settings.HYPERLIQUID_BUILDER_FEE_RATE)),
                "approved_fee_rate": Decimal(str(settings.HYPERLIQUID_BUILDER_FEE_RATE)) if builder_fee_done else None,
                "approved_builders": [settings.HYPERLIQUID_BUILDER_ADDRESS.strip().lower()] if builder_fee_done else [],
                "builder_approved": builder_fee_done,
                "fee_rate_sufficient": builder_fee_done,
                "is_active": builder_fee_done,
                "checked_at": getattr(auth_status, "builder_fee_checked_at", None),
                "data_source": "local",
            },
        )(),
    )


def _sync_builder_fee_auth_status(wallet: HLUserWallet, status_data) -> None:
    """把远端 Builder Fee 查询结果回写到本地授权状态。"""
    auth_status = wallet.auth_status
    if not auth_status:
        return

    auth_status.builder_fee_done = bool(status_data.is_active)
    auth_status.builder_fee_checked_at = getattr(status_data, "checked_at", None)
    auth_status.all_authorized = bool(
        auth_status.session_signer_authorized
        and auth_status.deposit_done
        and auth_status.referral_done
        and auth_status.agent_done
        and auth_status.builder_fee_done
    )

    if auth_status.builder_fee_done:
        auth_status.error_step = None
        auth_status.error_message = None
        if auth_status.all_authorized:
            auth_status.activation_status = "completed"
    else:
        auth_status.activation_status = "idle"
        auth_status.error_step = "builder_fee"
        auth_status.error_message = "Builder Fee 授权已失效，请重新激活资金钱包"


def _serialize_wallet(wallet: HLUserWallet, total_trades: Optional[int] = None) -> FundingWalletResponse:
    return FundingWalletResponse(
        id=wallet.id,
        wallet_address=wallet.wallet_address,
        privy_wallet_id=wallet.privy_wallet_id,
        chain_type=FundingWalletService._normalize_chain_type(wallet.chain_type),
        eth_balance=str(wallet.eth_balance) if wallet.eth_balance is not None else None,
        usdc_balance=str(wallet.usdc_balance) if wallet.usdc_balance is not None else None,
        is_active=bool(wallet.is_active),
        agent_address=wallet.agent_address,
        agent_valid_until=wallet.agent_valid_until.isoformat() if wallet.agent_valid_until else None,
        created_at=wallet.created_at.isoformat() if wallet.created_at else None,
        updated_at=wallet.updated_at.isoformat() if wallet.updated_at else None,
        auth_status=_serialize_auth_status(wallet.auth_status),
        total_trades=total_trades,
    )


def _require_wallet_address(wallet_address: Optional[str]) -> str:
    """统一校验资金钱包地址参数。"""
    if not wallet_address:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="缺少资金钱包地址")
    return wallet_address


@router.post("/funding/register", response_model=FundingWalletResponse)
async def register_funding_wallet(
    request: FundingWalletRegisterRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """登记用户资金钱包。"""
    current_user_id = current_user.id
    service = FundingWalletService(db)
    try:
        wallet = await service.register_wallet(
            user_id=current_user_id,
            wallet_address=request.wallet_address,
            chain_type=request.chain_type,
            privy_wallet_id=request.privy_wallet_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    notify_wallet_event(wallet.wallet_address, "wallet:add")

    return _serialize_wallet(wallet)


class SetActiveFundingWalletRequest(BaseModel):
    """切换活跃钱包请求。"""

    wallet_address: str = Field(..., min_length=42, max_length=100, description="资金钱包地址")


@router.put("/funding/active", response_model=FundingWalletResponse)
async def set_active_funding_wallet(
    request: SetActiveFundingWalletRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """切换当前活跃钱包，确保同一用户只有一个活跃钱包。"""
    service = FundingWalletService(db)
    try:
        wallet = await service.set_active_wallet(current_user.id, request.wallet_address)
    except ValueError as exc:
        detail = str(exc)
        status_code = status.HTTP_400_BAD_REQUEST
        if detail == "未找到资金钱包":
            status_code = status.HTTP_404_NOT_FOUND
        raise HTTPException(status_code=status_code, detail=detail) from exc

    return _serialize_wallet(wallet)


@router.get("/funding", response_model=FundingWalletListResponse)
async def list_funding_wallets(
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """查询当前用户资金钱包列表。"""
    service = FundingWalletService(db)
    wallets = await service.list_wallets(current_user.id)
    return FundingWalletListResponse(items=[_serialize_wallet(wallet) for wallet in wallets], total=len(wallets))


@router.get("/funding/balance", response_model=FundingWalletResponse)
async def get_funding_wallet_balance(
    wallet_address: str = Query(..., description="资金钱包地址"),
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """使用 Privy 官方余额接口查询资金钱包余额。"""
    current_user_id = current_user.id  # 提前提取，避免后续访问 detached 对象触发 MissingGreenlet
    service = FundingWalletService(db)
    wallet = await service.get_wallet_by_address(current_user_id, _require_wallet_address(wallet_address))
    if not wallet:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到资金钱包")

    if not wallet.privy_wallet_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="该钱包未绑定 Privy 钱包 ID，无法查询余额"
        )

    normalized_address = wallet.wallet_address.lower()

    try:
        # Funding 钱包的充值/余额查询统一走 Arbitrum，
        # 前端展示的 chain_type 不应影响 Privy 余额查询链路。
        chain_name = "arbitrum"

        logger.debug(f"通过 Privy API 查询余额: {normalized_address[:10]}... (链: {chain_name})")
        query_start = time.time()

        privy_service = PrivyWalletService()
        balance_data = await privy_service.get_wallet_balance(
            wallet_id=wallet.privy_wallet_id,
            chain=chain_name,
        )

        eth_balance = Decimal(str(balance_data.get("eth_balance", "0")))
        usdc_balance = Decimal(str(balance_data.get("usdc_balance", "0")))

        query_time = time.time() - query_start
        logger.debug("Privy 余额查询完成: %s... (chain=%s, %.2fs)", normalized_address[:10], chain_name, query_time)

        wallet = await service.update_wallet_balance(
            current_user_id,
            wallet.wallet_address,
            eth_balance,
            usdc_balance,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except Exception as exc:
        logger.error(f"获取 Privy 余额失败: {normalized_address[:10]}... - {str(exc)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"获取余额失败: {str(exc)}"
        ) from exc

    # 重新查询钱包（update_wallet_balance 提交后原 ORM 对象已 detached，需重新加载 auth_status）
    wallet = await service.get_wallet_by_address(current_user_id, wallet_address)
    if not wallet:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到资金钱包")

    # 追加 HLTrade 计数
    total_trades_result = await db.scalar(
        select(func.count(HLTrade.id))
        .where(HLTrade.user_id == current_user_id)
    )
    total_trades = total_trades_result or 0

    return _serialize_wallet(wallet, total_trades=total_trades)


@router.get("/funding/check-limit", response_model=FundingWalletLimitResponse)
async def get_funding_wallet_limit_status(
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """查询资金钱包数量限制状态。"""
    service = FundingWalletService(db)
    status_data = await service.get_wallet_limit_status(current_user.id)
    return FundingWalletLimitResponse(**status_data)


@router.get("/funding/builder-fee-status", response_model=FundingWalletBuilderFeeStatusResponse)
async def get_funding_wallet_builder_fee_status(
    wallet_address: str = Query(..., description="资金钱包地址"),
    refresh: bool = Query(default=False, description="是否立即从 Hyperliquid 刷新远端状态"),
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """查询资金钱包 Builder Fee 状态，默认返回本地快照。"""
    service = FundingWalletService(db)
    wallet = await service.get_wallet_by_address(current_user.id, _require_wallet_address(wallet_address))
    if not wallet:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到资金钱包")

    if not refresh:
        return _serialize_local_builder_fee_status(wallet)

    try:
        status_data = await BuilderFeeService().get_builder_fee_status(wallet.wallet_address)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    status_data.checked_at = datetime.now(timezone.utc)
    status_data.data_source = "remote"
    _sync_builder_fee_auth_status(wallet, status_data)
    await db.commit()

    return _serialize_builder_fee_status(wallet.wallet_address, status_data)


@router.get("/funding/auth-status", response_model=FundingWalletAuthStatusResponse)
async def get_funding_wallet_auth_status(
    wallet_address: str = Query(..., description="资金钱包地址"),
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """查询资金钱包授权状态。"""
    service = FundingWalletService(db)
    wallet = await service.get_wallet_by_address(current_user.id, _require_wallet_address(wallet_address))
    if not wallet:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到资金钱包")

    return _serialize_auth_status(wallet.auth_status)


@router.post("/funding/session-signer/confirm", response_model=FundingWalletAuthStatusResponse)
async def confirm_funding_wallet_session_signer(
    request: FundingWalletSessionSignerConfirmRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """确认资金钱包已完成 Session Signer 授权。"""
    funding_wallet_service = FundingWalletService(db)
    privy_wallet_service = PrivyWalletService()

    try:
        wallet = await funding_wallet_service.get_wallet_by_address(current_user.id, request.wallet_address)
        if not wallet:
            raise ValueError("未找到资金钱包")
        if not wallet.privy_wallet_id:
            raise ValueError("资金钱包缺少 Privy 钱包 ID，无法校验 Session Signer")

        authorized = await privy_wallet_service.is_session_signer_authorized(
            wallet_id=wallet.privy_wallet_id,
            expected_wallet_address=wallet.wallet_address,
        )
        auth_status = await funding_wallet_service.update_session_signer_authorization(
            user_id=current_user.id,
            wallet_address=request.wallet_address,
            authorized=authorized,
        )
    except ValueError as exc:
        detail = str(exc)
        status_code = status.HTTP_400_BAD_REQUEST
        if detail == "未找到资金钱包":
            status_code = status.HTTP_404_NOT_FOUND
        raise HTTPException(status_code=status_code, detail=detail) from exc

    if not auth_status.session_signer_authorized:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "SESSION_SIGNER_REQUIRED",
                "message": "Privy 钱包尚未完成 Session Signer 授权",
            },
        )

    return _serialize_auth_status(auth_status)


@router.get("/funding/signer-signature", response_model=FundingWalletSessionSignerSignatureResponse)
async def get_funding_wallet_session_signer_signature(
    wallet_address: str = Query(..., description="资金钱包地址"),
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """获取 addSessionSigners() 所需的后端授权签名。"""
    funding_wallet_service = FundingWalletService(db)
    privy_wallet_service = PrivyWalletService()

    wallet = await funding_wallet_service.get_wallet_by_address(
        current_user.id, _require_wallet_address(wallet_address)
    )
    if not wallet:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到资金钱包")
    if not wallet.privy_wallet_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="资金钱包缺少 Privy 钱包 ID")

    try:
        signature_data = privy_wallet_service.build_add_session_signer_request(wallet.privy_wallet_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return FundingWalletSessionSignerSignatureResponse(
        wallet_address=wallet.wallet_address,
        privy_wallet_id=wallet.privy_wallet_id,
        signer_id=signature_data["signer_id"],
        request_url=signature_data["request_url"],
        request_body=signature_data["request_body"],
        authorization_signature=signature_data["authorization_signature"],
    )


@router.post("/funding/activate", response_model=FundingWalletActivationJobSummaryResponse)
async def activate_funding_wallet(
    request: FundingWalletActivateRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """创建或复用资金钱包激活任务。"""
    funding_wallet_service = FundingWalletService(db)
    activation_service = WalletActivationService(db)
    wallet_address = _require_wallet_address(request.wallet_address)

    wallet = await funding_wallet_service.get_wallet_by_address(current_user.id, wallet_address)
    if not wallet:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到资金钱包")

    try:
        job = await activation_service.create_or_get_activation_job(
            user_id=current_user.id,
            wallet=wallet,
            amount_usdc=request.amount_usdc,
            start_step=request.start_step,
            skip_deposit_if_account_ready=request.skip_deposit_if_account_ready,
        )
    except ValueError as exc:
        detail = str(exc)
        status_code = status.HTTP_400_BAD_REQUEST
        if detail in {"资金钱包尚未完成 Session Signer 授权", "资金钱包已完成激活"}:
            status_code = status.HTTP_409_CONFLICT
        raise HTTPException(status_code=status_code, detail=detail) from exc

    get_wallet_activation_worker_service().schedule_job(job.id)
    return _serialize_activation_job_summary(job)


@router.post("/funding/withdraw", response_model=FundingWalletWithdrawResponse)
async def withdraw_funding_wallet_to_arbitrum(
    request: FundingWalletWithdrawRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """执行 Hyperliquid -> Arbitrum 提现。"""
    funding_wallet_service = FundingWalletService(db)
    wallet_address = _require_wallet_address(request.wallet_address)
    wallet = await funding_wallet_service.get_wallet_by_address(current_user.id, wallet_address)
    if not wallet:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到资金钱包")
    wallet_address_value = wallet.wallet_address

    auth_status = wallet.auth_status
    if not auth_status or not auth_status.session_signer_authorized:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "SESSION_SIGNER_REQUIRED",
                "message": "资金钱包尚未完成 Session Signer 授权",
            },
        )

    destination_address = _require_wallet_address(request.destination_address or wallet.wallet_address)

    try:
        receipt = await HyperliquidFundingActionService().withdraw_to_arbitrum(
            wallet=wallet,
            amount_usdc=request.amount_usdc,
            destination_address=destination_address,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception(
            "Hyperliquid 提现失败 wallet=%s destination=%s",
            wallet.wallet_address,
            destination_address,
        )
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Hyperliquid 提现失败，请稍后重试") from exc

    tx_hash = receipt.tx_hash
    if tx_hash:
        if existing := await db.scalar(
            select(HLFundingTrade.id).where(HLFundingTrade.tx_hash == tx_hash)
        ):
            logger.warning(f"HLFundingTrade 已存在，跳过写入: tx_hash={tx_hash[:10]}...")
        else:
            trade = HLFundingTrade(
                wallet_id=wallet.id,
                user_id=current_user.id,
                wallet_address=wallet.wallet_address,
                action_type="withdraw",
                amount=receipt.payload.get("amount_usdc") if receipt.payload else None,
                destination=receipt.payload.get("destination") if receipt.payload else None,
                tx_hash=tx_hash,
                nonce=str(receipt.payload.get("nonce")) if receipt.payload and receipt.payload.get("nonce") else None,
                status="pending",
                raw_payload=receipt.payload,
            )
            db.add(trade)
            await db.commit()

    return FundingWalletWithdrawResponse(
        wallet_address=wallet.wallet_address,
        destination_address=destination_address,
        amount_usdc=str(request.amount_usdc),
        status="submitted",
        message="Hyperliquid 提现请求已提交，预计数分钟内到账 Arbitrum 资金钱包",
        payload=receipt.payload,
    )


@router.post("/funding/transfer", response_model=FundingWalletTransferResponse)
async def transfer_funding_wallet_on_arbitrum(
    request: FundingWalletTransferRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """执行 Arbitrum 资金钱包外部转账。"""
    funding_wallet_service = FundingWalletService(db)
    funding_action_service = HyperliquidFundingActionService()
    privy_wallet_service = PrivyWalletService()
    current_user_id = int(current_user.id)
    wallet_address = _require_wallet_address(request.wallet_address)
    wallet = await funding_wallet_service.get_wallet_by_address(current_user_id, wallet_address)
    if not wallet:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到资金钱包")
    wallet_address_value = wallet.wallet_address

    auth_status = wallet.auth_status
    if not auth_status or not auth_status.session_signer_authorized:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "SESSION_SIGNER_REQUIRED",
                "message": "资金钱包尚未完成 Session Signer 授权",
            },
        )

    destination_address = _require_wallet_address(request.destination_address)
    normalized_destination_address = destination_address.lower()
    if normalized_destination_address == wallet.wallet_address.lower():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="接收地址不能与当前钱包相同")

    asset = request.asset.strip().upper()
    if asset not in {"USDC", "ETH"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="当前仅支持 USDC 或 ETH 转账")
    min_transfer_amount = MIN_FUNDING_TRANSFER_AMOUNTS[asset]
    if request.amount < min_transfer_amount:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{asset} 转账金额不能低于 {min_transfer_amount}",
        )

    lock_key = funding_wallet_service.build_sponsored_transfer_lock_key(current_user_id)
    sponsor = False
    sponsor_status = await funding_wallet_service.get_daily_sponsored_transfer_status(current_user_id)
    reserved_transfer_log = None
    receipt = None

    def _build_transfer_response(current_receipt: Any) -> FundingWalletTransferResponse:
        sponsored_count_today = sponsor_status["sponsored_count"] + (1 if sponsor else 0)
        message = "转账已提交" if sponsor else "转账已提交，本次自行支付 Gas 费用"
        payload = dict(current_receipt.payload or {})
        payload.update(
            {
                "tx_hash": current_receipt.tx_hash,
                "privy_transaction_id": current_receipt.transaction_id,
                "user_operation_hash": current_receipt.user_operation_hash,
            }
        )
        return FundingWalletTransferResponse(
            wallet_address=wallet_address_value,
            destination_address=normalized_destination_address,
            asset=asset,
            amount=str(request.amount),
            status="submitted",
            message=message,
            sponsored=sponsor,
            sponsored_count_today=int(sponsored_count_today),
            sponsored_daily_limit=int(sponsor_status["sponsored_limit"]),
            payload=payload,
        )

    try:
        await db.execute(text(f"SELECT pg_advisory_xact_lock({lock_key})"))

        sponsor_status = await funding_wallet_service.get_daily_sponsored_transfer_status(current_user_id)
        sponsor = bool(sponsor_status["can_sponsor"])

        if sponsor:
            reserved_transfer_log = await funding_wallet_service.create_external_transfer_reservation(
                wallet=wallet,
                destination_address=normalized_destination_address,
                asset=asset,
                amount=request.amount,
                sponsored=True,
            )
        else:
            await db.rollback()

        wallet = await funding_wallet_service.get_wallet_by_address(current_user_id, wallet_address_value)
        if not wallet:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到资金钱包")

        if not sponsor:
            if not wallet.privy_wallet_id:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="资金钱包缺少 Privy 钱包 ID")

            balance_data = await privy_wallet_service.get_wallet_balance(
                wallet_id=wallet.privy_wallet_id,
                chain="arbitrum",
            )
            available_eth = Decimal(str(balance_data.get("eth_balance", "0")))
            fee_estimate = await funding_action_service.estimate_arbitrum_transfer_fee(
                wallet_address=wallet.wallet_address,
                destination_address=normalized_destination_address,
                asset=asset,
                amount=request.amount,
            )
            required_eth = Decimal(str(fee_estimate["required_fee_eth"]))
            if asset == "ETH":
                required_eth += request.amount

            if available_eth < required_eth:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="今日 Gas 额度已用完，Arbitrum ETH 余额不足，无法支付 Gas",
                )

        receipt = await funding_action_service.transfer_on_arbitrum(
            wallet=wallet,
            destination_address=normalized_destination_address,
            asset=asset,
            amount=request.amount,
            sponsor=sponsor,
        )
        if reserved_transfer_log:
            await funding_wallet_service.finalize_external_transfer(
                reserved_transfer_log,
                tx_hash=receipt.tx_hash,
                privy_transaction_id=receipt.transaction_id,
                user_operation_hash=receipt.user_operation_hash,
                status="submitted",
            )
        else:
            await funding_wallet_service.record_external_transfer(
                wallet=wallet,
                destination_address=normalized_destination_address,
                asset=asset,
                amount=request.amount,
                sponsored=False,
                tx_hash=receipt.tx_hash,
                privy_transaction_id=receipt.transaction_id,
                user_operation_hash=receipt.user_operation_hash,
                status="submitted",
            )
    except ValueError as exc:
        if reserved_transfer_log and receipt is None:
            await funding_wallet_service.release_external_transfer_reservation(reserved_transfer_log)
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except HTTPException:
        if reserved_transfer_log and receipt is None:
            await funding_wallet_service.release_external_transfer_reservation(reserved_transfer_log)
        await db.rollback()
        raise
    except Exception as exc:
        if reserved_transfer_log and receipt is None:
            await funding_wallet_service.release_external_transfer_reservation(reserved_transfer_log)
        await db.rollback()
        if receipt is not None:
            logger.exception(
                "Arbitrum 外部转账已提交但写库失败 wallet=%s destination=%s asset=%s sponsor=%s",
                wallet_address_value,
                normalized_destination_address,
                asset,
                sponsor,
            )
            return _build_transfer_response(receipt)
        logger.exception(
            "Arbitrum 外部转账失败 wallet=%s destination=%s asset=%s sponsor=%s",
            wallet_address_value,
            normalized_destination_address,
            asset,
            sponsor,
        )
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="转账失败，请稍后重试") from exc

    return _build_transfer_response(receipt)


@router.get("/funding/transfer-sponsor-status", response_model=FundingWalletTransferSponsorStatusResponse)
async def get_funding_wallet_transfer_sponsor_status(
    wallet_address: str = Query(..., description="资金钱包地址"),
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """查询资金钱包外部转账的 sponsor 配额状态。"""
    funding_wallet_service = FundingWalletService(db)
    wallet = await funding_wallet_service.get_wallet_by_address(current_user.id, _require_wallet_address(wallet_address))
    if not wallet:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到资金钱包")

    sponsor_status = await funding_wallet_service.get_daily_sponsored_transfer_status(current_user.id)
    return FundingWalletTransferSponsorStatusResponse(
        wallet_address=wallet.wallet_address,
        sponsored_count_today=int(sponsor_status["sponsored_count"]),
        sponsored_daily_limit=int(sponsor_status["sponsored_limit"]),
        remaining_sponsored_transfers=int(sponsor_status["remaining"]),
        can_sponsor=bool(sponsor_status["can_sponsor"]),
    )


@router.get("/funding/activation-jobs/{job_id}", response_model=FundingWalletActivationJobResponse)
async def get_funding_wallet_activation_job(
    job_id: int,
    include_events: bool = Query(default=False, description="是否返回完整事件列表"),
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """查询资金钱包激活任务详情。"""
    job = await WalletActivationService(db).get_job_by_id(
        user_id=current_user.id,
        job_id=job_id,
        include_events=include_events,
    )
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到激活任务")
    return _serialize_activation_job(job, include_events=include_events)


@router.get("/funding/strategy-stats", response_model=FundingWalletStrategyStatsResponse)
async def get_funding_wallet_strategy_stats(
    wallet_address: str = Query(..., description="资金钱包地址"),
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """查询资金钱包 180 天策略统计（胜率、盈亏成交数）。"""
    service = FundingWalletService(db)
    wallet = await service.get_wallet_by_address(current_user.id, _require_wallet_address(wallet_address))
    if not wallet:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到资金钱包")

    # 180 天统计
    now = datetime.now(timezone.utc)
    cutoff_date = now - timedelta(days=180)

    result = await db.execute(
        select(HLTrade).where(
            HLTrade.user_id == current_user.id,
            HLTrade.wallet_address == wallet.wallet_address,
            HLTrade.created_at >= cutoff_date,
        )
    )
    trades = result.scalars().all()

    # 只统计平仓成交（closed_pnl IS NOT NULL）
    closing_trades = [t for t in trades if t.closed_pnl is not None]
    winning_fills = sum(1 for t in closing_trades if float(t.closed_pnl) > 0)
    total_fills = len(closing_trades)
    win_rate = (winning_fills / total_fills * 100) if total_fills > 0 else 0.0

    return FundingWalletStrategyStatsResponse(
        wallet_address=wallet.wallet_address,
        period="180d",
        win_rate=round(win_rate, 2),
        total_fills=total_fills,
        winning_fills=winning_fills,
        period_start=cutoff_date.isoformat().replace("+00:00", "Z"),
        period_end=now.isoformat().replace("+00:00", "Z"),
    )


@router.get("/funding/trade-history", response_model=FundingWalletTradeHistoryResponse)
async def get_funding_wallet_trade_history(
    wallet_address: str = Query(..., description="资金钱包地址"),
    page: int = Query(default=1, ge=1, description="页码（从 1 开始）"),
    page_size: int = Query(default=10, ge=1, le=100, description="每页条数（最大 100）"),
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """查询资金钱包交易历史（只读取本地链上操作记录，不请求 Hyperliquid）。"""
    service = FundingWalletService(db)
    wallet = await service.get_wallet_by_address(current_user.id, _require_wallet_address(wallet_address))
    if not wallet:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到资金钱包")

    total, total_pages, trades = await service.get_trade_history_page(
        wallet_id=wallet.id,
        page=page,
        page_size=page_size,
    )

    return FundingWalletTradeHistoryResponse(
        wallet_address=wallet.wallet_address,
        trades=[
            FundingWalletTradeHistoryItem(
                id=t.id,
                action_type=t.action_type,
                amount=t.amount,
                destination=t.destination,
                tx_hash=t.tx_hash,
                nonce=t.nonce,
                status=t.status,
                created_at=t.created_at.isoformat() if t.created_at else None,
            )
            for t in trades
        ],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )
