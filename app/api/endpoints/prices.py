"""
价格相关API
"""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.endpoints.auth import get_current_active_user
from app.core.database import get_async_db
from app.core.rate_limiter_integration import WeightContext
from app.models.models import TradingSymbol, User
from app.models.schemas import PriceData
from app.services.binance.trading_service import BinanceService
from app.utils.logger import setup_logger

logger = setup_logger(__name__)


def _format_price(price: float) -> float:
    """格式化价格显示"""
    if price < 1:
        return round(price, 6)
    elif price < 10:
        return round(price, 4)
    elif price < 100:
        return round(price, 3)
    else:
        return round(price, 2)


router = APIRouter()


@router.get("/current/{symbol}", response_model=PriceData)
async def get_current_price(symbol: str, current_user: User = Depends(get_current_active_user)):
    """获取当前价格"""
    try:
        async with BinanceService() as binance_service:
            async with WeightContext("get_ticker_price"):
                ticker = await binance_service.get_ticker_price(symbol)
            return PriceData(
                symbol=symbol, price=_format_price(float(ticker["price"])), timestamp=datetime.now(timezone.utc)
            )

    except Exception as e:
        logger.exception(f"获取价格失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取价格失败: {e}")


@router.get("/24hr/{symbol}")
async def get_24hr_ticker(symbol: str, current_user: User = Depends(get_current_active_user)):
    """获取24小时价格变动"""
    try:
        async with BinanceService() as binance_service:
            async with WeightContext("get_24hr_ticker"):
                ticker = await binance_service.get_24hr_ticker(symbol)

            return {
                "symbol": ticker["symbol"],
                "lastPrice": _format_price(float(ticker.get("lastPrice", 0))),
                "priceChange": _format_price(float(ticker.get("priceChange", 0))),
                "priceChangePercent": float(ticker.get("priceChangePercent", 0)),
                "weighted_avg_price": _format_price(float(ticker.get("weightedAvgPrice", 0))),
                "prev_close_price": _format_price(float(ticker.get("prevClosePrice", ticker.get("lastPrice", 0)))),
                "last_qty": float(ticker.get("lastQty", 0)),
                "bid_price": _format_price(float(ticker.get("bidPrice", 0))),
                "ask_price": _format_price(float(ticker.get("askPrice", 0))),
                "open_price": _format_price(float(ticker.get("openPrice", 0))),
                "highPrice": _format_price(float(ticker.get("highPrice", 0))),
                "lowPrice": _format_price(float(ticker.get("lowPrice", 0))),
                "volume": float(ticker.get("volume", 0)),
                "quote_volume": float(ticker.get("quoteVolume", 0)),
                "open_time": datetime.fromtimestamp(ticker.get("openTime", 0) / 1000),
                "close_time": datetime.fromtimestamp(ticker.get("closeTime", 0) / 1000),
                "count": ticker.get("count", 0),
            }

    except Exception as e:
        logger.exception(f"获取24小时数据失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取24小时数据失败: {e}")


@router.get("/symbols")
async def get_active_symbols(
    current_user: User = Depends(get_current_active_user), db: AsyncSession = Depends(get_async_db)
):
    """获取活跃交易对列表"""
    try:
        result = await db.execute(select(TradingSymbol).where(TradingSymbol.is_active == True))
        symbols = result.scalars().all()

        return [
            {
                "symbol": symbol.symbol,
                "base_asset": symbol.base_asset,
                "quote_asset": symbol.quote_asset,
                "min_qty": symbol.min_qty,
                "max_qty": symbol.max_qty,
                "step_size": symbol.step_size,
                "min_price": symbol.min_price,
                "max_price": symbol.max_price,
                "tick_size": symbol.tick_size,
            }
            for symbol in symbols
        ]

    except Exception as e:
        logger.exception(f"获取交易对列表失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取交易对列表失败: {e}")
