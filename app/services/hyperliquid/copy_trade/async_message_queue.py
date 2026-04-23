"""Follow 跟单系统 - 异步消息队列"""

import asyncio
import time
from typing import Dict, Any, Callable, Optional, List
from dataclasses import dataclass, field
from collections import deque

from app.utils.logger import setup_logger

logger = setup_logger(__name__)

DEFAULT_QUEUE_SIZE = 10000
DEFAULT_WORKER_COUNT = 10
QUEUE_WARNING_THRESHOLD = 0.8


@dataclass
class QueueStats:
    total_received: int = 0
    total_processed: int = 0
    total_dropped: int = 0
    current_queue_size: int = 0
    max_queue_size: int = 0
    avg_processing_time_ms: float = 0
    processing_times: deque = field(default_factory=lambda: deque(maxlen=1000))
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "total_received": self.total_received,
            "total_processed": self.total_processed,
            "total_dropped": self.total_dropped,
            "current_queue_size": self.current_queue_size,
            "max_queue_size": self.max_queue_size,
            "queue_usage": self.current_queue_size / self.max_queue_size if self.max_queue_size > 0 else 0,
            "avg_processing_time_ms": self.avg_processing_time_ms,
        }

class AsyncMessageQueue:
    
    def __init__(
        self,
        handler: Callable[[Any], Any],
        queue_size: int = DEFAULT_QUEUE_SIZE,
        worker_count: int = DEFAULT_WORKER_COUNT,
        name: str = "MessageQueue"
    ):
        self._handler = handler
        self._queue_size = queue_size
        self._worker_count = worker_count
        self._name = name
        
        # 队列
        self._queue: asyncio.Queue = asyncio.Queue(maxsize=queue_size)
        
        # 工作任务
        self._workers: List[asyncio.Task] = []
        
        # 状态
        self._is_running = False
        
        # 统计
        self._stats = QueueStats(max_queue_size=queue_size)
        
        # 告警状态
        self._last_warning_time = 0
        self._warning_cooldown = 10  # 告警冷却时间（秒）
    
    async def start(self):
        if self._is_running:
            return
        
        self._is_running = True
        
        for i in range(self._worker_count):
            worker = asyncio.create_task(self._worker_loop(i))
            self._workers.append(worker)
        
        logger.debug(f"{self._name} 启动 (workers={self._worker_count})")
    
    async def stop(self):
        if not self._is_running:
            return
        
        self._is_running = False
        
        await self._queue.join()
        
        for worker in self._workers:
            worker.cancel()
            try:
                await worker
            except asyncio.CancelledError:
                pass
        
        self._workers.clear()
        
        logger.debug(f"{self._name} 已停止")
    
    async def put(self, message: Any) -> bool:
        self._stats.total_received += 1
        
        try:
            self._queue.put_nowait(message)
            
            current_size = self._queue.qsize()
            self._stats.current_queue_size = current_size
            
            # 背压告警
            usage = current_size / self._queue_size if self._queue_size > 0 else 0
            if usage > QUEUE_WARNING_THRESHOLD:
                now = time.time()
                if now - self._last_warning_time > self._warning_cooldown:
                    logger.warning(
                        f"{self._name} 队列使用率过高: {usage:.1%} "
                        f"({current_size}/{self._queue_size})"
                    )
                    self._last_warning_time = now
            
            return True
            
        except asyncio.QueueFull:
            self._stats.total_dropped += 1
            
            logger.error(
                f"{self._name} 队列已满，丢弃消息 "
                f"(dropped={self._stats.total_dropped})"
            )
            
            return False
    
    async def _worker_loop(self, worker_id: int):
        logger.debug(f"Worker-{worker_id} 启动")
        
        while self._is_running:
            try:
                message = await asyncio.wait_for(
                    self._queue.get(),
                    timeout=1.0
                )
                
                start_time = time.time()
                
                try:
                    result = self._handler(message)
                    if asyncio.iscoroutine(result):
                        await result
                    
                    processing_time = (time.time() - start_time) * 1000
                    self._stats.processing_times.append(processing_time)
                    
                    if self._stats.processing_times:
                        self._stats.avg_processing_time_ms = sum(self._stats.processing_times) / len(self._stats.processing_times)
                    
                    self._stats.total_processed += 1
                    
                except Exception as e:
                    logger.exception(f"Worker-{worker_id} 处理消息失败: {e}")
                
                finally:
                    self._queue.task_done()
                    self._stats.current_queue_size = self._queue.qsize()
                
            except asyncio.TimeoutError:
                continue
                
            except asyncio.CancelledError:
                break
                
            except Exception as e:
                logger.exception(f"Worker-{worker_id} 异常: {e}")
                await asyncio.sleep(0.1)
        
        logger.debug(f"Worker-{worker_id} 停止")
    
    def get_stats(self) -> Dict[str, Any]:
        return self._stats.to_dict()
    
    def is_healthy(self) -> bool:
        if self._queue_size <= 0:
            return True  # 队列大小无效时默认为健康
        usage = self._stats.current_queue_size / self._queue_size
        return usage < QUEUE_WARNING_THRESHOLD
