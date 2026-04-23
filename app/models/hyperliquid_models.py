from sqlalchemy import Column, Integer, String, Float, Boolean, DateTime, Text, JSON, ForeignKey, Enum as SQLEnum, Numeric, UniqueConstraint, Index, text
from sqlalchemy.orm import relationship, Mapped, mapped_column
from sqlalchemy.sql import func
from app.core.database import Base
import enum
from datetime import datetime
from typing import Optional

class WalletCategory(str, enum.Enum):
    ALL = "ALL"
    RECOMMENDED = "RECOMMENDED"
    KOL_VC = "KOL_VC"

class CopyStatus(str, enum.Enum):
    ACTIVE = "active"
    PAUSED = "paused"
    STOPPED = "stopped"


class CopyExecutionMode(str, enum.Enum):
    BINANCE = "binance"
    HYPERLIQUID_AGENT = "hyperliquid_agent"


class CopyPauseReason(str, enum.Enum):
    USER_PAUSED = "user_paused"
    LOW_BALANCE = "low_balance"
    CIRCUIT_BREAKER = "circuit_breaker"
    PREMIUM_EXPIRED = "premium_expired"
    FUNDING_WALLET_INVALID = "funding_wallet_invalid"


def get_copy_pause_reason_key(config_id: int) -> str:
    return f"copy_config:pause_reason:{config_id}"

class HLUser(Base):
    __tablename__ = "hl_users"
    
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(50), unique=True, index=True, nullable=False)
    email = Column(String(100), unique=True, index=True, nullable=False)
    hashed_password = Column(String(255), nullable=True)
    
    binance_api_key = Column(Text)
    binance_api_secret = Column(Text)
    has_binance_config = Column(Boolean, default=False)
    
    binance_balance = Column(Float, default=0.0)
    balance_updated_at = Column(DateTime(timezone=True))
    
    is_active = Column(Boolean, default=True)
    is_premium = Column(Boolean, default=False)
    premium_expires_at = Column(DateTime(timezone=True))
    membership_level = Column(String(20), default='free')  # 'free', 'standard', 'advanced', 'custom'
    membership_started_at = Column(DateTime(timezone=True))  # 会员开始时间
    
    is_demo = Column(Boolean, default=False)
    demo_balance = Column(Numeric(28, 8), default=10000.00)  # 扩大到28位精度，支持更大金额
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    last_login_at = Column(DateTime(timezone=True))
    privy_did = Column(String(255), unique=True, index=True)
    auth_provider = Column(String(20), default="privy")
    last_privy_login_at = Column(DateTime(timezone=True))
    privy_user_payload = Column(JSON)

    # 社交媒体链接 (JSON: {"x": "https://x.com/username", "telegram": "https://telegram.me/username"})
    social_links = Column(JSON, default=dict)

    # 头像URL
    avatar_url = Column(String(500))

    # 昵称和简介
    nickname = Column(String(50))  # 昵称
    bio = Column(String(500))  # 个人简介

    # 用户偏好设置 (JSON: {"language": "zh", "currency": "USDT", "theme": "light"})
    preferences = Column(JSON, default=dict)

    # 绑定钱包相关
    trc20_wallet = Column(String(50))  # TRC20 波场钱包地址
    wallet_bound_at = Column(DateTime(timezone=True))  # 钱包绑定时间

    copy_configs = relationship("HLCopyConfig", back_populates="user")
    premium_orders = relationship("HLPremiumOrder", back_populates="user")
    funding_wallets = relationship("HLUserWallet", back_populates="user", cascade="all, delete-orphan")
    wallet_activation_jobs = relationship("HLWalletActivationJob", back_populates="user")


