"""Follow 系统 - 信号路由器

统一接收来自不同来源的交易信号，根据来源分发到对应的处理器：
- hyperliquid 信号 → SignalProcessor
- binance 信号 → TradeExecutor
- gate 信号 → TradeExecutor

架构：
  ┌─────────────────────────────────────────────────────────────┐
  │                       SignalRouter                          │
  │  ┌─────────────────────────────────────────────────────┐   │
  │  |  输入层: process_trade()                             |   │
  │  |    - 验证信号                                        |   │
  │  |    - 分发到对应处理器                                 |   │
  │  └─────────────────────────────────────────────────────┘   │
  │                        │                                    │
  │     ┌──────────┬───────┴───────┬──────────┐               │
  │     ▼          ▼               ▼          ▼               │
  │  ┌──────┐  ┌──────┐      ┌──────┐  ┌──────┐              │
  │  | HL   |  | Binance |     | Gate |  | ... |              │
  │  └──────┘  └──────┘      └──────┘  └──────┘              │
  └─────────────────────────────────────────────────────────────┘
"""

import asyncio
import time
from typing import Any, Callable, Dict, List, Optional, Set
from dataclasses import dataclass

from app.utils.logger import setup_logger
from app.services.hyperliquid.copy_trade.models import (
    KolTrade, TradeSource
)
from app.services.hyperliquid.copy_trade.signal_processor import get_signal_processor
from app.services.hyperliquid.copy_trade.trade_executor import get_trade_executor

logger = setup_logger(__name__)


@dataclass
class SignalStats:
    """信号统计"""
    total_signals: int = 0
    hyperliquid_signals: int = 0
    binance_signals: int = 0
    gate_signals: int = 0  # Gate 信号统计
    processed_signals: int = 0
    failed_signals: int = 0
    last_signal_time: Optional[float] = None
    last_signal_source: Optional[str] = None


class SignalRouter:
    """信号路由器 - 统一接收和分发交易信号

    职责：
    1. 接收来自 Hyperliquid、Binance 和 Gate 的 KOL 交易信号
    2. 根据信号来源分发到对应的处理器
    3. 提供统计信息和监控
    """

    def __init__(self):
        # 处理器映射
        self._handlers: Dict[str, Callable] = {}  # source -> handler

        # 统计信息
        self._stats = SignalStats()

        # 锁
        self._lock = asyncio.Lock()

        # 默认注册 Gate 处理器（如果已导入）
        self._register_default_handlers()

    def _register_default_handlers(self):
        """注册默认处理器"""
        self.add_handler(TradeSource.HYPERLIQUID.value, _on_hyperliquid_trade)
        self.add_handler(TradeSource.BINANCE.value, _on_binance_trade)

    def add_handler(self, source: str, handler: Callable):
        """添加信号处理器

        Args:
            source: 信号来源 (hyperliquid | binance)
            handler: 处理函数，接收 KolTrade 和 config_ids
        """
        if source in self._handlers:
            logger.warning(f"处理器已存在，将覆盖: {source}")

        self._handlers[source] = handler
        logger.info(f"添加信号处理器: {source}")

    def remove_handler(self, source: str):
        """移除信号处理器"""
        if source in self._handlers:
            del self._handlers[source]
            logger.info(f"移除信号处理器: {source}")

    def get_handler(self, source: str) -> Optional[Callable]:
        """获取信号处理器"""
        return self._handlers.get(source)

    def list_handlers(self) -> List[str]:
        """列出所有已注册的处理器来源"""
        return list(self._handlers.keys())

    async def process_trade(
        self,
        kol_trade: KolTrade,
        config_ids: Set[int]
    ) -> Dict[str, Any]:
        """处理 KOL 交易信号

        Args:
            kol_trade: KOL 交易数据
            config_ids: 关联的配置 ID 列表

        Returns:
            处理结果
        """
        start_time = time.time()

        # 统计更新在锁外进行，减少锁持有时间
        self._stats.total_signals += 1
        self._stats.last_signal_time = start_time
        self._stats.last_signal_source = kol_trade.source

        if kol_trade.source == TradeSource.HYPERLIQUID.value:
            self._stats.hyperliquid_signals += 1
        elif kol_trade.source == TradeSource.BINANCE.value:
            self._stats.binance_signals += 1
        elif kol_trade.source == TradeSource.GATE.value:
            self._stats.gate_signals += 1

        # 获取对应来源的处理器
        handler = self._handlers.get(kol_trade.source)

        if not handler:
            logger.warning(
                f"未找到 {kol_trade.source} 处理器，信号被丢弃: "
                f"wallet={kol_trade.wallet[:10]}..., coin={kol_trade.coin}"
            )
            return {
                "success": False,
                "error": f"No handler for source: {kol_trade.source}",
                "source": kol_trade.source,
                "processing_time_ms": (time.time() - start_time) * 1000
            }

        # 调用处理器（锁外执行，避免阻塞）
        try:
            if asyncio.iscoroutinefunction(handler):
                result = await handler(kol_trade, config_ids)
            else:
                result = handler(kol_trade, config_ids)

            # 更新成功统计
            self._stats.processed_signals += 1

            processing_time_ms = (time.time() - start_time) * 1000
            logger.info(
                f"信号处理完成: source={kol_trade.source}, "
                f"wallet={kol_trade.wallet[:10]}..., "
                f"coin={kol_trade.coin}, "
                f"time={processing_time_ms:.2f}ms"
            )

            return {
                "success": True,
                "source": kol_trade.source,
                "processing_time_ms": processing_time_ms,
                "result": result
            }

        except Exception as e:
            self._stats.failed_signals += 1
            processing_time_ms = (time.time() - start_time) * 1000

            logger.exception(
                f"信号处理失败: source={kol_trade.source}, "
                f"error={e}"
            )

            return {
                "success": False,
                "error": str(e),
                "source": kol_trade.source,
                "processing_time_ms": processing_time_ms
            }

    def get_stats(self) -> Dict[str, Any]:
        """获取统计信息"""
        return {
            "total_signals": self._stats.total_signals,
            "hyperliquid_signals": self._stats.hyperliquid_signals,
            "binance_signals": self._stats.binance_signals,
            "gate_signals": self._stats.gate_signals,
            "processed_signals": self._stats.processed_signals,
            "failed_signals": self._stats.failed_signals,
            "last_signal_time": self._stats.last_signal_time,
            "last_signal_source": self._stats.last_signal_source,
            "registered_handlers": self.list_handlers(),
            "success_rate": (
                self._stats.processed_signals / self._stats.total_signals
                if self._stats.total_signals > 0 else 0
            )
        }

    def reset_stats(self):
        """重置统计信息"""
        self._stats = SignalStats()
        logger.info("信号统计已重置")


