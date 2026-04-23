"""Kelly onboarding persistence models."""

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.core.database import Base
from app.kelly.enums import (
    KellyExecutionAuthStatus,
    KellyFundingStatus,
    KellyPolymarketEnableStatus,
    KellyTradeReadyStatus,
    KellyWalletStatus,
)


class KellyWalletBinding(Base):
    __tablename__ = "kelly_wallet_bindings"
    __table_args__ = (
        CheckConstraint("domain = 'kelly'", name="ck_kelly_wallet_bindings_domain"),
        CheckConstraint(
            "purpose = 'polymarket_trading'",
            name="ck_kelly_wallet_bindings_purpose",
        ),
        CheckConstraint(
            "wallet_provider = 'privy'",
            name="ck_kelly_wallet_bindings_wallet_provider",
        ),
        CheckConstraint(
            "wallet_kind = 'embedded_evm'",
            name="ck_kelly_wallet_bindings_wallet_kind",
        ),
        Index("idx_kelly_wallet_bindings_user_id", "user_id"),
        Index("uq_kelly_wallet_bindings_privy_wallet_id", "privy_wallet_id", unique=True),
        Index(
            "uq_kelly_wallet_binding_active",
            "user_id",
            "domain",
            "purpose",
            unique=True,
            postgresql_where=text("is_active = true"),
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("hl_users.id", ondelete="CASCADE"), nullable=False)
    domain = Column(String(50), nullable=False, default="kelly", server_default="kelly")
    purpose = Column(
        String(100),
        nullable=False,
        default="polymarket_trading",
        server_default="polymarket_trading",
    )
    wallet_provider = Column(String(50), nullable=False, default="privy", server_default="privy")
    wallet_kind = Column(
        String(50),
        nullable=False,
        default="embedded_evm",
        server_default="embedded_evm",
    )
    privy_wallet_id = Column(String(100), nullable=False)
    wallet_address = Column(String(100), nullable=False)
    chain_id = Column(Integer, nullable=False)
    wallet_status = Column(
        String(50),
        nullable=False,
        default=KellyWalletStatus.WALLET_MISSING.value,
    )
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    polymarket_account = relationship(
        "KellyPolymarketAccount",
        back_populates="wallet_binding",
        uselist=False,
        cascade="all, delete-orphan",
    )
    onboarding_events = relationship(
        "KellyOnboardingEvent",
        back_populates="wallet_binding",
        cascade="all, delete-orphan",
    )


class KellyPolymarketAccount(Base):
    __tablename__ = "kelly_polymarket_accounts"
    __table_args__ = (
        Index("idx_kelly_polymarket_accounts_user_id", "user_id"),
        Index("uq_kelly_polymarket_accounts_binding_id", "kelly_wallet_binding_id", unique=True),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("hl_users.id", ondelete="CASCADE"), nullable=False)
    kelly_wallet_binding_id = Column(
        Integer,
        ForeignKey("kelly_wallet_bindings.id", ondelete="CASCADE"),
        nullable=False,
    )
    privy_wallet_id = Column(String(100), nullable=False)
    privy_wallet_address = Column(String(100), nullable=False)
    polymarket_signer_address = Column(String(100))
    polymarket_funder_address = Column(String(100))
    signature_type = Column(Integer, nullable=False, default=2)
    enabled_status = Column(
        String(50),
        nullable=False,
        default=KellyPolymarketEnableStatus.NOT_ENABLED.value,
    )
    funding_status = Column(
        String(50),
        nullable=False,
        default=KellyFundingStatus.AWAITING_DEPOSIT.value,
    )
    trade_ready_status = Column(
        String(50),
        nullable=False,
        default=KellyTradeReadyStatus.NOT_READY.value,
    )
    execution_auth_status = Column(
        String(50),
        nullable=False,
        default=KellyExecutionAuthStatus.NOT_AUTHORIZED.value,
    )
    deposit_entry_type = Column(String(50))
    deposit_intent_snapshot = Column(JSON)
    supported_assets_snapshot = Column(JSON)
    deposit_intent_generated_at = Column(DateTime(timezone=True))
    deposit_last_checked_at = Column(DateTime(timezone=True))
    deposit_detected_at = Column(DateTime(timezone=True))
    collateral_symbol = Column(String(20))
    collateral_ready_amount = Column(Numeric(20, 8))
    clob_api_key = Column(Text)
    clob_api_secret = Column(Text)
    clob_api_passphrase = Column(Text)
    clob_api_derived_at = Column(DateTime(timezone=True))
    clob_api_last_verified_at = Column(DateTime(timezone=True))
    authorization_scope = Column(JSON)
    authorization_expire_at = Column(DateTime(timezone=True))
    last_error_code = Column(String(50))
    last_error_message = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    wallet_binding = relationship("KellyWalletBinding", back_populates="polymarket_account")
    onboarding_events = relationship(
        "KellyOnboardingEvent",
        back_populates="polymarket_account",
        cascade="all, delete-orphan",
    )


class KellyOnboardingEvent(Base):
    __tablename__ = "kelly_onboarding_events"
    __table_args__ = (
        Index("idx_kelly_onboarding_events_user_id", "user_id"),
        Index("uq_kelly_onboarding_events_idempotency_key", "idempotency_key", unique=True),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("hl_users.id", ondelete="CASCADE"), nullable=False)
    kelly_wallet_binding_id = Column(
        Integer,
        ForeignKey("kelly_wallet_bindings.id", ondelete="CASCADE"),
        nullable=False,
    )
    polymarket_account_id = Column(
        Integer,
        ForeignKey("kelly_polymarket_accounts.id", ondelete="CASCADE"),
        nullable=True,
    )
    event_type = Column(String(100), nullable=False)
    event_status = Column(String(50), nullable=False)
    idempotency_key = Column(String(255), nullable=False)
    payload = Column(JSON)
    error_code = Column(String(50))
    error_message = Column(Text)
    occurred_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    wallet_binding = relationship("KellyWalletBinding", back_populates="onboarding_events")
    polymarket_account = relationship("KellyPolymarketAccount", back_populates="onboarding_events")


class KellyUserSettings(Base):
    __tablename__ = "kelly_user_settings"
    __table_args__ = (
        Index("uq_kelly_user_settings_user_id", "user_id", unique=True),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("hl_users.id", ondelete="CASCADE"), nullable=False)
    language = Column(String(20), nullable=False, default="en")
    theme = Column(String(20), nullable=False, default="dark")
    slippage_tolerance = Column(String(20), nullable=False, default="medium")
    amount_per_transaction = Column(Numeric(10, 4), nullable=False, default=10)
    minimum_limit_usdc = Column(Numeric(20, 8), nullable=False, default=1000)
    slippage_value = Column(Numeric(10, 4), nullable=False, default=0.5)
    daily_trade_limit_usdc = Column(Numeric(20, 8), nullable=False, default=5000)
    max_drawdown_percent = Column(Numeric(10, 4), nullable=False, default=10)
    global_kill_switch = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())


