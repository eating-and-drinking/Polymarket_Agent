"""用户订单和成交事件数据模型"""

from pydantic import BaseModel


def map_hl_side(side: str) -> str:
    """映射 Hyperliquid side: 'B' → 'Buy', 'A' → 'Sell'"""
    return "Buy" if side == "B" else "Sell"


class OrderUpdateEvent(BaseModel):
    """订单状态更新事件（发布到 Redis）"""

    type: str = "order_update"
    wallet: str  # 钱包地址
    oid: int  # Hyperliquid 订单 ID
    coin: str  # 币种 如 "ETH"
    side: str  # "Buy" / "Sell" (已映射)
    limit_px: str  # 委托价格
    sz: str  # 剩余未成交数量
    orig_sz: str  # 原始数量
    status: str  # open / filled / canceled / marginCanceled / triggered / rejected
    status_timestamp: int  # 状态变更时间戳(ms)


class UserFillEvent(BaseModel):
    """用户���交事件（发布到 Redis）"""

    type: str = "user_fill"
    wallet: str  # 钱包地���
    tid: int  # 成交 ID
    oid: int  # 关联订单 ID
    coin: str  # 币种
    px: str  # 成交价格
    sz: str  # 成交数量
    side: str  # "Buy" / "Sell" (已映射)
    time: int  # 成交时间(ms)
    dir: str  # "Open Long" / "Close Long" / "Open Short" / "Close Short"
    closed_pnl: str  # 平仓盈亏
    hash: str  # 交易哈希
    fee: str  # 手续费
