"""币安杠杆和保证金类型设置缓存"""
import asyncio
from typing import Optional
from app.core.redis_client import redis_client
from app.utils.logger import setup_logger

logger = setup_logger(__name__)

# 缓存配置
LEVERAGE_CACHE_PREFIX = "binance:leverage:"
MARGIN_TYPE_CACHE_PREFIX = "binance:margin_type:"
BALANCE_CACHE_PREFIX = "binance:balance:"
CACHE_EXPIRE_SECONDS = 86400  # 24小时
BALANCE_CACHE_EXPIRE_SECONDS = 3600  # 余额缓存 1 小时


class BinanceSettingsCache:
    """币安设置缓存管理器"""
    
    def __init__(self):
        self._local_cache = {}  # 本地内存缓存（快速查询）
        self._lock = asyncio.Lock()
    
    def _get_leverage_key(self, user_id: int, symbol: str) -> str:
        """生成杠杆缓存键"""
        return f"{LEVERAGE_CACHE_PREFIX}{user_id}:{symbol}"
    
    def _get_margin_type_key(self, user_id: int, symbol: str) -> str:
        """生成保证金类型缓存键"""
        return f"{MARGIN_TYPE_CACHE_PREFIX}{user_id}:{symbol}"
    
    def _get_balance_key(self, user_id: int) -> str:
        """生成余额缓存键"""
        return f"{BALANCE_CACHE_PREFIX}{user_id}"
    
    async def get_cached_leverage(self, user_id: int, symbol: str) -> Optional[int]:
        """获取缓存的杠杆设置"""
        cache_key = self._get_leverage_key(user_id, symbol)
        
        # 先查本地缓存
        local_key = f"leverage:{user_id}:{symbol}"
        if local_key in self._local_cache:
            return self._local_cache[local_key]
        
        # 查 Redis 缓存
        try:
            cached_value = await redis_client.get(cache_key)
            if cached_value is not None:
                leverage = int(cached_value)
                self._local_cache[local_key] = leverage
                return leverage
        except Exception as e:
            logger.warning(f"获取杠杆缓存失败: {e}")
        
        return None
    
    async def set_cached_leverage(self, user_id: int, symbol: str, leverage: int) -> bool:
        """设置杠杆缓存"""
        cache_key = self._get_leverage_key(user_id, symbol)
        local_key = f"leverage:{user_id}:{symbol}"
        
        try:
            # 设置 Redis 缓存
            await redis_client.set(cache_key, str(leverage), expire=CACHE_EXPIRE_SECONDS)
            # 设置本地缓存
            self._local_cache[local_key] = leverage
            logger.debug(f"缓存杠杆设置: user={user_id}, symbol={symbol}, leverage={leverage}x")
            return True
        except Exception as e:
            logger.warning(f"设置杠杆缓存失败: {e}")
            return False
    
    async def is_leverage_cached(self, user_id: int, symbol: str, leverage: int) -> bool:
        """检查杠杆是否已缓存"""
        cached = await self.get_cached_leverage(user_id, symbol)
        return cached is not None and cached == leverage
    
    async def get_cached_margin_type(self, user_id: int, symbol: str) -> Optional[str]:
        """获取缓存的保证金类型"""
        cache_key = self._get_margin_type_key(user_id, symbol)
        
        # 先查本地缓存
        local_key = f"margin_type:{user_id}:{symbol}"
        if local_key in self._local_cache:
            return self._local_cache[local_key]
        
        # 查 Redis 缓存
        try:
            cached_value = await redis_client.get(cache_key)
            if cached_value is not None:
                self._local_cache[local_key] = cached_value
                return cached_value
        except Exception as e:
            logger.warning(f"获取保证金类型缓存失败: {e}")
        
        return None
    
    async def set_cached_margin_type(self, user_id: int, symbol: str, margin_type: str) -> bool:
        """设置保证金类型缓存"""
        cache_key = self._get_margin_type_key(user_id, symbol)
        local_key = f"margin_type:{user_id}:{symbol}"
        
        try:
            # 设置 Redis 缓存
            await redis_client.set(cache_key, margin_type, expire=CACHE_EXPIRE_SECONDS)
            # 设置本地缓存
            self._local_cache[local_key] = margin_type
            logger.debug(f"缓存保证金类型: user={user_id}, symbol={symbol}, type={margin_type}")
            return True
        except Exception as e:
            logger.warning(f"设置保证金类型缓存失败: {e}")
            return False
    
    async def is_margin_type_cached(self, user_id: int, symbol: str, margin_type: str) -> bool:
        """检查保证金类型是否已缓存"""
        cached = await self.get_cached_margin_type(user_id, symbol)
        return cached is not None and cached == margin_type
    
    async def invalidate_leverage(self, user_id: int, symbol: str) -> bool:
        """使杠杆缓存失效"""
        cache_key = self._get_leverage_key(user_id, symbol)
        local_key = f"leverage:{user_id}:{symbol}"
        
        try:
            await redis_client.delete(cache_key)
            self._local_cache.pop(local_key, None)
            return True
        except Exception as e:
            logger.warning(f"使杠杆缓存失效失败: {e}")
            return False
    
    async def invalidate_margin_type(self, user_id: int, symbol: str) -> bool:
        """使保证金类型缓存失效"""
        cache_key = self._get_margin_type_key(user_id, symbol)
        local_key = f"margin_type:{user_id}:{symbol}"
        
        try:
            await redis_client.delete(cache_key)
            self._local_cache.pop(local_key, None)
            return True
        except Exception as e:
            logger.warning(f"使保证金类型缓存失效失败: {e}")
            return False
    
    async def invalidate_user_settings(self, user_id: int) -> int:
        """使用户所有设置缓存失效"""
        count = 0
        
        # 清除本地缓存
        keys_to_remove = [
            k for k in self._local_cache.keys()
            if k.startswith(f"leverage:{user_id}:") or k.startswith(f"margin_type:{user_id}:") or k.startswith(f"balance:{user_id}")
        ]
        for key in keys_to_remove:
            self._local_cache.pop(key, None)
            count += 1
             
        logger.info(f"清除用户 {user_id} 的设置缓存: {count} 条")
        return count
    
    async def get_balance(self, user_id: int) -> Optional[float]:
        """获取缓存的用户余额"""
        cache_key = self._get_balance_key(user_id)
        local_key = f"balance:{user_id}"
        
        # 先查本地缓存
        if local_key in self._local_cache:
            return self._local_cache[local_key]
        
        # 查 Redis 缓存
        try:
            cached_value = await redis_client.get(cache_key)
            if cached_value is not None:
                balance = float(cached_value)
                self._local_cache[local_key] = balance
                return balance
        except Exception as e:
            logger.warning(f"获取余额缓存失败: {e}")
        
        return None
    
    async def set_balance(self, user_id: int, balance: float) -> bool:
        """设置用户余额缓存"""
        cache_key = self._get_balance_key(user_id)
        local_key = f"balance:{user_id}"
        
        try:
            await redis_client.set(cache_key, str(balance), expire=BALANCE_CACHE_EXPIRE_SECONDS)
            self._local_cache[local_key] = balance
            logger.debug(f"缓存用户余额: user={user_id}, balance={balance:.2f}")
            return True
        except Exception as e:
            logger.warning(f"设置余额缓存失败: {e}")
            return False
    
    async def invalidate_balance(self, user_id: int) -> bool:
        """使用户余额缓存失效"""
        cache_key = self._get_balance_key(user_id)
        local_key = f"balance:{user_id}"
        
        try:
            await redis_client.delete(cache_key)
            self._local_cache.pop(local_key, None)
            return True
        except Exception as e:
            logger.warning(f"使余额缓存失效失败: {e}")
            return False
    
    def clear_local_cache(self):
        """清除本地内存缓存"""
        self._local_cache.clear()
        logger.info("本地设置缓存已清除")
    
    def get_cache_stats(self) -> dict:
        """获取缓存统计信息"""
        leverage_count = sum(1 for k in self._local_cache if k.startswith("leverage:"))
        margin_type_count = sum(1 for k in self._local_cache if k.startswith("margin_type:"))
        
        return {
            "local_cache_size": len(self._local_cache),
            "leverage_cache_count": leverage_count,
            "margin_type_cache_count": margin_type_count,
            "cache_expire_seconds": CACHE_EXPIRE_SECONDS
        }