class HLOrder(Base):
    """Hyperliquid 订单历史记录

    持久化用户的订单历史，用于查询和统计。
    不使用外键约束，仅通过索引关联查询。
    """
    __tablename__ = "hl_orders"
    __table_args__ = (
        Index('ix_hl_orders_user_wallet', 'user_id', 'wallet_address'),
        Index('ix_hl_orders_symbol_status', 'symbol', 'status'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    wallet_address: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    # 订单信息
    order_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    symbol: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    side: Mapped[str] = mapped_column(String(4), nullable=False)  # BUY / SELL
    order_type: Mapped[str] = mapped_column(String(16), nullable=False)  # market / limit / stop

    # 订单参数
    size: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    price: Mapped[Optional[float]] = mapped_column(Numeric(20, 8), nullable=True)
    reduce_only: Mapped[bool] = mapped_column(Boolean, default=False)
    leverage: Mapped[int] = mapped_column(Integer, default=10)

    # 成交信息
    filled_size: Mapped[float] = mapped_column(Numeric(20, 8), default=0)
    average_price: Mapped[Optional[float]] = mapped_column(Numeric(20, 8), nullable=True)

    # TP/SL
    tp_price: Mapped[Optional[float]] = mapped_column(Numeric(20, 8), nullable=True)
    sl_price: Mapped[Optional[float]] = mapped_column(Numeric(20, 8), nullable=True)
    tp_order_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    sl_order_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    # 状态
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)  # open / closed / cancelled

    # 时间戳
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), onupdate=func.now())


