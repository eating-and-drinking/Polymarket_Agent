"""KOL 状态校准服务"""
import asyncio
from typing import Dict, Optional, Any, Set
from datetime import datetime
from dataclasses import dataclass

from app.utils.logger import setup_logger
from app.services.hyperliquid.api.hl_rate_limiter import get_hl_rate_limiter, Priority
from app.services.hyperliquid.trading.kol_state_cache import get_kol_state_cache, KolState

logger = setup_logger(__name__)


@dataclass
class CalibrationResult:
    """校准结果"""
    wallet: str
    success: bool
    has_discrepancy: bool = False
    discrepancy_details: Optional[str] = None
    error: Optional[str] = None


class CalibrationService:
    """KOL 状态校准服务"""
    
    INTERVAL_SECONDS = 3600
    BATCH_SIZE = 20
    BATCH_DELAY = 60
    
    def __init__(self):
        self.is_running = False
        self._lock = asyncio.Lock()
        self._task: Optional[asyncio.Task] = None
        
        # 要校准的钱包
        self._wallets: Set[str] = set()
        
        # 限流器和缓存
        self._rate_limiter = get_hl_rate_limiter()
        self._kol_cache = get_kol_state_cache()
        
        # 统计
        self._total_calibrations = 0
        self._total_discrepancies = 0
        self._last_calibration: Optional[datetime] = None

    async def start(self):
        """启动校准服务"""
        async with self._lock:
            if self.is_running:
                return
            
            self.is_running = True
            self._task = asyncio.create_task(self._calibration_loop())
            
            logger.debug("CalibrationService 启动")
    
    async def stop(self):
        """停止校准服务"""
        async with self._lock:
            if not self.is_running:
                return
            
            self.is_running = False
            
            if self._task:
                self._task.cancel()
            
            logger.debug("CalibrationService 停止")
    
    def add_wallet(self, wallet: str):
        """添加要校准的钱包"""
        self._wallets.add(wallet.lower())
    
    def remove_wallet(self, wallet: str):
        """移除钱包"""
        self._wallets.discard(wallet.lower())
    
    def get_stats(self) -> Dict[str, Any]:
        """获取统计信息"""
        return {
            "is_running": self.is_running,
            "wallet_count": len(self._wallets),
            "total_calibrations": self._total_calibrations,
            "total_discrepancies": self._total_discrepancies,
            "last_calibration": self._last_calibration.isoformat() if self._last_calibration else None,
        }
    
    async def _calibration_loop(self):
        """校准循环"""
        while self.is_running:
            try:
                # 等待下一次校准
                await asyncio.sleep(self.INTERVAL_SECONDS)
                
                if not self._wallets:
                    continue
                
                logger.debug(f"开始校准 {len(self._wallets)} 个 KOL 钱包")
                
                await self._run_calibration()
                
                self._last_calibration = datetime.now()
                
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.exception(f"校准循环错误: {e}")

    async def _run_calibration(self):
        """执行校准"""
        wallets = list(self._wallets)
        total = len(wallets)
        processed = 0
        discrepancies = 0
        
        # 分批处理
        for i in range(0, total, self.BATCH_SIZE):
            if not self.is_running:
                break
            
            batch = wallets[i:i + self.BATCH_SIZE]
            
            for wallet in batch:
                result = await self._calibrate_wallet(wallet)
                processed += 1
                
                if result.has_discrepancy:
                    discrepancies += 1
                    logger.warning(
                        f"发现差异: {wallet[:10]}... - {result.discrepancy_details}"
                    )
            
            self._total_calibrations += len(batch)
            
            # 批次间延迟
            if i + self.BATCH_SIZE < total:
                logger.debug(f"校准进度: {processed}/{total}")
                await asyncio.sleep(self.BATCH_DELAY)
        
        self._total_discrepancies += discrepancies
        
        logger.info(
            f"校准完成: {processed}/{total} 钱包, "
            f"{discrepancies} 个差异"
        )
    
    async def _calibrate_wallet(self, wallet: str) -> CalibrationResult:
        """校准单个钱包"""
        try:
            # 获取限流配额 (LOW 优先级)
            acquired = await self._rate_limiter.acquire(
                "clearinghouseState",
                priority=Priority.LOW,
                timeout=5.0
            )
            
            if not acquired:
                return CalibrationResult(
                    wallet=wallet,
                    success=False,
                    error="配额不足，跳过"
                )
            
            # 获取缓存状态
            cached_state = await self._kol_cache.get_state(wallet)
            
            # 这会触发时间窗口保护：5分钟内有实时更新则跳过
            fresh_state = await self._kol_cache._fetch_and_cache(wallet, is_calibration=True)
            
            if not fresh_state:
                return CalibrationResult(
                    wallet=wallet,
                    success=False,
                    error="无法获取状态"
                )
            
            # 如果返回的是缓存数据（被时间窗口保护），不算差异
            if cached_state and fresh_state.updated_at == cached_state.updated_at:
                return CalibrationResult(
                    wallet=wallet,
                    success=True,
                    has_discrepancy=False,
                    discrepancy_details="受时间窗口保护，跳过校准"
                )
            
            # 比较差异
            has_discrepancy, details = self._compare_states(cached_state, fresh_state)
            
            return CalibrationResult(
                wallet=wallet,
                success=True,
                has_discrepancy=has_discrepancy,
                discrepancy_details=details
            )
            
        except Exception as e:
            return CalibrationResult(
                wallet=wallet,
                success=False,
                error=str(e)
            )

    def _compare_states(
        self, 
        cached: Optional[KolState], 
        fresh: KolState
    ) -> tuple[bool, Optional[str]]:
        """比较缓存状态和最新状态"""
        if not cached:
            return False, None
        
        discrepancies = []
        
        # 比较余额 (允许 1% 误差)
        if cached.account_value > 0:
            balance_diff = abs(fresh.account_value - cached.account_value) / cached.account_value
            if balance_diff > 0.01:
                discrepancies.append(
                    f"余额: {cached.account_value:.2f} -> {fresh.account_value:.2f}"
                )
        
        # 比较持仓
        cached_coins = set(cached.positions.keys())
        fresh_coins = set(fresh.positions.keys())
        
        # 新增持仓
        new_coins = fresh_coins - cached_coins
        if new_coins:
            discrepancies.append(f"新增持仓: {new_coins}")
        
        # 消失持仓
        closed_coins = cached_coins - fresh_coins
        if closed_coins:
            discrepancies.append(f"已平仓: {closed_coins}")
        
        # 持仓数量变化
        for coin in cached_coins & fresh_coins:
            cached_pos = cached.positions[coin]
            fresh_pos = fresh.positions[coin]
            
            if abs(cached_pos.size) > 0:
                size_diff = abs(fresh_pos.size - cached_pos.size) / abs(cached_pos.size)
                if size_diff > 0.01:
                    discrepancies.append(
                        f"{coin} 数量: {cached_pos.size:.4f} -> {fresh_pos.size:.4f}"
                    )
        
        if discrepancies:
            return True, "; ".join(discrepancies)
        
        return False, None


# 全局单例
_calibration_service: Optional[CalibrationService] = None


def get_calibration_service() -> CalibrationService:
    """获取 CalibrationService 单例"""
    global _calibration_service
    if _calibration_service is None:
        _calibration_service = CalibrationService()
    return _calibration_service
