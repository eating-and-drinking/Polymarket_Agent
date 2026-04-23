from sqlalchemy import Column, Integer, String, DateTime, JSON, Text
from sqlalchemy.sql import func
from app.core.database import Base
from enum import Enum

class AuditAction(str, Enum):
    LOGIN = "login"
    LOGOUT = "logout"
    CREATE_ORDER = "create_order"
    CANCEL_ORDER = "cancel_order"
    CREATE_ACCOUNT = "create_account"
    UPDATE_ACCOUNT = "update_account"
    DELETE_ACCOUNT = "delete_account"
    ACTIVATE_ACCOUNT = "activate_account"
    CHECK_BALANCE = "check_balance"
    VIEW_SENSITIVE_DATA = "view_sensitive_data"
    SYSTEM_CONFIG_UPDATE = "system_config_update"

class AuditLog(Base):
    __tablename__ = "audit_logs"
    
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, nullable=True)
    username = Column(String(50))
    action = Column(String(50), nullable=False, index=True)
    resource_type = Column(String(50))
    resource_id = Column(String(100))
    ip_address = Column(String(50))
    user_agent = Column(String(255))
    details = Column(JSON)
    status = Column(String(20), default="success")
    error_message = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)