class HLTrade(Base):
    """Hyperliquid 成交记录

    持久化用户的成交历史，用于查询和统计。
    """
    __tablename__ = "hl_trades"
    __table_args__ = (
        Index('ix_hl_trades_user_wallet', 'user_id', 'wallet_address'),
        Index('ix_hl_trades_order_id', 'order_id'),
        Index('ix_hl_trades_closed_pnl', 'closed_pnl'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    wallet_address: Mapped[str] = mapped_column(String(64), nullable=False)  # 已有 composite index

    # 成交信息
    trade_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    order_id: Mapped[str] = mapped_column(String(64), nullable=False)  # 已有 ix_hl_trades_order_id index
    symbol: Mapped[str] = mapped_column(String(16), nullable=False)
    side: Mapped[str] = mapped_column(String(4), nullable=False)  # BUY / SELL
    size: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    price: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    fee: Mapped[float] = mapped_column(Numeric(20, 8), default=0)
    tx_hash: Mapped[Optional[str]] = mapped_column(String(66), nullable=True)

    # 平仓盈亏和方向（只有平仓交易有 closed_pnl）
    closed_pnl: Mapped[Optional[float]] = mapped_column(Numeric(20, 8), nullable=True)
    direction: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)  # "Open Long" / "Close Long" / "Open Short" / "Close Short"

    # 时间戳
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HLTransfer(Base):
    """Hyperliquid 划转记录

    持久化用户的 USDC 划转历史（现货 ↔ 永续合约）。
    """
    __tablename__ = "hl_transfers"
    __table_args__ = (
        Index('ix_hl_transfers_user_wallet', 'user_id', 'wallet_address'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    wallet_address: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    # 划转信息
    transfer_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    direction: Mapped[str] = mapped_column(String(16), nullable=False)  # to_perpetual / to_spot
    amount: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # pending / completed / failed

    # 时间戳
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HLWallet(Base):
    __tablename__ = "hl_wallets"
    
    id = Column(Integer, primary_key=True, index=True)
    address = Column(String(100), unique=True, index=True, nullable=False)
    display_address = Column(String(50))
    category = Column(String(50), default='ALL')
    
    stats_24h = Column(JSON)
    stats_7d = Column(JSON)
    stats_30d = Column(JSON)
    stats_all = Column(JSON)
    
    account_value_history_24h = Column(JSON)
    pnl_history_24h = Column(JSON)
    account_value_history_7d = Column(JSON)
    pnl_history_7d = Column(JSON)
    account_value_history_30d = Column(JSON)
    pnl_history_30d = Column(JSON)
    account_value_history_all = Column(JSON)
    pnl_history_all = Column(JSON)
    
    perp_account_value_history_24h = Column(JSON)
    perp_pnl_history_24h = Column(JSON)
    perp_account_value_history_7d = Column(JSON)
    perp_pnl_history_7d = Column(JSON)
    perp_account_value_history_30d = Column(JSON)
    perp_pnl_history_30d = Column(JSON)
    perp_account_value_history_all = Column(JSON)
    perp_pnl_history_all = Column(JSON)
    
    vlm_all = Column(Float, default=0.0)
    perp_vlm_all = Column(Float, default=0.0)

    # 最后操作的币种（从成交记录中提取）
    last_action_coin = Column(String(50), default='')

    history_performance = Column(JSON)
    history_synced_at = Column(DateTime(timezone=True))
    
    is_active = Column(Boolean, default=True)
    weight = Column(Integer, default=0)
    last_sync_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    data_source = Column(String(100), default='faster100x')
    
    copy_configs = relationship("HLCopyConfig", back_populates="wallet", cascade="all, delete-orphan")


class HLUserWallet(Base):
    __tablename__ = "hl_user_wallets"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("hl_users.id", ondelete="CASCADE"), nullable=False)
    wallet_address = Column(String(100), unique=True, index=True, nullable=False)
    privy_wallet_id = Column(String(100), unique=True, index=True)
    chain_type = Column(String(30), default="arbitrum")
    eth_balance = Column(Numeric(30, 18), default=0)
    usdc_balance = Column(Numeric(20, 8), default=0)
    is_active = Column(Boolean, default=True)
    agent_address = Column(String(100))
    agent_private_key_encrypted = Column(Text)
    agent_valid_until = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    user = relationship("HLUser", back_populates="funding_wallets")
    auth_status = relationship("HLWalletAuthStatus", back_populates="wallet", uselist=False, cascade="all, delete-orphan")
    activation_jobs = relationship("HLWalletActivationJob", back_populates="wallet", cascade="all, delete-orphan")
    transfer_logs = relationship("HLWalletTransferLog", back_populates="wallet", cascade="all, delete-orphan")
    copy_configs = relationship("HLCopyConfig", back_populates="funding_wallet")

    __table_args__ = (
        UniqueConstraint("user_id", "wallet_address", name="uix_hl_user_wallets_user_wallet"),
        Index("idx_hl_user_wallets_eth_balance", "eth_balance"),
        Index("idx_hl_user_wallets_usdc_balance", "usdc_balance"),
    )


class HLWalletAuthStatus(Base):
    __tablename__ = "hl_wallet_auth_status"

    id = Column(Integer, primary_key=True, index=True)
    wallet_id = Column(Integer, ForeignKey("hl_user_wallets.id", ondelete="CASCADE"), nullable=False, unique=True)
    wallet_address = Column(String(100), nullable=False, index=True)
    session_signer_authorized = Column(Boolean, default=False)
    deposit_done = Column(Boolean, default=False)
    referral_done = Column(Boolean, default=False)
    agent_done = Column(Boolean, default=False)
    builder_fee_done = Column(Boolean, default=False)
    builder_fee_checked_at = Column(DateTime(timezone=True))
    all_authorized = Column(Boolean, default=False)
    activation_status = Column(String(20), default="idle")
    error_step = Column(String(50))
    error_message = Column(Text)
    last_job_id = Column(Integer)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    wallet = relationship("HLUserWallet", back_populates="auth_status")

    __table_args__ = (
        Index("idx_hl_wallet_auth_status_address", "wallet_address"),
        Index("idx_hl_wallet_auth_status_all_authorized", "all_authorized"),
        Index("idx_hl_wallet_auth_status_activation_status", "activation_status"),
    )


class HLWalletActivationJob(Base):
    __tablename__ = "hl_wallet_activation_jobs"

    id = Column(Integer, primary_key=True, index=True)
    wallet_id = Column(Integer, ForeignKey("hl_user_wallets.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("hl_users.id", ondelete="CASCADE"), nullable=False)
    amount_usdc = Column(Numeric(20, 8))
    start_step = Column(String(50))
    current_step = Column(String(50))
    status = Column(String(20), default="pending")
    deposit_tx_hash = Column(String(100))
    referral_tx_hash = Column(String(100))
    agent_tx_hash = Column(String(100))
    builder_fee_tx_hash = Column(String(100))
    error_code = Column(String(50))
    error_message = Column(Text)
    retry_count = Column(Integer, default=0)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    started_at = Column(DateTime(timezone=True))
    finished_at = Column(DateTime(timezone=True))

    wallet = relationship("HLUserWallet", back_populates="activation_jobs")
    user = relationship("HLUser", back_populates="wallet_activation_jobs")
    events = relationship(
        "HLWalletActivationEvent",
        back_populates="job",
        cascade="all, delete-orphan",
        order_by="HLWalletActivationEvent.id",
    )

    __table_args__ = (
        Index("idx_hl_wallet_activation_jobs_wallet_status", "wallet_id", "status"),
        Index("idx_hl_wallet_activation_jobs_status_id", "status", "id"),
        Index(
            "uix_hl_wallet_activation_jobs_wallet_active",
            "wallet_id",
            unique=True,
            postgresql_where=text("status IN ('pending', 'running')"),
        ),
        Index("idx_hl_wallet_activation_jobs_user_id", "user_id"),
    )


class HLWalletActivationEvent(Base):
    __tablename__ = "hl_wallet_activation_events"

    id = Column(Integer, primary_key=True, index=True)
    job_id = Column(Integer, ForeignKey("hl_wallet_activation_jobs.id", ondelete="CASCADE"), nullable=False)
    step = Column(String(50), nullable=False)
    level = Column(String(20), default="info")
    message = Column(Text, nullable=False)
    payload = Column(JSON)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    job = relationship("HLWalletActivationJob", back_populates="events")

    __table_args__ = (
        Index("idx_hl_wallet_activation_events_job_id", "job_id"),
        Index("idx_hl_wallet_activation_events_step", "step"),
    )


class HLWalletTransferLog(Base):
    __tablename__ = "hl_wallet_transfer_logs"

    id = Column(Integer, primary_key=True, index=True)
    wallet_id = Column(Integer, ForeignKey("hl_user_wallets.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("hl_users.id", ondelete="CASCADE"), nullable=False)
    wallet_address = Column(String(100), nullable=False, index=True)
    destination_address = Column(String(100), nullable=False, index=True)
    asset = Column(String(20), nullable=False)
    amount = Column(Numeric(30, 18), nullable=False)
    sponsored = Column(Boolean, default=False, nullable=False)
    status = Column(String(20), default="submitted", nullable=False)
    tx_hash = Column(String(100))
    privy_transaction_id = Column(String(100))
    user_operation_hash = Column(String(100))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    wallet = relationship("HLUserWallet", back_populates="transfer_logs")

    __table_args__ = (
        Index("idx_hl_wallet_transfer_logs_user_created", "user_id", "created_at"),
        Index("idx_hl_wallet_transfer_logs_user_sponsored_created", "user_id", "sponsored", "created_at"),
        Index("idx_hl_wallet_transfer_logs_wallet_created", "wallet_id", "created_at"),
    )

class HLCopyConfig(Base):
    __tablename__ = "hl_copy_configs"
    
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("hl_users.id"), nullable=False)
    wallet_id = Column(Integer, ForeignKey("hl_wallets.id"), nullable=False)
    funding_wallet_id = Column(Integer, ForeignKey("hl_user_wallets.id"), nullable=True)
    name = Column(String(100), nullable=True)
    
    status = Column(SQLEnum(CopyStatus), default=CopyStatus.PAUSED)
    copy_mode = Column(String(10), default="ratio")
    copy_ratio = Column(Float, default=1.0)
    fixed_amount = Column(Float, nullable=True)
    max_position_size = Column(Float, nullable=True)
    min_position_size = Column(Float, default=5.0)
    stop_loss_percent = Column(Float, nullable=True)
    take_profit_percent = Column(Float, nullable=True)
    
    copy_long = Column(Boolean, default=True)
    copy_short = Column(Boolean, default=True)
    max_leverage = Column(Float, default=50.0)
    margin_type = Column(String(20), default="FOLLOW")
    allowed_symbols = Column(JSON, default=list)
    blocked_symbols = Column(JSON, default=list)

    # 跟单平台配置（统一字段设计）
    source_platform = Column(String(20), default="hyperliquid")  # hyperliquid | binance | gate
    # execution_mode 只表示执行落在哪条跟单链路，不影响 source_platform 的信号来源含义。
    execution_mode = Column(String(30), default=CopyExecutionMode.BINANCE.value)
    activation_required_snapshot = Column(Boolean, default=False)
    agent_address_snapshot = Column(String(100))


    # 跟单目标（根据平台不同使用不同字段）
    # Hyperliquid: 使用 wallet_id (KOL 钱包地址)
    # Binance/Gate: 使用 kol_account_id (小号ID) + kol_id (KOL在平台的ID)
    kol_account_id = Column(Integer, nullable=True)  # 小号ID (Binance/Gate 专用)
    kol_id = Column(String(50), nullable=True)  # KOL在平台的ID (portfolio_id/leader_id)
    
    total_copied_trades = Column(Integer, default=0)
    successful_trades = Column(Integer, default=0)
    failed_trades = Column(Integer, default=0)
    winning_trades = Column(Integer, default=0)
    losing_trades = Column(Integer, default=0)
    total_pnl = Column(Float, default=0.0)
    max_profit = Column(Float, default=0.0)
    max_loss = Column(Float, default=0.0)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    started_at = Column(DateTime(timezone=True))
    stopped_at = Column(DateTime(timezone=True))
    
    user = relationship("HLUser", back_populates="copy_configs")
    wallet = relationship("HLWallet", back_populates="copy_configs")
    funding_wallet = relationship("HLUserWallet", back_populates="copy_configs")
    trades = relationship("HLCopyTrade", back_populates="config")
    positions = relationship("HLCopyPosition", back_populates="config")

    __table_args__ = (
        Index(
            "idx_hl_copy_configs_agent_reconcile",
            "status",
            "execution_mode",
            "activation_required_snapshot",
            "funding_wallet_id",
        ),
    )

class HLCopyPosition(Base):
    __tablename__ = "hl_copy_positions"
    
    id = Column(Integer, primary_key=True, index=True)
    config_id = Column(Integer, ForeignKey("hl_copy_configs.id"), nullable=False)
    
    symbol = Column(String(20), nullable=False, index=True)
    side = Column(String(10), nullable=False)
    status = Column(String(20), default="open", index=True)
    
    total_size = Column(Float, default=0.0)
    total_volume = Column(Float, default=0.0)
    avg_entry_price = Column(Float, default=0.0)
    avg_exit_price = Column(Float, default=0.0)
    entry_trades_value = Column(Float, default=0.0)
    max_size = Column(Float, default=0.0)
    max_leverage = Column(Float, default=1.0)
    trade_count = Column(Integer, default=0)
    
    tp_order_id = Column(String(50))
    sl_order_id = Column(String(50))
    
    realized_pnl = Column(Float, default=0.0)
    total_fee = Column(Float, default=0.0)
    
    opened_at = Column(DateTime(timezone=True), server_default=func.now())
    closed_at = Column(DateTime(timezone=True))
    holding_time = Column(String(50))
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    
    config = relationship("HLCopyConfig", back_populates="positions")
    trades = relationship("HLCopyTrade", back_populates="position")


class HLCopyTrade(Base):
    __tablename__ = "hl_copy_trades"
    
    id = Column(Integer, primary_key=True, index=True)
    config_id = Column(Integer, ForeignKey("hl_copy_configs.id"), nullable=False)
    position_id = Column(Integer, ForeignKey("hl_copy_positions.id"), nullable=True, index=True)
    
    source_wallet = Column(String(42), nullable=False)
    source_order_id = Column(String(100))
    source_tid = Column(String(100), unique=True, index=True)
    kol_name = Column(String(100))
    
    binance_order_id = Column(String(50), index=True)
    symbol = Column(String(20), nullable=False)
    side = Column(String(10), nullable=False)
    size = Column(Float, nullable=False)
    price = Column(Float)
    leverage = Column(Float, default=1.0)
    margin_type = Column(String(20), default="CROSSED")
    position_side = Column(String(10))
    
    order_type = Column(String(20), default="Market")
    trade_type = Column(String(20), default="open")
    reduce_only = Column(Boolean, default=False)
    trigger_condition = Column(String(50))
    tp_sl = Column(String(50))
    is_twap = Column(Boolean, default=False)
    
    original_size = Column(Float)
    executed_quantity = Column(Float, default=0.0)
    order_value = Column(Float, default=0.0)
    
    status = Column(String(20), default="pending", index=True)
    executed_at = Column(DateTime(timezone=True))
    closed_at = Column(DateTime(timezone=True))
    
    position_value = Column(Float, default=0.0)
    mark_price = Column(Float)
    liq_price = Column(Float)
    margin = Column(Float, default=0.0)
    unrealized_pnl = Column(Float, default=0.0)
    
    entry_price = Column(Float)
    exit_price = Column(Float)
    pnl = Column(Float, default=0.0)
    fee = Column(Float, default=0.0)
    
    total_volume = Column(Float, default=0.0)
    max_position = Column(Float, default=0.0)
    holding_time = Column(String(50))
    trade_count = Column(Integer, default=0)
    
    error_message = Column(Text)
    error_code = Column(String(50))
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    
    config = relationship("HLCopyConfig", back_populates="trades")
    position = relationship("HLCopyPosition", back_populates="trades")


class BinanceKolAccount(Base):
    """币安 KOL 账户（公司内部小号）

    用于存储公司内部币安小号的 API Key，系统会监控这些账户的实时交易数据。
    通过 kol_account_id 绑定到 BinancePortfolioData (KOL展示数据)。
    """
    __tablename__ = "binance_kol_accounts"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, default=0)  # 0 表示系统内部账号

    name = Column(String(100), nullable=False)  # 账户名称（如 "小号-001"）
    api_key = Column(String(255), nullable=False)  # 加密存储的 API Key
    api_secret = Column(String(255), nullable=False)  # 加密存储的 API Secret（用于查询持仓）

    # 绑定关系：一对一
    kol_account_id = Column(String(50), nullable=True, index=True)  # 绑定的 portfolio_id

    is_testnet = Column(Boolean, default=False)  # 是否使用测试网
    is_active = Column(Boolean, default=True)  # 是否启用监控
    monitor_status = Column(String(20), default="stopped")  # stopped/running/error

    last_event_time = Column(DateTime(timezone=True))  # 最后收到事件的时间
    error_message = Column(Text)  # 错误信息

    # 错误处理相关字段
    consecutive_errors = Column(Integer, default=0)  # 连续错误次数
    max_retry_count = Column(Integer, default=10)    # 最大重试次数（达到后停止监控）
    last_error_at = Column(DateTime(timezone=True))  # 最后错误时间
    last_error_type = Column(String(50))             # 最后错误类型
    last_error_count = Column(Integer, default=0)   # 最后错误计数

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())


class KolApplication(Base):
    """KOL 申请审核表

    用于管理用户申请 KOL 认证的审核流程。
    支持多平台（如 binance、hyperliquid），同一用户同一平台只能申请一次。
    """
    __tablename__ = "kol_applications"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)

    platform = Column(String(20), nullable=False, index=True)  # binance, hyperliquid, etc.
    remark = Column(Text)  # 申请理由

    status = Column(String(20), default="pending")  # pending/approved/rejected
    reviewed_by = Column(Integer)  # 审核人 ID
    reviewed_at = Column(DateTime(timezone=True))  # 审核时间
    review_remark = Column(Text)  # 审核备注

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # 同一用户同一平台只能申请一次
    __table_args__ = (
        UniqueConstraint('user_id', 'platform', name='uix_kol_user_platform'),
    )


class GateKolAccount(Base):
    """Gate KOL 账户（公司内部小号）

    用于存储公司内部 Gate 小号的 API Key，系统会监控这些账户的实时交易数据。
    通过 kol_account_id 绑定到 GatePortfolioData (KOL展示数据)。
    """
    __tablename__ = "gate_kol_accounts"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, default=0)  # 0 表示系统内部账号

    name = Column(String(100), nullable=False)  # 账户名称（如 "小号-001"）
    api_key = Column(String(255), nullable=False)  # 加密存储的 API Key
    api_secret = Column(String(255), nullable=False)  # 加密存储的 API Secret（用于签名认证）

    # 绑定关系：一对一
    kol_account_id = Column(String(50), nullable=True, index=True)  # 绑定的 leader_id

    is_testnet = Column(Boolean, default=False)  # 是否使用测试网
    is_active = Column(Boolean, default=True)  # 是否启用监控
    monitor_status = Column(String(20), default="stopped")  # stopped/running/error

    last_event_time = Column(DateTime(timezone=True))  # 最后收到事件的时间
    error_message = Column(Text)  # 错误信息

    # 错误处理相关字段
    consecutive_errors = Column(Integer, default=0)  # 连续错误次数
    max_retry_count = Column(Integer, default=10)    # 最大重试次数（达到后停止监控）
    last_error_at = Column(DateTime(timezone=True))  # 最后错误时间
    last_error_type = Column(String(50))             # 最后错误类型
    last_error_count = Column(Integer, default=0)   # 最后错误计数

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())


