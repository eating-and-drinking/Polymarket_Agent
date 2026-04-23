import re
from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class UserBase(BaseModel):
    username: str
    email: EmailStr


class UserCreate(UserBase):
    password: str

    @field_validator("username")
    @classmethod
    def validate_username(cls, v):
        if not v or not isinstance(v, str):
            raise ValueError("用户名不能为空")
        if len(v) < 1 or len(v) > 10:
            raise ValueError("用户名长度必须在 1 到 10 个字符之间")
        return v

    @field_validator("email")
    @classmethod
    def validate_email(cls, v):
        if not v or not isinstance(v, str):
            raise ValueError("邮箱不能为空")
        email_pattern = r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$"
        if not re.match(email_pattern, v):
            raise ValueError("邮箱格式不正确")
        return v.lower()


class UserUpdate(BaseModel):
    username: Optional[str] = None
    password: Optional[str] = None
    is_active: Optional[bool] = None


class User(UserBase):
    id: int
    is_active: bool
    is_admin: bool
    created_at: datetime
    updated_at: Optional[datetime] = None
    last_login: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class TradingAccountBase(BaseModel):
    account_name: str
    api_key: str
    secret_key: str
    is_testnet: bool = False


class TradingAccountCreate(TradingAccountBase):
    team_leader_id: Optional[int] = None
    client_encrypted: Optional[bool] = False


class TradingAccountUpdate(BaseModel):
    account_name: Optional[str] = None
    api_key: Optional[str] = None
    secret_key: Optional[str] = None
    is_testnet: Optional[bool] = None
    is_active: Optional[bool] = None
    team_leader_id: Optional[int] = None


class TradingAccountActivate(BaseModel):
    card_type: str


class TradingAccount(TradingAccountBase):
    id: int
    user_id: int
    team_leader_id: Optional[int] = None
    is_active: bool
    card_type: Optional[str] = None
    expire_at: Optional[datetime] = None
    balance_usdt: float
    balance_insufficient: bool
    created_at: datetime
    updated_at: Optional[datetime] = None
    last_balance_check: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class TradingSymbolBase(BaseModel):
    symbol: str
    base_asset: str
    quote_asset: str


class TradingSymbolCreate(TradingSymbolBase):
    pass


class TradingSymbolUpdate(BaseModel):
    symbol: Optional[str] = None
    base_asset: Optional[str] = None
    quote_asset: Optional[str] = None
    is_active: Optional[bool] = None
    min_qty: Optional[float] = None
    max_qty: Optional[float] = None
    step_size: Optional[float] = None
    min_price: Optional[float] = None
    max_price: Optional[float] = None
    tick_size: Optional[float] = None


class TradingSymbol(TradingSymbolBase):
    id: int
    is_active: bool
    min_qty: Optional[float] = None
    max_qty: Optional[float] = None
    step_size: Optional[float] = None
    min_price: Optional[float] = None
    max_price: Optional[float] = None
    tick_size: Optional[float] = None
    created_at: datetime
    updated_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class OrderBase(BaseModel):
    symbol: str
    side: str
    order_type: str
    quantity: float
    price: Optional[float] = None
    stop_price: Optional[float] = None
    time_in_force: str = "GTC"


class OrderCreate(OrderBase):
    account_ids: List[int]
    quantity_unit: Optional[str] = "coin"
    usdt_mode: Optional[str] = "margin"
    leverage: Optional[int] = 20
    margin_type: Optional[str] = "CROSSED"
    position_side: Optional[str] = None


class OrderUpdate(BaseModel):
    status: Optional[str] = None
    filled_qty: Optional[float] = None
    avg_price: Optional[float] = None
    commission: Optional[float] = None
    commission_asset: Optional[str] = None
    executed_at: Optional[datetime] = None