# 单例模式
_signal_router: Optional[SignalRouter] = None


def get_signal_router() -> SignalRouter:
    """获取 SignalRouter 单例"""
    global _signal_router
    if _signal_router is None:
        _signal_router = SignalRouter()
    return _signal_router


async def _on_binance_trade(kol_trade: KolTrade, config_ids: Set[int]):
    """处理币安 KOL 交易 - SignalRouter 处理器

    此函数作为 SignalRouter 的 Binance 处理器，
    用于处理来自 SignalSubscriber 转发的币安信号。

    注意：
    - 不再依赖 BinanceIntegration 类
    - 直接使用 signal_processor 和 trade_executor
    """
    signal_processor = get_signal_processor()
    trade_executor = get_trade_executor()

    # 先加载配置到 SignalProcessor
    await signal_processor.load_configs_by_ids(config_ids)

    # 处理信号
    trade_params_list = await signal_processor.process_signal(
        kol_trade=kol_trade,
        config_ids=config_ids
    )

    if not trade_params_list:
        direction = "买入" if kol_trade.is_buyer else "卖出"
        logger.info(f"币安 KOL {kol_trade.wallet} {direction} {kol_trade.coin} ${kol_trade.value:.2f} (无跟单配置)")
        return

    logger.info(f"币安 KOL {kol_trade.wallet} 交易触发跟单: {len(trade_params_list)} 个跟单")

    # 执行交易 (使用 execute_batch 批量执行)
    results = await trade_executor.execute_batch(trade_params_list)

    # 统计
    for result in results:
        if result.success:
            logger.info(f"币安跟单成功: {kol_trade.wallet} {kol_trade.coin}")
        else:
            logger.warning(f"币安跟单失败: {kol_trade.wallet} {kol_trade.coin}, error={result.error_message}")


async def _on_hyperliquid_trade(kol_trade: KolTrade, config_ids: Set[int]):
    """处理 Hyperliquid KOL 交易 - SignalRouter 处理器"""
    signal_processor = get_signal_processor()
    trade_executor = get_trade_executor()

    await signal_processor.load_configs_by_ids(config_ids)

    trade_params_list = await signal_processor.process_signal(
        kol_trade=kol_trade,
        config_ids=config_ids
    )

    if not trade_params_list:
        direction = "买入" if kol_trade.is_buyer else "卖出"
        logger.info(f"HL KOL {kol_trade.wallet} {direction} {kol_trade.coin} ${kol_trade.value:.2f} (无跟单配置)")
        return

    logger.info(f"HL KOL {kol_trade.wallet} 交易触发跟单: {len(trade_params_list)} 个跟单")

    results = await trade_executor.execute_batch(trade_params_list)

    for result in results:
        if result.success:
            logger.info(f"HL跟单成功: {kol_trade.wallet} {kol_trade.coin}")
        else:
            logger.warning(f"HL跟单失败: {kol_trade.wallet} {kol_trade.coin}, error={result.error_message}")