# 全局单例
_settings_cache: Optional[BinanceSettingsCache] = None


def get_binance_settings_cache() -> BinanceSettingsCache:
    """获取币安设置缓存单例"""
    global _settings_cache
    if _settings_cache is None:
        _settings_cache = BinanceSettingsCache()
    return _settings_cache


# ===== 交易对精度缓存 =====
SYMBOL_PRECISION_CACHE_PREFIX = "binance:symbol_precision:"
SYMBOL_PRECISION_CACHE_EXPIRE = 86400 * 7


class SymbolPrecisionCache:
    """交易对精度缓存"""

    def __init__(self):
        self._local_cache = {}  # 本地内存缓存
    
    def _get_cache_key(self, symbol: str) -> str:
        """生成缓存键"""
        return f"{SYMBOL_PRECISION_CACHE_PREFIX}{symbol}"
    
    async def get_precision(self, symbol: str) -> Optional[int]:
        """获取缓存的交易对精度"""
        # 先查本地缓存
        if symbol in self._local_cache:
            return self._local_cache[symbol]
        
        # 查 Redis 缓存
        try:
            cache_key = self._get_cache_key(symbol)
            cached_value = await redis_client.get(cache_key)
            if cached_value is not None:
                precision = int(cached_value)
                self._local_cache[symbol] = precision
                return precision
        except Exception as e:
            logger.warning(f"获取交易对精度缓存失败: {symbol} - {e}")
        
        return None
    
    async def set_precision(self, symbol: str, precision: int) -> bool:
        """设置交易对精度缓存（永久）"""
        try:
            cache_key = self._get_cache_key(symbol)
            await redis_client.set(cache_key, str(precision))  # 永久缓存
            self._local_cache[symbol] = precision
            logger.debug(f"缓存交易对精度: {symbol} = {precision}")
            return True
        except Exception as e:
            logger.warning(f"设置交易对精度缓存失败: {symbol} - {e}")
            return False
    
    def get_default_precision(self, symbol: str, price: float) -> int:
        """获取默认精度"""
        # 主流币种使用固定精度
        if 'BTC' in symbol:
            return 3  # BTC: 0.001
        elif 'ETH' in symbol:
            return 3  # ETH: 0.001
        elif 'BNB' in symbol:
            return 2  # BNB: 0.01
        elif 'SOL' in symbol:
            return 2  # SOL: 0.01
        elif 'XRP' in symbol:
            return 1  # XRP: 0.1
        elif 'DOGE' in symbol:
            return 0  # DOGE: 1
        
        # 根据价格估算精度
        # 价格越低，需要的数量越大，精度可以越低
        if price >= 1000:
            return 3  # 高价币：0.001
        elif price >= 100:
            return 2  # 中高价币：0.01
        elif price >= 10:
            return 1  # 中价币：0.1
        elif price >= 1:
            return 0  # 低价币：1
        elif price >= 0.1:
            return 0  # 很低价币：1
        elif price >= 0.01:
            return 0  # 极低价币：1
        else:
            return 0  # 超低价币：1（如 SHIB, PEPE 等）
    
    def clear_local_cache(self):
        """清除本地内存缓存"""
        self._local_cache.clear()


# 全局单例
_symbol_precision_cache: Optional[SymbolPrecisionCache] = None


def get_symbol_precision_cache() -> SymbolPrecisionCache:
    """获取交易对精度缓存单例"""
    global _symbol_precision_cache
    if _symbol_precision_cache is None:
        _symbol_precision_cache = SymbolPrecisionCache()
    return _symbol_precision_cache