class GatePortfolioData(Base):
    """Gate 跟单 Portfolio 数据（仅展示，爬取数据）

    说明：
    - 此模型用于存储从 Gate 官网爬取的公开 Portfolio 数据
    - 仅用于展示和对比，不涉及用户账户关联
    - 每个 leader_id 只保留一条记录，每日全量覆盖
    """
    __tablename__ = "gate_portfolio_data"

    id = Column(Integer, primary_key=True, index=True)
    portfolio_id = Column(String(100), unique=True, nullable=False, index=True)

    # 基础信息
    nickname = Column(String(100))  # 昵称
    avatar_url = Column(String(500))  # 头像
    intro = Column(Text)  # 简介
    aum = Column(Float)  # 管理资产
    followers = Column(Integer)  # 当前跟单人数
    max_copy = Column(Integer)  # 最大跟单人数
    api_key_tag = Column(String(50))  # API标签
    badge_name = Column(String(50))  # 交易风格 (long-line|high-frequence|radical)
    badge_copier_count = Column(Integer)  # 徽章跟单人数
    portfolio_type = Column(String(20))  # 组合类型
    chart_items = Column(JSON)  # 列表页图表数据

    # 按周期的JSON数据 (key: 7d/30d/90d)
    roi_data = Column(JSON)  # 收益率 {"7d": 100, "30d": 200, "90d": 300}
    pnl_data = Column(JSON)  # 累计盈亏
    mdd_data = Column(JSON)  # 最大回撤
    copier_pnl_data = Column(JSON)  # 跟单人盈亏
    win_rate_data = Column(JSON)  # 胜率

    # 完整原始数据（保存爬取的全部字段）
    detail_raw = Column(JSON)  # 详情页原始数据（完整保留）

    # 图表数据 (统一存储，key: timeRange)
    roi_charts = Column(JSON)  # 收益率曲线
    pnl_charts = Column(JSON)  # 盈亏曲线
    coin_performance = Column(JSON)  # 资产偏好

    # 项目表现 (合并为一个字段)
    performance = Column(JSON)  # {"7D": {...}, "30D": {...}, "90D": {...}, "180D": {...}}

    # 历史记录
    position_history = Column(JSON)  # 仓位历史
    order_history = Column(JSON)  # 最新操作
    transfer_history = Column(JSON)  # 转账记录
    copy_traders = Column(JSON)  # 跟单者

    # 详情页额外字段（从 trader/detail 接口获取）
    total_copy_count = Column(Integer)  # 历史总跟单人数 (total_follow_num)
    start_time = Column(DateTime(timezone=True))  # 开始时间 (config.create_time)
    sharp_ratio = Column(Float)  # 夏普比率 (profit.sharp_ratio)
    trade_num = Column(Integer)  # 交易次数 (profit.trade_num)
    win_num = Column(Integer)  # 盈利次数 (profit.win_num)
    loss_num = Column(Integer)  # 亏损次数 (profit.loss_num)
    max_drawdown = Column(Float)  # 最大回撤 (profit.max_drawdown)
    profit_sharing_rate = Column(Float)  # 跟单费率 (config.follow_fee_rate)
    duration_days = Column(Integer)  # 交易天数 (profit.duration_day)
    min_follow_amount = Column(Float)  # 最小跟单金额
    max_follow_amount = Column(Float)  # 最大跟单金额
    status = Column(String(20))  # 状态 (config.status)
    level = Column(Integer)  # 等级 (config.level)

    # 元数据
    is_active = Column(Boolean, default=True)
    last_scraped_at = Column(DateTime(timezone=True), server_default=func.now())
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    __table_args__ = (
        Index('idx_gate_kols_active', 'is_active'),
    )


