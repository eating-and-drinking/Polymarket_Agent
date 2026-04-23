"""Gate 交易事件解析器

将 Gate WebSocket 原始事件转换为统一的交易信号格式。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Optional

from app.utils.logger import setup_logger

logger = setup_logger(__name__)


class GateOrderType(str, Enum):
    """Gate 订单类型"""
    LIMIT = "limit"
    MARKET = "market"
    STOP = "stop"
    STOP_MARKET = "stop_market"
    TRAILING = "trailing"


class GateSide(str, Enum):
    """Gate 买卖方向"""
    BUY = "buy"
    SELL = "sell"


@dataclass
class GateRawTrade:
    """Gate 原始交易数据

    注意：Gate WebSocket API 的 futures.trades 频道不返回 order_id，
    官方文档中无此字段。此处保留为可选字段。
    """
    id: str
    time: int
    contract: str
    size: float
    price: float
    side: str
    user_id: str
    order_id: str = ""  # Gate API 不提供此字段
    fee: float = 0.0
    fee_currency: str = "USDT"
    text: str = ""  # 订单备注


@dataclass
class GateRawPosition:
    """Gate 原始持仓数据"""
    time: int
    contract: str
    size: float
    entry_price: float
    mark_price: float
    leverage: float
    pnl: float
    liq_price: float = 0.0
    margin_mode: str = "crossed"


class GateTradeParser:
    """Gate 交易事件解析器

    将 Gate WebSocket 事件转换为统一的交易信号格式，
    便于与跟单系统集成。
    """

    def __init__(self):
        # 合约名称映射（Gate 使用下划线，如 BTC_USDT）
        self._contract_map: dict = {}

    def parse_trade_to_kol_trade(
        self,
        trade: GateRawTrade,
        kol_account_id: int
    ) -> Optional[KolTrade]:
        """将 Gate 交易转换为 KolTrade

        Args:
            trade: Gate 原始交易数据
            kol_account_id: GateKolAccount 的数据库 ID

        Returns:
            KolTrade 对象，如果无法解析则返回 None
        """
        try:
            # 解析合约名称
            coin = self._parse_coin(trade.contract)
            if not coin:
                return None

            # 确定买卖方向 (B=买, A=卖)
            gate_side = trade.side.lower()
            is_buyer = gate_side == GateSide.BUY.value
            side = "B" if is_buyer else "A"

            # 计算交易金额
            size = abs(trade.size)
            price = trade.price
            value = size * price

                        # 生成唯一的 tid 和 hash
            # 使用 hash 从 order_id 生成唯一数字
            order_id_hash = abs(hash(trade.order_id) % (10 ** 10))
            tid = int(f"{order_id_hash}{trade.time}")
            hash_val = f"gate_{kol_account_id}_{trade.order_id}"

            # 延迟导入避免循环依赖
            from app.services.hyperliquid.copy_trade.models import KolTrade, TradeSource

            return KolTrade(
                wallet=f"gate_kol_{kol_account_id}",
                source=TradeSource.GATE.value,
                coin=coin,
                side=side,
                size=size,
                price=price,
                value=value,
                tid=tid,
                hash=hash_val,
                time=trade.time,
                is_buyer=is_buyer,
                # Gate 特有字段
                binance_order_id=trade.order_id,
                binance_account_id=kol_account_id
            )

        except Exception as e:
            logger.exception(f"解析 Gate 交易错误: {e}")
            return None

    def parse_position_to_snapshot(
        self,
        position: GateRawPosition,
        kol_id: int
    ) -> dict:
        """将 Gate 持仓转换为持仓快照

        Args:
            position: Gate 原始持仓数据
            kol_id: KOL ID

        Returns:
            持仓快照数据
        """
        symbol = self._parse_coin(position.contract)
        if not symbol:
            return {}

        is_long = position.size > 0
        is_short = position.size < 0

        # 延迟导入避免循环依赖
        from app.services.hyperliquid.copy_trade.models import TradeSource

        return {
            "source": TradeSource.GATE.value,
            "kol_id": kol_id,
            "symbol": symbol,
            "size": abs(position.size),
            "side": "long" if is_long else ("short" if is_short else "flat"),
            "entry_price": Decimal(str(position.entry_price)),
            "mark_price": Decimal(str(position.mark_price)),
            "leverage": Decimal(str(position.leverage)),
            "unrealized_pnl": Decimal(str(position.pnl)),
            "liq_price": Decimal(str(position.liq_price)),
            "margin_mode": position.margin_mode,
            "timestamp": datetime.fromtimestamp(position.time / 1000),
            "raw_data": {
                "gate_contract": position.contract,
                "gate_size": position.size
            }
        }

    def _parse_coin(self, contract: str) -> Optional[str]:
        """解析合约名称为币种

        Gate 格式: BTC_USDT -> BTC
        """
        if not contract:
            return None

        # 提取基础货币
        base = contract.split("_")[0] if "_" in contract else contract
        return base.upper()

    def normalize_symbol(self, contract: str) -> str:
        """标准化合约名称

        Args:
            contract: Gate 合约名称（如 BTC_USDT）

        Returns:
            标准化后的合约名称（如 BTCUSDT）
        """
        if "_" in contract:
            return contract.replace("_", "")
        return contract


# 单例
_gate_trade_parser: Optional[GateTradeParser] = None


def get_gate_trade_parser() -> GateTradeParser:
    """获取 GateTradeParser 单例"""
    global _gate_trade_parser
    if _gate_trade_parser is None:
        _gate_trade_parser = GateTradeParser()
    return _gate_trade_parser
