"""
Hyperliquid 行情页 API - 行情页面

自选合约和用户持仓接口（关联 HLUser）
"""

import asyncio
import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.endpoints.hyperliquid_auth import HLUser, get_current_hl_user
from app.api.responses import ApiListResponse
from app.core.database import get_db
from app.core.rate_limiter_integration import WeightContext
from app.core.redis_client import redis_client
from app.models.models import TradingAccount
from app.models.schemas import PositionData, UserFavoritesCreate, UserFavoritesResponse
from app.models.user_favorites import UserFavorite
from app.services.binance.trading_service import BinanceService
from app.utils.logger import setup_logger


def _get_binance_service():
    """延迟导入避免循环依赖"""
    from app import main

    return main.binance_service


logger = setup_logger(__name__)
router = APIRouter()


@router.get("/positions", response_model=ApiListResponse[PositionData])
async def get_user_positions(current_user: HLUser = Depends(get_current_hl_user), db: Session = Depends(get_db)):
    """
    获取用户所有持仓（简化版 - 只返回有持仓的币种）
    调用币安签名 API 获取用户所有账户的持仓
    """
    binance_service = _get_binance_service()

    # 1. 首先检查用户是否在 HLUser 表中绑定了 binance API
    accounts_data = []
    if current_user.has_binance_config and current_user.binance_api_key and current_user.binance_api_secret:
        accounts_data.append(
            {
                "api_key": current_user.binance_api_key,
                "secret_key": current_user.binance_api_secret,
                "source": "hl_user",
            }
        )
        logger.info(f"从 HLUser 获取到 API Key: user_id={current_user.id}")

    # 2. 同时查询 TradingAccount 表
    trading_accounts = (
        db.query(TradingAccount)
        .filter(
            ((TradingAccount.team_leader_id == current_user.id) | (TradingAccount.user_id == current_user.id)),
            TradingAccount.is_active == True,
        )
        .all()
    )

    for acc in trading_accounts:
        accounts_data.append(
            {
                "api_key": acc.api_key,
                "secret_key": acc.secret_key,
                "account_name": acc.account_name,
                "source": "trading_account",
            }
        )
        logger.info(f"从 TradingAccount 获取到 API Key: account_id={acc.id}, user_id={current_user.id}")

    if not accounts_data:
        return ApiListResponse(data=[], total=0)

    async def fetch_account_positions(account_info: dict):
        try:
            async with WeightContext("get_all_positions"):
                positions = await binance_service.get_all_positions(
                    api_key=account_info["api_key"], secret_key=account_info["secret_key"]
                )
            return {
                "account_id": account_info.get("account_name", account_info.get("source", "unknown")),
                "status": "success",
                "positions": positions,
            }
        except Exception as e:
            logger.warning(f"获取账号 {account_info.get('account_name', account_info.get('source'))} 持仓失败: {e}")
            return {
                "account_id": account_info.get("account_name", "unknown"),
                "status": "error",
                "error": str(e),
                "positions": [],
            }

    # 并行获取所有账号持仓
    tasks = [fetch_account_positions(acc) for acc in accounts_data]
    results = await asyncio.gather(*tasks)

    # 聚合所有持仓（只保留有持仓的币种）
    all_positions = []
    symbols_with_positions = []
    for result in results:
        if result["status"] == "success":
            for pos in result["positions"]:
                # 只返回有持仓的币种（positionAmt != 0）
                if pos.get("positionAmt", 0) != 0:
                    symbol = pos.get("symbol", "")
                    # 简化格式，移除账号信息
                    simplified_pos = {
                        "symbol": symbol,
                        "positionAmt": float(pos.get("positionAmt", 0)),
                        "entryPrice": float(pos.get("entryPrice", 0)),
                        "markPrice": float(pos.get("markPrice", 0)),
                        "unRealizedProfit": float(pos.get("unRealizedProfit", 0)),
                        "liquidationPrice": float(pos.get("liquidationPrice", 0)) if pos.get("liquidationPrice") else 0,
                        "leverage": int(pos.get("leverage", 20)),
                        "side": pos.get("side", "LONG"),
                        "marginType": pos.get("marginType", "CROSSED"),
                        "kline_24h": [],  # 预留，稍后填充
                    }
                    all_positions.append(simplified_pos)
                    symbols_with_positions.append(symbol)

    # 获取持仓币种的24小时K线数据
    if symbols_with_positions:
        try:
            async with BinanceService() as binance_service:
                kline_data = {}
                for symbol in symbols_with_positions:
                    try:
                        klines = await binance_service.get_klines(symbol, "1h", 24)
                        closes = [float(k[4]) for k in klines]
                        kline_data[symbol] = closes
                    except Exception as e:
                        logger.warning(f"获取持仓 {symbol} K线失败: {e}")
                        kline_data[symbol] = []

                # 将K线数据填充到持仓数据中
                for pos in all_positions:
                    pos["kline_24h"] = kline_data.get(pos["symbol"], [])
        except Exception as e:
            logger.exception(f"获取持仓K线失败: {e}")

    return ApiListResponse(data=all_positions, total=len(all_positions))


