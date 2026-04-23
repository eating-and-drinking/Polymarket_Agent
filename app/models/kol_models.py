"""
统一的小号账户模型

用于存储所有平台的小号 API Key，系统会监控这些账户的实时交易数据。
"""
from sqlalchemy import Column, Integer, String, Boolean, Text, DateTime, JSON, ForeignKey
from sqlalchemy.sql import func
from app.core.database import Base


class KolAccount(Base):
    """统一的小号账户表

    用于存储所有平台的小号 API Key，系统会监控这些账户的实时交易数据。
    """
    __tablename__ = "kol_accounts"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, default=0)

    # 平台标识
    platform = Column(String(20), nullable=False, index=True)  # binance, gate, okx, bybit...

    # 账户信息
    name = Column(String(100), nullable=False)  # 账户名称

    # 加密凭证
    api_key = Column(String(255), nullable=False)  # 加密存储的 API Key
    api_secret = Column(String(255), nullable=False)  # 加密存储的 API Secret

    # 通用配置
    is_testnet = Column(Boolean, default=False)
    is_active = Column(Boolean, default=True)
    monitor_status = Column(String(20), default="stopped")  # stopped/running/error

    # 绑定关系
    bind_portfolio_id = Column(String(50), nullable=True, index=True)  # 绑定的展示数据ID

    # 平台特定配置 (JSON)
    platform_config = Column(JSON, default={})
    # 例: binance: {"account_type": "futures"}

    # 监控状态
    last_event_time = Column(DateTime(timezone=True))
    error_message = Column(Text)

    # 错误处理
    consecutive_errors = Column(Integer, default=0)
    max_retry_count = Column(Integer, default=10)
    last_error_at = Column(DateTime(timezone=True))
    last_error_type = Column(String(50))
    last_error_count = Column(Integer, default=0)

    # 时间戳
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
