"""
市场数据API - 公开行情接口

提供公开的市场数据，不涉及用户绑定
"""
import asyncio
import json
import time
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from typing import Optional, List
from app.models.models import User
from app.services.binance.trading_service import BinanceService
from app.api.endpoints.auth import get_current_active_user
from app.core.rate_limiter_integration import WeightContext
from app.core.database import get_db
from app.core.redis_client import redis_client
from app.utils.logger import setup_logger
from app.api.responses import ApiListResponse

logger = setup_logger(__name__)
router = APIRouter()

# ==================== 公开市场数据 API ====================

@router.get("/depth/{symbol}")
async def get_depth(
    symbol: str,
    limit: int = 20,
    current_user: User = Depends(get_current_active_user)
):
    """获取市场深度"""
    try:
        async with BinanceService() as binance_service:
            async with WeightContext('get_market_depth'):
                depth = await binance_service.get_market_depth(symbol, limit)
            return depth
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取市场深度失败: {e}")


@router.get("/ticker")
async def get_ticker(
    symbol: str,
    current_user: User = Depends(get_current_active_user)
):
    """获取交易对的 ticker 价格"""
    try:
        async with BinanceService() as binance_service:
            async with WeightContext('get_ticker_price'):
                ticker = await binance_service.get_ticker_price(symbol)
            return {
                'symbol': symbol,
                'price': ticker.get('price', '0')
            }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取价格失败: {e}")


@router.get("/klines/{symbol}")
async def get_klines(
    symbol: str,
    interval: str = "1m",  # 1m, 5m, 15m, 1h, 4h, 1d
    limit: int = 500,
    current_user: User = Depends(get_current_active_user)
):
    """获取K线数据"""
    try:
        async with BinanceService() as binance_service:
            async with WeightContext('get_klines'):
                klines = await binance_service.get_klines(symbol, interval, limit)

            # 转换为OHLCV格式
            formatted_klines = []
            for k in klines:
                formatted_klines.append({
                    'time': k[0],
                    'open': float(k[1]),
                    'high': float(k[2]),
                    'low': float(k[3]),
                    'close': float(k[4]),
                    'volume': float(k[5]),
                    'closeTime': k[6],
                    'quoteVolume': float(k[7]),
                    'count': k[8]
                })

            return formatted_klines
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取K线数据失败: {e}")