@router.get("/favorites")
async def get_user_favorites(
    type: str = Query(..., description="交易对类型: futures 或 spot"),
    sort_by: Optional[str] = Query(
        None, description="排序字段: price | change_percent | kline_change | price_range | volume"
    ),
    order: Optional[str] = Query("desc", description="排序方向: asc | desc"),
    current_user: HLUser = Depends(get_current_hl_user),
    db: Session = Depends(get_db),
):
    """
    获取用户自选交易对列表（包含行情数据）
    """
    if type not in ["futures", "spot"]:
        raise HTTPException(status_code=400, detail="type 必须是 futures 或 spot")

    # 尝试从缓存获取 (30分钟缓存)
    cache_key = f"favorites:hl_user:{current_user.id}:type:{type}:sort:{sort_by}:order:{order}"
    try:
        cached_result = await redis_client.get(cache_key)
        if cached_result is not None:
            logger.debug(f"从缓存返回自选数据: {cache_key}")
            return cached_result
    except Exception as e:
        logger.warning(f"缓存获取失败，降级到数据库查询: {e}")

    # 查询用户自选 (关联 HLUser)
    favorite = (
        db.query(UserFavorite)
        .filter(UserFavorite.hl_user_id == current_user.id, UserFavorite.symbol_type == type)
        .first()
    )

    if favorite:
        try:
            symbols = json.loads(favorite.symbols)
        except (json.JSONDecodeError, TypeError):
            symbols = []
    else:
        symbols = []

    # 如果有自选交易对，获取行情数据
    market_data = []
    if symbols:
        # 按平台分组
        binance_symbols = []
        okx_symbols = []

        for item in symbols:
            symbol = item.get("symbol") if isinstance(item, dict) else item
            platform = item.get("platform", "binance") if isinstance(item, dict) else "binance"

            if platform == "okx":
                okx_symbols.append(symbol)
            else:
                binance_symbols.append(symbol)

        from app.services.binance.trading_service import BinanceService
        from app.services.okx.market_service import OKXMarketService

        try:
            # 获取 Binance 行情
            if binance_symbols:
                async with BinanceService() as binance_service:
                    for symbol in binance_symbols:
                        try:
                            ticker = await binance_service.get_24hr_ticker(symbol)
                            klines = await binance_service.get_klines(symbol, "1h", 24)
                            closes = [float(k[4]) for k in klines]

                            market_data.append(
                                {
                                    "symbol": symbol,
                                    "platform": "binance",
                                    "lastPrice": ticker.get("lastPrice", "0"),
                                    "priceChangePercent": ticker.get("priceChangePercent", "0"),
                                    "highPrice": ticker.get("highPrice", "0"),
                                    "lowPrice": ticker.get("lowPrice", "0"),
                                    "volume": ticker.get("volume", "0"),
                                    "quoteVolume": ticker.get("quoteVolume", "0"),
                                    "kline_24h": closes,
                                }
                            )
                        except Exception as e:
                            logger.warning(f"获取 Binance {symbol} 行情失败: {e}")
                            market_data.append(
                                {
                                    "symbol": symbol,
                                    "platform": "binance",
                                    "lastPrice": "0",
                                    "priceChangePercent": "0",
                                    "highPrice": "0",
                                    "lowPrice": "0",
                                    "volume": "0",
                                    "quoteVolume": "0",
                                    "kline_24h": [],
                                }
                            )

            # 获取 OKX 行情
            if okx_symbols:
                okx_service = OKXMarketService()
                try:
                    for symbol in okx_symbols:
                        try:
                            ticker = await okx_service.get_24hr_ticker(symbol)
                            klines = await okx_service.get_klines(symbol, "1h", 24)
                            closes = [float(k[4]) for k in klines]

                            market_data.append(
                                {
                                    "symbol": symbol,
                                    "platform": "okx",
                                    "lastPrice": ticker.get("lastPrice", "0"),
                                    "priceChangePercent": ticker.get("priceChangePercent", "0"),
                                    "highPrice": ticker.get("highPrice", "0"),
                                    "lowPrice": ticker.get("lowPrice", "0"),
                                    "volume": ticker.get("volume", "0"),
                                    "quoteVolume": ticker.get("quoteVolume", "0"),
                                    "kline_24h": closes,
                                }
                            )
                        except Exception as e:
                            logger.warning(f"获取 OKX {symbol} 行情失败: {e}")
                            market_data.append(
                                {
                                    "symbol": symbol,
                                    "platform": "okx",
                                    "lastPrice": "0",
                                    "priceChangePercent": "0",
                                    "highPrice": "0",
                                    "lowPrice": "0",
                                    "volume": "0",
                                    "quoteVolume": "0",
                                    "kline_24h": [],
                                }
                            )
                finally:
                    await okx_service.close()

        except Exception as e:
            logger.exception(f"获取自选行情失败: {e}")

    # 排序逻辑
    if sort_by and market_data:
        # 计算 kline_change（首尾价差）
        for item in market_data:
            klines = item.get("kline_24h", [])
            if len(klines) >= 2:
                item["kline_change"] = klines[-1] - klines[0]
            else:
                item["kline_change"] = 0

        # 排序
        reverse = order == "desc"
        if sort_by == "price":
            market_data.sort(key=lambda x: float(x.get("lastPrice", 0)), reverse=reverse)
        elif sort_by == "change_percent":
            market_data.sort(key=lambda x: float(x.get("priceChangePercent", 0)), reverse=reverse)
        elif sort_by == "kline_change":
            market_data.sort(key=lambda x: float(x.get("kline_change", 0)), reverse=reverse)
        elif sort_by == "price_range":
            market_data.sort(key=lambda x: float(x.get("highPrice", 0)) - float(x.get("lowPrice", 0)), reverse=reverse)
        elif sort_by == "volume":
            market_data.sort(key=lambda x: float(x.get("quoteVolume", 0)), reverse=reverse)

    # 返回包含行情数据的响应
    result = {"type": type, "symbols": symbols, "hl_user_id": current_user.id, "market_data": market_data}

    # 存入缓存 (30分钟)
    try:
        await redis_client.set(cache_key, result, ex=1800)
        logger.debug(f"自选数据已缓存: {cache_key}")
    except Exception as e:
        logger.warning(f"缓存存储失败: {e}")

    return result


