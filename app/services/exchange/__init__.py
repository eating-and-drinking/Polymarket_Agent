"""交易所适配器模块

使用 CCXT 统一封装多交易所接口。
"""

from .base import ExchangeAdapter
from .binance_adapter import BinanceAdapter
from .hyperliquid_adapter import HyperliquidAdapter
from .gate_adapter import GateAdapter
from .factory import ExchangeAdapterFactory, ExchangeType

__all__ = [
    'ExchangeAdapter',
    'BinanceAdapter',
    'HyperliquidAdapter',
    'GateAdapter',
    'ExchangeAdapterFactory',
    'ExchangeType',
]