class Order(OrderBase):
    id: int
    order_id: str
    batch_order_id: Optional[str] = None
    binance_order_id: Optional[str] = None
    account_id: int
    status: str
    filled_qty: float
    avg_price: Optional[float] = None
    commission: float
    commission_asset: Optional[str] = None
    leverage: Optional[int] = 20
    margin_type: Optional[str] = "CROSSED"
    original_order_id: Optional[int] = None
    realized_pnl: Optional[float] = None
    created_at: datetime
    updated_at: Optional[datetime] = None
    executed_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class PriceData(BaseModel):
    symbol: str
    price: float
    volume: Optional[float] = None
    timestamp: datetime


class Token(BaseModel):
    access_token: str
    token_type: str


class TokenData(BaseModel):
    username: Optional[str] = None


class LoginRequest(BaseModel):
    username: str
    password: str


class MessageResponse(BaseModel):
    message: str
    success: bool = True


class ErrorResponse(BaseModel):
    error: str
    detail: Optional[str] = None


class ClosePositionResult(BaseModel):
    account_id: int
    account_name: str
    symbol: str
    status: str
    error: Optional[str] = None
    message: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


# ==================== 市场相关 Schema ====================


class UserFavoritesBase(BaseModel):
    """用户自选基础模型"""

    type: str  # 'futures' 或 'spot'
    symbols: list[dict]  # [{symbol: "BTCUSDT", platform: "binance"}]

    @field_validator("type")
    @classmethod
    def validate_type(cls, v):
        if v not in ["futures", "spot"]:
            raise ValueError("type 必须是 futures 或 spot")
        return v

    @field_validator("symbols")
    @classmethod
    def validate_symbols(cls, v):
        if not isinstance(v, list):
            raise ValueError("symbols 必须是数组")
        # 验证每个元素
        for item in v:
            if not isinstance(item, dict):
                raise ValueError("symbols 每个元素必须是对象")
            if "symbol" not in item:
                raise ValueError("每个元素必须包含 symbol 字段")
            # platform 默认为 binance
            if "platform" not in item:
                item["platform"] = "binance"
        return v


class UserFavoritesCreate(UserFavoritesBase):
    """创建用户自选请求"""

    pass


class UserFavoritesResponse(UserFavoritesBase):
    """用户自选响应"""

    hl_user_id: int
    symbols: list[dict]  # [{symbol: "BTCUSDT", platform: "binance"}]

    model_config = ConfigDict(from_attributes=True)


class PositionData(BaseModel):
    """单个持仓数据（市场页简化版）"""

    model_config = {"extra": "allow"}

    symbol: str
    positionAmt: float
    entryPrice: float
    markPrice: float
    unRealizedProfit: float
    liquidationPrice: float
    leverage: int
    side: str  # 'LONG' 或 'SHORT'
    marginType: str  # 'ISOLATED' 或 'CROSSED'
    kline_24h: list[float] = Field(default_factory=list)  # 24小时K线收盘价数组


# ==================== 币安跟单 KOL Schema ====================


class BinanceKolBase(BaseModel):
    """币安 KOL 基础信息"""

    portfolio_id: str
    nickname: Optional[str] = None
    avatar_url: Optional[str] = None
    intro: Optional[str] = None
    aum: Optional[float] = None
    aum_change_24h: Optional[float] = None
    roi_7d: Optional[float] = None
    roi_30d: Optional[float] = None
    roi_90d: Optional[float] = None
    roi_total: Optional[float] = None
    win_rate: Optional[float] = None
    profit_factor: Optional[float] = None
    max_drawdown: Optional[float] = None
    daily_traders: Optional[int] = None
    total_traders: Optional[int] = None
    followers: Optional[int] = None
    total_followers: Optional[int] = None

    model_config = ConfigDict(from_attributes=True)


class BinanceKolListItem(BinanceKolBase):
    """交易员列表项"""

    pass


class TraderListResponse(BaseModel):
    """交易员列表响应"""

    total: int
    page: int
    page_size: int
    data: List[BinanceKolListItem]