@router.post("/favorites", response_model=UserFavoritesResponse)
async def save_user_favorites(
    data: UserFavoritesCreate, current_user: HLUser = Depends(get_current_hl_user), db: Session = Depends(get_db)
):
    """
    保存用户自选交易对（全量覆盖）
    前端传来的 symbols 是全量覆盖，后端直接替换
    """
    # 查询是否已存在 (关联 HLUser)
    favorite = (
        db.query(UserFavorite)
        .filter(UserFavorite.hl_user_id == current_user.id, UserFavorite.symbol_type == data.type)
        .first()
    )

    symbols_json = json.dumps(data.symbols)

    if favorite:
        # 更新现有记录
        favorite.symbols = symbols_json
        logger.info(f"HL用户 {current_user.id} 更新自选 {data.type}: {data.symbols}")
    else:
        # 创建新记录
        favorite = UserFavorite(hl_user_id=current_user.id, symbol_type=data.type, symbols=symbols_json)
        db.add(favorite)
        logger.info(f"HL用户 {current_user.id} 创建自选 {data.type}: {data.symbols}")

    try:
        db.commit()
        db.refresh(favorite)
    except IntegrityError as e:
        db.rollback()
        logger.exception(f"保存用户自选失败: {e}")
        raise HTTPException(status_code=500, detail="保存失败")

    # 清除该用户该类型的所有缓存
    try:
        cache_key = f"favorites:hl_user:{current_user.id}:type:{data.type}:"
        # 删除该用户该类型的所有缓存变体
        for sort_by in [None, "price", "change_percent", "kline_change", "price_range", "volume"]:
            for order in ["asc", "desc"]:
                key = f"favorites:hl_user:{current_user.id}:type:{data.type}:sort:{sort_by}:order:{order}"
                await redis_client.delete(key)
        logger.debug(f"已清除用户自选缓存: {cache_key}")
    except Exception as e:
        logger.warning(f"缓存清除失败: {e}")

    return UserFavoritesResponse(hl_user_id=current_user.id, type=data.type, symbols=data.symbols)
