from sqlalchemy import Column, Integer, Float, Boolean, DateTime, ForeignKey, JSON, String
from sqlalchemy.sql import func
from app.core.database import Base


class AccountRiskConfig(Base):
    """账户风控配置"""
    __tablename__ = "account_risk_configs"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("hl_users.id"), nullable=False)
    sub_account_id = Column(Integer, nullable=True)  # 预留扩展

    initial_balance = Column(Float, nullable=True)
    total_take_profit = Column(Float, nullable=True)  # 百分比，如 10.0 = 10%
    total_stop_loss = Column(Float, nullable=True)    # 百分比，如 5.0 = 5%

    # 全局代币白名单/黑名单 (互斥，只能设置其中一个)
    # allowed_tokens: 白名单列表，设置后只跟单这些代币
    # blocked_tokens: 黑名单列表，设置后跳过这些代币
    allowed_tokens = Column(JSON, default=list)
    blocked_tokens = Column(JSON, default=list)

    stop_follow_on_sl = Column(Boolean, default=True)  # 触发总止损时取消所有跟单
    is_risk_paused = Column(Boolean, default=False)  # 因风控暂停
    last_triggered_at = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())


class RiskTriggerHistory(Base):
    """风控触发历史"""
    __tablename__ = "risk_trigger_history"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("hl_users.id"), nullable=False)
    trigger_type = Column(String(20))  # "total_tp" | "total_sl"
    pnl_percent = Column(Float)
    balance_before = Column(Float)
    balance_after = Column(Float)
    triggered_at = Column(DateTime(timezone=True), server_default=func.now())
    positions_closed = Column(JSON)  # 平仓的持仓列表
