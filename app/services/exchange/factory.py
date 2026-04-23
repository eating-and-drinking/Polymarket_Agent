"""交易所适配器工厂类

用于创建对应交易所的适配器实例。
"""

from enum import Enum
from typing import Optional
from .base import ExchangeAdapter
from .binance_adapter import BinanceAdapter
from .hyperliquid_adapter import HyperliquidAdapter
from .gate_adapter import GateAdapter


class ExchangeType(Enum):
    """交易所类型枚举"""
    BINANCE = "binance"
    HYPERLIQUID = "hyperliquid"
    GATE = "gate"


class ExchangeAdapterFactory:
    """交易所适配器工厂类"""

    @staticmethod
    def create(
        exchange_type: ExchangeType,
        api_key: Optional[str] = None,
        api_secret: Optional[str] = None,
        testnet: bool = False
    ) -> ExchangeAdapter:
        """创建交易所适配器

        Args:
            exchange_type: 交易所类型
            api_key: API 密钥
            api_secret: API 密钥
            testnet: 是否使用测试网

        Returns:
            对应交易所的适配器实例
        """
        if exchange_type == ExchangeType.BINANCE:
            return BinanceAdapter(api_key, api_secret, testnet)
        elif exchange_type == ExchangeType.HYPERLIQUID:
            return HyperliquidAdapter(api_key, api_secret)
        elif exchange_type == ExchangeType.GATE:
            return GateAdapter(api_key, api_secret, testnet)
        else:
            raise ValueError(f"Unsupported exchange type: {exchange_type}")

    @staticmethod
    def create_binance(
        api_key: str,
        api_secret: str,
        testnet: bool = False
    ) -> BinanceAdapter:
        """创建币安适配器"""
        return BinanceAdapter(api_key, api_secret, testnet)

    @staticmethod
    def create_hyperliquid(
        api_key: str = None,
        api_secret: str = None
    ) -> HyperliquidAdapter:
        """创建 Hyperliquid 适配器"""
        return HyperliquidAdapter(api_key, api_secret)

    @staticmethod
    def create_gate(
        api_key: str,
        api_secret: str,
        testnet: bool = False
    ) -> GateAdapter:
        """创建 Gate 适配器"""
        return GateAdapter(api_key, api_secret, testnet)
