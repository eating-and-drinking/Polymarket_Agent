"""KOL 信息提供者

统一管理 Hyperliquid、Binance、Gate 的 KOL 信息获取。
由 OptimizedKolTracker 内部调用。
"""

import asyncio
from dataclasses import dataclass
from enum import Enum
from typing import Optional, Dict, List

from app.utils.logger import setup_logger
from app.services.exchange import ExchangeAdapterFactory, ExchangeType

logger = setup_logger(__name__)


class KolSource(Enum):
    """KOL 来源平台"""
    HYPERLIQUID = "hyperliquid"
    BINANCE = "binance"
    GATE = "gate"


@dataclass
class KolInfo:
    """KOL 信息"""
    wallet: str
    source: KolSource
    balance: float = 0.0
    leverage: int = 10
    margin_type: str = "cross"
    position: float = 0.0
    position_before: float = 0.0
    available: bool = False
    error: Optional[str] = None


class KolInfoProvider:
    """KOL 信息提供者

    由 OptimizedKolTracker 内部调用，用于获取 KOL 的余额和持仓信息。
    支持多交易所：
    - Hyperliquid: 通过 KolStateCache (已有实现)
    - Binance: 通过 CCXT Binance adapter
    - Gate: 通过 CCXT Gate adapter

    设计说明：
    - 优先使用 KolStateCache (Redis 缓存 + 限流)
    - 非 Hyperliquid KOL 使用 CCXT 实时查询
    - 失败时返回 fallback 信息
    """

    def __init__(self):
        self._adapters: Dict[str, ExchangeAdapterFactory] = {}
        self._lock = asyncio.Lock()

    async def get_kol_info(
        self,
        wallet: str,
        coin: str,
        source: str,
        api_key: Optional[str] = None,
        api_secret: Optional[str] = None,
        is_testnet: bool = False
    ) -> KolInfo:
        """获取 KOL 信息

        Args:
            wallet: KOL 钱包地址或标识
            coin: 币种
            source: 来源 (hyperliquid/binance/gate)
            api_key: API 密钥 (可选)
            api_secret: API 密钥 (可选)
            is_testnet: 是否测试网

        Returns:
            KolInfo: KOL 信息
        """
        if source == "hyperliquid":
            return await self._get_hyperliquid_kol_info(wallet, coin)
        elif source == "binance":
            return await self._get_binance_kol_info(wallet, coin, api_key, api_secret, is_testnet)
        elif source == "gate":
            return await self._get_gate_kol_info(wallet, coin, api_key, api_secret, is_testnet)
        else:
            return self._get_fallback_info(wallet, source)

    async def _get_hyperliquid_kol_info(self, wallet: str, coin: str) -> KolInfo:
        """从 Hyperliquid 获取 KOL 信息（通过 KolStateCache）

        优先使用 KolStateCache，它有：
        - Redis 缓存 (60s TTL)
        - 限流保护
        - per-address 锁
        """
        try:
            from app.services.hyperliquid.trading.kol_state_cache import get_kol_state_cache

            kol_cache = get_kol_state_cache()
            state = await kol_cache.get_state(wallet)

            if not state:
                logger.debug(f"HL KOL {wallet[:8]}... 状态未获取")
                return self._get_fallback_info(wallet, "hyperliquid")

            # 获取指定币种的持仓
            position = 0.0
            leverage = 10
            margin_type = "cross"

            pos = state.positions.get(coin.upper())
            if pos:
                position = pos.size
                leverage = int(pos.leverage) if pos.leverage >= 1 else 10
                margin_type = pos.leverage_type

            return KolInfo(
                wallet=wallet,
                source=KolSource.HYPERLIQUID,
                balance=state.account_value,
                leverage=leverage,
                margin_type=margin_type,
                position=position,
                position_before=position,  # KolStateCache 不保留交易前持仓
                available=True
            )

        except Exception as e:
            logger.warning(f"获取 HL KOL 信息失败: {wallet[:8]}... - {e}")
            return KolInfo(
                wallet=wallet,
                source=KolSource.HYPERLIQUID,
                available=False,
                error=str(e)
            )

    async def _get_binance_kol_info(
        self,
        wallet: str,
        coin: str,
        api_key: Optional[str],
        api_secret: Optional[str],
        is_testnet: bool
    ) -> KolInfo:
        """从 Binance 获取 KOL 信息（使用 CCXT Binance）"""
        if not api_key or not api_secret:
            logger.debug(f"Binance KOL {wallet} 缺少 API 密钥")
            return self._get_fallback_info(wallet, "binance")

        try:
            adapter = await self._get_adapter("binance", api_key, api_secret, is_testnet)

            # 并发获取余额和持仓
            balance_task = adapter.get_balance()
            positions_task = adapter.get_positions()

            balance, positions = await asyncio.gather(balance_task, positions_task)

            # 找到指定币种的持仓
            symbol = f"{coin}USDT"
            position_data = None
            for pos in positions:
                if pos.get('symbol') == symbol:
                    position_data = pos
                    break

            leverage = 10
            position = 0.0
            if position_data:
                position = float(position_data.get('size', 0))
                leverage = int(position_data.get('leverage', 10))
                if leverage < 1:
                    leverage = 10

            return KolInfo(
                wallet=wallet,
                source=KolSource.BINANCE,
                balance=balance,
                leverage=leverage,
                position=position,
                position_before=position,
                available=True
            )

        except Exception as e:
            logger.warning(f"获取 Binance KOL 信息失败: {wallet[:8]}... - {e}")
            return KolInfo(
                wallet=wallet,
                source=KolSource.BINANCE,
                available=False,
                error=str(e)
            )

    async def _get_gate_kol_info(
        self,
        wallet: str,
        coin: str,
        api_key: Optional[str],
        api_secret: Optional[str],
        is_testnet: bool
    ) -> KolInfo:
        """从 Gate 获取 KOL 信息（使用 CCXT Gate）"""
        if not api_key or not api_secret:
            logger.debug(f"Gate KOL {wallet} 缺少 API 密钥")
            return self._get_fallback_info(wallet, "gate")

        try:
            adapter = await self._get_adapter("gate", api_key, api_secret, is_testnet)

            # 并发获取余额和持仓
            balance_task = adapter.get_balance()
            positions_task = adapter.get_positions()

            balance, positions = await asyncio.gather(balance_task, positions_task)

            # 找到指定币种的持仓
            symbol = f"{coin}USDT"
            position_data = None
            for pos in positions:
                if pos.get('symbol') == symbol:
                    position_data = pos
                    break

            leverage = 10
            position = 0.0
            if position_data:
                position = float(position_data.get('size', 0))
                leverage = int(position_data.get('leverage', 10))
                if leverage < 1:
                    leverage = 10

            return KolInfo(
                wallet=wallet,
                source=KolSource.GATE,
                balance=balance,
                leverage=leverage,
                position=position,
                position_before=position,
                available=True
            )

        except Exception as e:
            logger.warning(f"获取 Gate KOL 信息失败: {wallet[:8]}... - {e}")
            return KolInfo(
                wallet=wallet,
                source=KolSource.GATE,
                available=False,
                error=str(e)
            )

    def _get_fallback_info(self, wallet: str, source: str) -> KolInfo:
        """回退信息：无法获取时使用默认值"""
        try:
            kol_source = KolSource(source)
        except ValueError:
            kol_source = KolSource.HYPERLIQUID

        return KolInfo(
            wallet=wallet,
            source=kol_source,
            balance=0,
            leverage=10,
            margin_type="cross",
            position=0,
            position_before=0,
            available=False,
            error="KOL info not available, using fallback"
        )

    async def _get_adapter(
        self,
        exchange_type: str,
        api_key: str,
        api_secret: str,
        is_testnet: bool = False
    ) -> ExchangeAdapterFactory:
        """获取或创建交易所适配器（带缓存）"""
        cache_key = f"{exchange_type}:{api_key[:8] if api_key else 'none'}"

        if cache_key not in self._adapters:
            async with self._lock:
                if cache_key not in self._adapters:
                    if exchange_type == "binance":
                        self._adapters[cache_key] = ExchangeAdapterFactory.create_binance(
                            api_key, api_secret, is_testnet
                        )
                    elif exchange_type == "gate":
                        self._adapters[cache_key] = ExchangeAdapterFactory.create_gate(
                            api_key, api_secret, is_testnet
                        )
                    elif exchange_type == "hyperliquid":
                        self._adapters[cache_key] = ExchangeAdapterFactory.create_hyperliquid(
                            api_key, api_secret
                        )
                    else:
                        raise ValueError(f"Unsupported exchange type: {exchange_type}")

        return self._adapters[cache_key]


# 全局单例
_kol_info_provider: Optional[KolInfoProvider] = None


def get_kol_info_provider() -> KolInfoProvider:
    """获取 KolInfoProvider 单例"""
    global _kol_info_provider
    if _kol_info_provider is None:
        _kol_info_provider = KolInfoProvider()
    return _kol_info_provider