class BinancePortfolioData(Base):
    """币安跟单 Portfolio 数据（仅展示，爬取数据）

    说明：
    - 此模型用于存储从币安官网爬取的公开 Portfolio 数据
    - 仅用于展示和对比，不涉及用户账户关联
    - 每个 portfolioId 只保留一条记录，每日全量覆盖
    """
    __tablename__ = "binance_portfolio_data"

    id = Column(Integer, primary_key=True, index=True)
    portfolio_id = Column(String(100), unique=True, nullable=False, index=True)

    # 基础信息
    nickname = Column(String(100))  # 昵称
    avatar_url = Column(String(500))  # 头像
    intro = Column(Text)  # 简介
    aum = Column(Float)  # 管理资产
    followers = Column(Integer)  # 当前跟单人数
    max_copy = Column(Integer)  # 最大跟单人数
    api_key_tag = Column(String(50))  # API标签
    badge_name = Column(String(50))  # 徽章名称
    badge_copier_count = Column(Integer)  # 徽章跟单人数
    portfolio_type = Column(String(20))  # 组合类型
    chart_items = Column(JSON)  # 列表页图表数据

    # 按周期的JSON数据 (key: 7d/30d/90d)
    roi_data = Column(JSON)  # 收益率 {"7d": 100, "30d": 200, "90d": 300}
    pnl_data = Column(JSON)  # 累计盈亏
    mdd_data = Column(JSON)  # 最大回撤
    copier_pnl_data = Column(JSON)  # 跟单人盈亏
    win_rate_data = Column(JSON)  # 胜率

    # 完整原始数据（保存爬取的全部字段）
    detail_raw = Column(JSON)  # 详情页原始数据（完整保留）

    # 图表数据 (统一存储，key: timeRange)
    roi_charts = Column(JSON)  # 收益率曲线
    pnl_charts = Column(JSON)  # 盈亏曲线
    coin_performance = Column(JSON)  # 资产偏好

    # 项目表现 (合并为一个字段)
    performance = Column(JSON)  # {"7D": {...}, "30D": {...}, "90D": {...}, "180D": {...}}

    # 历史记录
    position_history = Column(JSON)  # 仓位历史
    order_history = Column(JSON)  # 最新操作
    transfer_history = Column(JSON)  # 转账记录
    copy_traders = Column(JSON)  # 跟单者

    # 详情页额外字段（从 lead-portfolio/detail 接口获取）
    total_copy_count = Column(Integer)  # 历史总跟单人数 (totalCopyCount)
    start_time = Column(DateTime(timezone=True))  # 开始时间 (startTime)
    sharp_ratio = Column(Float)  # 夏普比率 (sharpRatio)
    margin_balance = Column(Float)  # 保证金余额 (marginBalance)
    profit_sharing_rate = Column(Float)  # 分成比例 (profitSharingRate)
    rebate_fee = Column(Float)  # 返佣金额 (rebateFee)
    favorite_count = Column(Integer)  # 收藏数 (favoriteCount)
    close_lead_count = Column(Integer)  # 平仓次数 (closeLeadCount)
    min_follow_amount = Column(Float)  # 最小跟单金额

    # 元数据
    is_active = Column(Boolean, default=True)
    last_scraped_at = Column(DateTime(timezone=True), server_default=func.now())
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    __table_args__ = (
        Index('idx_binance_kols_active', 'is_active'),
    )


