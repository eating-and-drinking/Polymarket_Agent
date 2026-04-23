from sqlalchemy import Column, Integer, String, Float, Boolean, DateTime, Text, JSON, ForeignKey
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.core.database import Base

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(10), nullable=False)
    email = Column(String(100), unique=True, index=True, nullable=False)
    hashed_password = Column(String(255), nullable=False)
    is_active = Column(Boolean, default=True)
    is_admin = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    last_login = Column(DateTime(timezone=True))

class TradingAccount(Base):
    __tablename__ = "trading_accounts"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, nullable=False)
    team_leader_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    account_name = Column(String(100), nullable=False)
    api_key = Column(String(255), nullable=False)
    secret_key = Column(String(255), nullable=False)
    is_testnet = Column(Boolean, default=False)
    is_active = Column(Boolean, default=False)
    # 绑定用户ID，用于绑定唯一性限制
    bound_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    
    user = relationship("User", foreign_keys=[user_id], primaryjoin="TradingAccount.user_id == User.id", lazy="joined")
    team_leader = relationship("User", foreign_keys=[team_leader_id], primaryjoin="TradingAccount.team_leader_id == User.id", lazy="joined")
    card_type = Column(String(20))
    expire_at = Column(DateTime(timezone=True))
    balance_usdt = Column(Float, default=0.0)
    balance_insufficient = Column(Boolean, default=False)
    current_leverage = Column(JSON, default=dict)
    current_margin_type = Column(JSON, default=dict)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    last_balance_check = Column(DateTime(timezone=True))

class TradingSymbol(Base):
    __tablename__ = "trading_symbols"
    
    id = Column(Integer, primary_key=True, index=True)
    symbol = Column(String(20), unique=True, index=True, nullable=False)
    base_asset = Column(String(10), nullable=False)
    quote_asset = Column(String(10), nullable=False)
    is_active = Column(Boolean, default=True)
    min_qty = Column(Float)
    max_qty = Column(Float)
    step_size = Column(Float)
    min_price = Column(Float)
    max_price = Column(Float)
    tick_size = Column(Float)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

class Order(Base):
    __tablename__ = "orders"
    
    id = Column(Integer, primary_key=True, index=True)
    order_id = Column(String(50), index=True, nullable=False)
    batch_order_id = Column(String(100), nullable=True, index=True)
    binance_order_id = Column(String(50), nullable=True, index=True)
    algo_id = Column(String(50), nullable=True, index=True)
    is_algo_order = Column(Boolean, default=False)
    account_id = Column(Integer, nullable=False)
    symbol = Column(String(20), nullable=False)
    side = Column(String(10), nullable=False)
    order_type = Column(String(20), nullable=False)
    quantity = Column(Float, nullable=False)
    price = Column(Float)
    stop_price = Column(Float)
    time_in_force = Column(String(10), default="GTC")
    status = Column(String(20), default="NEW")
    filled_qty = Column(Float, default=0.0)
    avg_price = Column(Float)
    commission = Column(Float, default=0.0)
    commission_asset = Column(String(10))
    leverage = Column(Integer, default=20)
    margin_type = Column(String(20), default="CROSSED")
    original_order_id = Column(Integer, nullable=True)
    is_close_order = Column(Boolean, default=False)
    realized_pnl = Column(Float, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    executed_at = Column(DateTime(timezone=True))
    
    account = relationship("TradingAccount", foreign_keys=[account_id], primaryjoin="Order.account_id == TradingAccount.id", lazy="select")

class SystemConfig(Base):
    __tablename__ = "system_config"

    id = Column(Integer, primary_key=True, index=True)
    config_key = Column(String(100), unique=True, index=True, nullable=False)
    config_value = Column(Text)
    config_type = Column(String(20), default="string")
    description = Column(String(255))
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