class KellyTelegramBinding(Base):
    __tablename__ = "kelly_telegram_bindings"
    __table_args__ = (
        Index("uq_kelly_telegram_bindings_user_id", "user_id", unique=True),
        Index("uq_kelly_telegram_bindings_chat_id", "telegram_chat_id", unique=True),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("hl_users.id", ondelete="CASCADE"), nullable=False)
    telegram_chat_id = Column(String(100), nullable=False)
    telegram_user_id = Column(String(100))
    telegram_username = Column(String(100))
    binding_status = Column(String(50), nullable=False, default="bound")
    bound_at = Column(DateTime(timezone=True), server_default=func.now())
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())


class KellyTelegramBindToken(Base):
    __tablename__ = "kelly_telegram_bind_tokens"
    __table_args__ = (
        Index("uq_kelly_telegram_bind_tokens_token", "bind_token", unique=True),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("hl_users.id", ondelete="CASCADE"), nullable=False)
    bind_token = Column(String(255), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    used_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class KellyNotificationPreference(Base):
    __tablename__ = "kelly_notification_preferences"
    __table_args__ = (
        Index("uq_kelly_notification_preferences_user_id", "user_id", unique=True),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("hl_users.id", ondelete="CASCADE"), nullable=False)
    trade_alerts = Column(Boolean, nullable=False, default=True)
    risk_alerts = Column(Boolean, nullable=False, default=True)
    market_updates = Column(Boolean, nullable=False, default=False)
    session_summaries = Column(Boolean, nullable=False, default=False)
    quiet_hours_from = Column(String(5), nullable=False, default="22:00")
    quiet_hours_to = Column(String(5), nullable=False, default="08:00")
    rate_limit = Column(String(20), nullable=False, default="5/min")
    notify_deposit = Column(Boolean, nullable=False, default=True)
    notify_trade_ready = Column(Boolean, nullable=False, default=True)
    notify_order_placed = Column(Boolean, nullable=False, default=True)
    notify_trade_matched = Column(Boolean, nullable=False, default=True)
    notify_order_canceled = Column(Boolean, nullable=False, default=True)
    notify_withdraw = Column(Boolean, nullable=False, default=True)
    notify_errors = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