class HLFundingTrade(Base):
    """Hyperliquid 资金钱包链上操作记录

    记录 bridge_usdc / set_referrer / approve_agent / approve_builder_fee / withdraw 等链上交易。
    """
    __tablename__ = "hl_funding_trades"
    __table_args__ = (
        Index("idx_hl_funding_trades_wallet_id", "wallet_id"),
        Index("idx_hl_funding_trades_user_id", "user_id"),
        Index("idx_hl_funding_trades_action_type", "action_type"),
        Index("idx_hl_funding_trades_created_at", "created_at"),
        Index("idx_hl_funding_trades_tx_hash", "tx_hash"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    wallet_id: Mapped[int] = mapped_column(Integer, ForeignKey("hl_user_wallets.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("hl_users.id", ondelete="CASCADE"), nullable=False)
    wallet_address: Mapped[str] = mapped_column(String(100), nullable=False, index=True)

    # 操作类型: bridge_usdc / set_referrer / approve_agent / approve_builder_fee / withdraw
    action_type: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    amount: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)          # USDC 金额
    destination: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)    # 提现目标地址
    tx_hash: Mapped[Optional[str]] = mapped_column(String(100), unique=True, nullable=True)  # 链上 tx hash
    nonce: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)           # Hyperliquid nonce
    status: Mapped[str] = mapped_column(String(20), default="confirmed", nullable=False)
    raw_payload: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)           # 完整 receipt

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CoiniftOperationLog(Base):
    """Coinift 操作日志 - 记录用户操作 banker 和 war-room 接口的历史

    用于：
    - 用户查看自己的操作历史
    - 按操作类型筛选
    """
    __tablename__ = "coinift_operation_logs"

    id = Column(Integer, primary_key=True, index=True)

    # 用户信息
    user_id = Column(Integer, nullable=False, index=True)  # HLUser ID

    # 操作信息
    operation_type = Column(String(50), nullable=False, index=True)  # 操作类型: banker, war_room
    coin_symbol = Column(String(20), nullable=False)  # 币种: BTC, ETH 等

    # 请求参数
    request_params = Column(JSON)  # 请求参数

    # 操作结果
    result_status = Column(String(20), nullable=False)  # 结果状态: success, failed, error
    result_message = Column(Text, nullable=True)  # 结果消息/错误信息
    result_data = Column(JSON, nullable=True)  # 结果数据（可选，保存关键信息）

    # 元数据
    ip_address = Column(String(50), nullable=True)  # IP 地址
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index('idx_coinift_logs_user_type', 'user_id', 'operation_type'),
        Index('idx_coinift_logs_created', 'created_at'),
    )