class BinanceKolDetailResponse(BaseModel):
    """KOL 详情响应"""

    portfolio_id: str
    nickname: Optional[str] = None
    avatar_url: Optional[str] = None
    intro: Optional[str] = None
    aum: Optional[float] = None
    aum_change_24h: Optional[float] = None
    roi_7d: Optional[float] = None
    roi_30d: Optional[float] = None
    roi_90d: Optional[float] = None
    roi_total: Optional[float] = None
    win_rate: Optional[float] = None
    profit_factor: Optional[float] = None
    max_drawdown: Optional[float] = None
    daily_traders: Optional[int] = None
    total_traders: Optional[int] = None
    followers: Optional[int] = None
    total_followers: Optional[int] = None
    last_scraped_at: Optional[datetime] = None


class ChartDataResponse(BaseModel):
    """图表数据响应"""

    portfolio_id: str
    time_range: str
    data: dict


class PerformanceResponse(BaseModel):
    """项目表现响应"""

    portfolio_id: str
    time_range: str
    data: dict


class HistoryListResponse(BaseModel):
    """历史记录列表响应"""

    portfolio_id: str
    data: List[dict]


class TransferHistoryResponse(BaseModel):
    """转账记录响应"""

    portfolio_id: str
    data: List[dict]


class CopyTradersResponse(BaseModel):
    """跟单者列表响应"""

    portfolio_id: str
    data: List[dict]


# ========== 邀请相关 Schema ==========


class InviteCodeResponse(BaseModel):
    """邀请码响应"""

    user_id: int
    invite_code: str
    invite_link: str

    model_config = ConfigDict(from_attributes=True)


class InviteRegisterRequest(BaseModel):
    """注册时传递邀请码"""

    invite_code: Optional[str] = None


class InviteStatsResponse(BaseModel):
    """邀请统计数据"""

    total_invited: int  # 被邀请人数
    valid_invited: int  # 有效被邀请人（注册的用户）
    total_commission: float  # 累计获得提成
    pending_commission: float  # 待确认提成

    model_config = ConfigDict(from_attributes=True)


class InviteListItem(BaseModel):
    """被邀请人列表项"""

    id: int
    invited_id: int
    username: str
    email: str
    is_premium: bool
    invited_at: datetime

    model_config = ConfigDict(from_attributes=True)


class InviteListResponse(BaseModel):
    """被邀请人列表响应"""

    total: int
    items: List[InviteListItem]


class CommissionHistoryItem(BaseModel):
    """提成记录项"""

    id: int
    invited_id: int
    invited_username: str
    order_id: int
    order_amount: float
    commission_amount: float
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class CommissionHistoryResponse(BaseModel):
    """提成记录响应"""

    total: int
    items: List[CommissionHistoryItem]


class InviteConfigUpdate(BaseModel):
    """邀请配置更新"""

    commission_rate: Optional[float] = None
    is_enabled: Optional[bool] = None
    min_withdraw_amount: Optional[float] = None


class InviteConfigResponse(BaseModel):
    """邀请配置响应"""

    commission_rate: float
    is_enabled: bool
    min_withdraw_amount: float

    model_config = ConfigDict(from_attributes=True)


class InviteWithdrawRequest(BaseModel):
    """提现请求"""

    amount: float


class InviteWithdrawResponse(BaseModel):
    """提现响应"""

    success: bool
    message: str
    new_balance: Optional[float] = None


# ========== 安全确认验证码 Schema ==========


class SendCodeRequest(BaseModel):
    """发送安全确认验证码请求"""

    email: Optional[EmailStr] = Field(None, description="预留字段，当前安全确认流程默认使用当前登录邮箱")
    type: Optional[str] = Field(None, description="验证码类型: bind_api_key/bind_wallet")


class SendCodeResponse(BaseModel):
    """发送验证码响应"""

    success: bool
    message: str