@router.get("/market-list", response_model=ApiListResponse)
async def get_market_list(
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(50, ge=10, le=100, description="每页数量"),
    sort_by: Optional[str] = Query(None, description="排序字段: price | change_percent | kline_change | price_range | volume"),
    order: Optional[str] = Query("desc", description="排序方向: asc | desc")
):
    """获取全市场行情列表（所有交易对的24小时行情）- 公开接口"""
    start_time = time.time()

    # 缓存 key
    cache_key = f"market:list:{sort_by}:{order}"
    MARKET_CACHE_TTL = 1800  # 30分钟

    # 尝试从缓存获取
    try:
        redis_conn = redis_client.redis_client
        if redis_conn:
            cached = await redis_conn.get(cache_key)
            if cached:
                logger.debug(f"从缓存获取市场列表: {cache_key}")
                cached_data = json.loads(cached)
                # 分页
                total = len(cached_data)
                offset = (page - 1) * page_size
                paginated_data = cached_data[offset:offset + page_size]
                duration = int((time.time() - start_time) * 1000)
                return ApiListResponse(
                    data=paginated_data,
                    total=total,
                    page=page,
                    pageSize=page_size,
                    duration=duration,
                    cached=True
                )
    except Exception as e:
        logger.warning(f"获取市场列表缓存失败: {e}")

    try:
        async with BinanceService() as binance_service:
            async with WeightContext('get_all_24hr_tickers'):
                tickers = await binance_service.get_all_24hr_tickers()

            # 过滤并格式化数据，只保留USDT合约
            market_list = []
            for ticker in tickers:
                symbol = ticker.get('symbol', '')
                # 只保留USDT合约（以USDT结尾，排除USDC、USD等）
                if symbol.endswith('USDT'):
                    market_list.append({
                        'symbol': symbol,
                        'contract_type': '永续',  # 永续合约
                        'lastPrice': ticker.get('lastPrice', '0'),
                        'priceChangePercent': ticker.get('priceChangePercent', '0'),
                        'highPrice': ticker.get('highPrice', '0'),
                        'lowPrice': ticker.get('lowPrice', '0'),
                        'volume': ticker.get('volume', '0'),
                        'quoteVolume': ticker.get('quoteVolume', '0'),
                    })

            # 按成交量排序
            market_list.sort(key=lambda x: float(x.get('quoteVolume', 0)), reverse=True)

            # 只给前20个热门交易对添加24小时K线数据（初始排序按成交量）
            top_symbols = [m['symbol'] for m in market_list[:20]]

            # 获取24小时K线数据（1小时一根，共24根）
            kline_data = {}
            for symbol in top_symbols:
                try:
                    klines = await binance_service.get_klines(symbol, "1h", 24)
                    # 提取收盘价列表
                    closes = [float(k[4]) for k in klines]
                    kline_data[symbol] = closes
                except Exception as e:
                    logger.warning(f"获取 {symbol} K线失败: {e}")
                    kline_data[symbol] = []

            # 计算 kline_change（首尾价差）
            for item in market_list:
                klines = kline_data.get(item['symbol'], [])
                if len(klines) >= 2:
                    item['kline_change'] = klines[-1] - klines[0]
                else:
                    item['kline_change'] = 0

            # 排序逻辑
            if sort_by:
                reverse = (order == "desc")
                if sort_by == "price":
                    market_list.sort(key=lambda x: float(x.get('lastPrice', 0)), reverse=reverse)
                elif sort_by == "change_percent":
                    market_list.sort(key=lambda x: float(x.get('priceChangePercent', 0)), reverse=reverse)
                elif sort_by == "kline_change":
                    market_list.sort(key=lambda x: float(x.get('kline_change', 0)), reverse=reverse)
                elif sort_by == "price_range":
                    market_list.sort(key=lambda x: float(x.get('highPrice', 0)) - float(x.get('lowPrice', 0)), reverse=reverse)
                elif sort_by == "volume":
                    market_list.sort(key=lambda x: float(x.get('quoteVolume', 0)), reverse=reverse)

            # 分页（在排序之后）
            total = len(market_list)
            offset = (page - 1) * page_size
            paginated_data = market_list[offset:offset + page_size]

            # 只为当前页的交易对获取K线数据
            page_symbols = [m['symbol'] for m in paginated_data]
            for symbol in page_symbols:
                if symbol not in kline_data:
                    try:
                        klines = await binance_service.get_klines(symbol, "1h", 24)
                        closes = [float(k[4]) for k in klines]
                        kline_data[symbol] = closes
                    except Exception as e:
                        logger.warning(f"获取 {symbol} K线失败: {e}")
                        kline_data[symbol] = []

            # 将K线数据添加到返回结果
            for item in paginated_data:
                item['kline_24h'] = kline_data.get(item['symbol'], [])

            duration = int((time.time() - start_time) * 1000)

            # 缓存完整列表
            try:
                redis_conn = redis_client.redis_client
                if redis_conn:
                    await redis_conn.set(cache_key, json.dumps(market_list), ex=MARKET_CACHE_TTL)
                    logger.debug(f"市场列表已缓存: {cache_key}")
            except Exception as e:
                logger.warning(f"缓存市场列表失败: {e}")

            return ApiListResponse(
                data=paginated_data,
                total=total,
                page=page,
                pageSize=page_size,
                duration=duration
            )
    except Exception as e:
        logger.exception(f"获取市场列表失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取市场列表失败: {e}")
