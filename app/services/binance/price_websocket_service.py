"""币安实时价格WebSocket服务"""

import asyncio
import json
import random
from typing import Dict, Optional
from datetime import datetime, timezone
import websockets
from websockets.asyncio.connection import Connection

# 修复 websockets 库的 bug：connection_lost 可能在 connection_made 之前被调用
_original_connection_lost = Connection.connection_lost

def _fixed_connection_lost(self, exc):
    if hasattr(self, 'recv_messages'):
        _original_connection_lost(self, exc)
    else:
        # connection_made 没被调用，手动设置状态
        self.protocol.receive_eof()

Connection.connection_lost = _fixed_connection_lost

from app.core.config import settings
from app.utils.logger import setup_logger

logger = setup_logger(__name__)

class PriceWebSocketService:
    """实时价格WebSocket服务"""
    
    def __init__(self):
        self._ws = None
        self._running = False
        self._reconnect_delay = 1.0
        self._max_reconnect_delay = 60.0
        
        # 内存价格缓存（无TTL，实时更新）
        # 格式: {"BTCUSDT": 50000.00, "ETHUSDT": 3000.00, ...}
        self._prices: Dict[str, float] = {}
        
        # 统计
        self._total_updates = 0
        self._last_update_time = None
        self._connection_count = 0

    def _get_ws_url(self) -> str:
        """获取价格流 WebSocket 地址"""
        return f"{settings.BINANCE_WS_BASE_URL.rstrip('/')}/ws/!markPrice@arr@1s"

    def _get_retry_delay(self) -> float:
        """获取带抖动的重连等待时间"""
        jittered_delay = self._reconnect_delay * random.uniform(0.8, 1.2)
        return min(jittered_delay, self._max_reconnect_delay)

    def _log_connection_error(self, exc: Exception):
        """分类记录连接异常，便于排查网络问题"""
        if isinstance(exc, asyncio.TimeoutError):
            logger.warning("Binance 价格流连接超时，准备重连")
            return

        if isinstance(exc, ConnectionRefusedError):
            logger.warning("Binance 价格流连接被拒绝，准备重连")
            return

        if isinstance(exc, websockets.exceptions.ConnectionClosed):
            logger.warning("Binance 价格流连接关闭，准备重连")
            return

        if isinstance(exc, OSError):
            logger.warning(f"Binance 价格流网络异常，准备重连: {type(exc).__name__}: {exc}")
            return

        logger.exception(f"Binance 价格流异常: {exc}")
    
    async def start(self):
        """启动服务"""
        if self._running:
            logger.warning("实时价格服务已在运行")
            return
        
        self._running = True
        logger.info("启动实时价格WebSocket服务")
        
        # 启动连接循环
        asyncio.create_task(self._connection_loop())
    
    async def stop(self):
        """停止服务"""
        self._running = False
        if self._ws:
            await self._ws.close()
        logger.info("停止实时价格WebSocket服务")
    
    def get_price(self, symbol: str) -> Optional[float]:
        """获取实时价格"""
        return self._prices.get(symbol)
    
    def get_prices(self, symbols: list) -> Dict[str, float]:
        """批量获取价格"""
        return {
            symbol: self._prices[symbol]
            for symbol in symbols
            if symbol in self._prices
        }
    
    def get_all_prices(self) -> Dict[str, float]:
        """获取所有价格"""
        return self._prices.copy()
    
    async def _connection_loop(self):
        """连接循环（自动重连）"""
        while self._running:
            try:
                # 增加连接超时时间到 30 秒
                async with websockets.connect(
                    self._get_ws_url(),
                    open_timeout=30,
                    close_timeout=10,
                    ping_interval=20,
                    ping_timeout=10
                ) as ws:
                    self._ws = ws
                    self._reconnect_delay = 1.0
                    self._connection_count += 1
                    
                    logger.debug(
                        f"WebSocket连接成功 (第{self._connection_count}次)，"
                        f"开始接收实时价格"
                    )
                    
                    # 接收消息循环
                    async for message in ws:
                        await self._handle_message(message)

            except (asyncio.TimeoutError, websockets.exceptions.ConnectionClosed, ConnectionRefusedError, OSError) as e:
                self._log_connection_error(e)
            except Exception as e:
                self._log_connection_error(e)
            # 重连
            if self._running:
                retry_delay = self._get_retry_delay()
                logger.info(f"等待 {retry_delay:.1f} 秒后重连 Binance 价格流...")
                await asyncio.sleep(retry_delay)

                # 指数退避
                self._reconnect_delay = min(
                    self._reconnect_delay * 2,
                    self._max_reconnect_delay
                )
    
    async def _handle_message(self, message: str):
        """处理WebSocket消息"""
        try:
            data = json.loads(message)
            
            # 批量价格更新（数组格式）
            if isinstance(data, list):
                updated_count = 0
                for item in data:
                    # 检查必需字段
                    if "s" in item and "p" in item:
                        symbol = item["s"]
                        mark_price_str = item["p"]
                        
                        try:
                            mark_price = float(mark_price_str)
                            
                            # 验证价格有效性
                            if mark_price > 0:
                                # 直接更新内存缓存
                                self._prices[symbol] = mark_price
                                updated_count += 1
                                self._total_updates += 1
                            else:
                                logger.warning(f"无效价格: {symbol} = {mark_price}")
                        except (ValueError, TypeError) as e:
                            logger.warning(f"价格转换失败: {symbol} = {mark_price_str}, 错误: {e}")
                
                self._last_update_time = datetime.now(timezone.utc)
                
                # 每100000次更新打印一次统计（约20-30分钟）
                if self._total_updates % 100000 == 0:
                    logger.debug(
                        f"价格更新统计: "
                        f"总更新={self._total_updates}, "
                        f"币种数={len(self._prices)}, "
                        f"连接次数={self._connection_count}"
                    )
        
        except Exception as e:
            logger.exception(f"处理消息失败: {e}")
    
    def get_stats(self) -> Dict:
        """获取统计信息"""
        return {
            "running": self._running,
            "cached_symbols": len(self._prices),
            "total_updates": self._total_updates,
            "connection_count": self._connection_count,
            "last_update_time": self._last_update_time.isoformat() if self._last_update_time else None,
            "memory_usage_kb": len(self._prices) * 64 / 1024
        }


# 全局单例
_price_ws_service: Optional[PriceWebSocketService] = None


def get_price_ws_service() -> PriceWebSocketService:
    """获取价格WebSocket服务单例"""
    global _price_ws_service
    if _price_ws_service is None:
        _price_ws_service = PriceWebSocketService()
    return _price_ws_service
