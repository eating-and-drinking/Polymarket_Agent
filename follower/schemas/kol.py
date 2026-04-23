"""KOL Schemas (Pydantic 模型)"""

from typing import Optional
from pydantic import BaseModel


class KolAccount(BaseModel):
    """KOL 账号 (从 FastAPI API 响应解析)

    用于 Follower 存储 KOL 账户信息
    """

    id: int
    platform: str  # hyperliquid / binance
    api_key: Optional[str] = None
    api_secret: Optional[str] = None
    kol_address: Optional[str] = None  # hyperliquid 用钱包地址
    is_active: bool = True
    is_testnet: bool = False  # 是否测试网


class KolTradeEvent(BaseModel):
    """KOL 交易事件

    用于发布到 Redis 的交易信号

    字段说明:
    - platform: 交易来源平台 (hyperliquid / binance / gate)
    - kol_id: KOL 在 Binance/Gate 的平台 ID (Binance/Gate 用)
    - wallet: KOL 钱包地址 (Hyperliquid 用)
    - coin/side/sz/px: 交易所原始数据，保持 string 格式
    """

    type: str = "kol_trade"
    platform: str  # hyperliquid / binance / gate
    kol_id: Optional[int] = None  # Binance/Gate 用
    wallet: Optional[str] = None  # Hyperliquid 用
    coin: str
    side: str  # Buy / Sell (原始值)
    sz: str  # 成交数量 (原始 string)
    px: str  # 成交价格 (原始 string)
    value: str  # 成交金额 (string)
    tid: int  # 原始交易 ID
    hash: str  # 交易 hash
    time: int  # 交易时间戳 (毫秒)
