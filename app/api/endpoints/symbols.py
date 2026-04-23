"""
交易对管理API
"""
import asyncio
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import List
from app.core.database import get_async_db
from app.models.models import TradingSymbol, User, SystemConfig
from app.models.schemas import TradingSymbol as TradingSymbolSchema, TradingSymbolCreate, TradingSymbolUpdate
from app.core.rate_limiter_integration import WeightContext
from app.api.endpoints.auth import get_current_admin_user, get_current_active_user
from app.services.binance.trading_service import BinanceService
from app.utils.logger import setup_logger

logger = setup_logger(__name__)

router = APIRouter()

async def update_monitored_symbols(db: AsyncSession):
    try:
        result = await db.execute(select(TradingSymbol).where(TradingSymbol.is_active == True))
        symbols = result.scalars().all()
        symbol_list = [s.symbol for s in symbols]

        config_result = await db.execute(
            select(SystemConfig).where(SystemConfig.config_key == 'monitored_symbols')
        )
        config = config_result.scalar_one_or_none()

        if not config:
            config = SystemConfig(
                config_key='monitored_symbols',
                config_value=','.join(symbol_list),
                config_type='string',
                description='监控的交易对列表（逗号分隔）'
            )
            db.add(config)
            logger.info(f"创建监控配置: {','.join(symbol_list)}")
        else:
            old_value = config.config_value
            config.config_value = ','.join(symbol_list)
            logger.info(f"更新监控配置: {old_value} -> {','.join(symbol_list)}")

        await db.commit()
        return symbol_list

    except Exception as e:
        await db.rollback()
        logger.exception(f"更新监控配置失败: {e}")
        raise

@router.get("/", response_model=List[TradingSymbolSchema])
async def get_symbols(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):
    result = await db.execute(select(TradingSymbol).where(TradingSymbol.is_active == True))
    symbols = result.scalars().all()
    return symbols

@router.post("/", response_model=TradingSymbolSchema)
async def create_symbol(
    symbol: TradingSymbolCreate,
    current_user: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    existing_active_result = await db.execute(
        select(TradingSymbol).where(
            TradingSymbol.symbol == symbol.symbol,
            TradingSymbol.is_active == True
        )
    )
    existing_active_symbol = existing_active_result.scalar_one_or_none()
    if existing_active_symbol:
        raise HTTPException(status_code=400, detail="交易对已存在")

    existing_inactive_result = await db.execute(
        select(TradingSymbol).where(
            TradingSymbol.symbol == symbol.symbol,
            TradingSymbol.is_active == False
        )
    )
    existing_inactive_symbol = existing_inactive_result.scalar_one_or_none()

    if existing_inactive_symbol:
        existing_inactive_symbol.is_active = True
        existing_inactive_symbol.base_asset = symbol.base_asset
        existing_inactive_symbol.quote_asset = symbol.quote_asset
        await db.commit()
        await db.refresh(existing_inactive_symbol)

        # 更新监控列表配置
        try:
            await update_monitored_symbols(db)
        except Exception as e:
            logger.warning(f"更新监控列表失败: {e}")

        return existing_inactive_symbol

    async with BinanceService() as binance_service:
        async with WeightContext('get_symbol_info'):
            symbol_info = await binance_service.get_symbol_info(symbol.symbol)
        if not symbol_info:
            raise HTTPException(status_code=400, detail="交易对不存在或无效")

        filters = symbol_info.get('filters', [])
        lot_size_filter = next((f for f in filters if f['filterType'] == 'LOT_SIZE'), {})
        price_filter = next((f for f in filters if f['filterType'] == 'PRICE_FILTER'), {})

        db_symbol = TradingSymbol(
            symbol=symbol.symbol,
            base_asset=symbol.base_asset,
            quote_asset=symbol.quote_asset,
            min_qty=float(lot_size_filter.get('minQty', 0)),
            max_qty=float(lot_size_filter.get('maxQty', 0)),
            step_size=float(lot_size_filter.get('stepSize', 0)),
            min_price=float(price_filter.get('minPrice', 0)),
            max_price=float(price_filter.get('maxPrice', 0)),
            tick_size=float(price_filter.get('tickSize', 0))
        )

        db.add(db_symbol)
        await db.commit()
        await db.refresh(db_symbol)

        # 更新监控列表配置
        try:
            await update_monitored_symbols(db)
        except Exception as e:
            logger.warning(f"更新监控列表失败: {e}")

        return db_symbol

@router.put("/{symbol_id}", response_model=TradingSymbolSchema)
async def update_symbol(
    symbol_id: int,
    symbol_update: TradingSymbolUpdate,
    current_user: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    result = await db.execute(select(TradingSymbol).where(TradingSymbol.id == symbol_id))
    symbol = result.scalar_one_or_none()
    if not symbol:
        raise HTTPException(status_code=404, detail="交易对不存在")

    old_is_active = symbol.is_active

    for field, value in symbol_update.model_dump(exclude_unset=True).items():
        setattr(symbol, field, value)

    await db.commit()
    await db.refresh(symbol)

    # 如果激活状态改变，更新监控列表配置
    if old_is_active != symbol.is_active:
        try:
            await update_monitored_symbols(db)
        except Exception as e:
            logger.warning(f"更新监控列表失败: {e}")

    return symbol

@router.delete("/{symbol_id}")
async def delete_symbol(
    symbol_id: int,
    current_user: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    result = await db.execute(select(TradingSymbol).where(TradingSymbol.id == symbol_id))
    symbol = result.scalar_one_or_none()
    if not symbol:
        raise HTTPException(status_code=404, detail="交易对不存在")

    symbol_name = symbol.symbol

    symbol.is_active = False
    await db.commit()

    # 后台清理任务
    async def cleanup_tasks():
        try:
            # 需要新开一个db session
            from app.core.database import AsyncSessionLocal
            async with AsyncSessionLocal() as cleanup_db:
                await update_monitored_symbols(cleanup_db)
                logger.info(f"已从监控列表中移除: {symbol_name}")
        except Exception as e:
            logger.exception(f"删除币对后台清理失败: {e}")
    asyncio.create_task(cleanup_tasks())

    return {"message": "交易对删除成功"}

@router.post("/{symbol}/validate")
async def validate_symbol(
    symbol: str,
    current_user: User = Depends(get_current_admin_user)
):
    try:
        async with BinanceService() as binance_service:
            async with WeightContext('get_symbol_info'):
                symbol_info = await binance_service.get_symbol_info(symbol)
            
            if symbol_info:
                return {
                    "valid": True,
                    "symbol_info": {
                        "symbol": symbol_info['symbol'],
                        "baseAsset": symbol_info['baseAsset'],
                        "quoteAsset": symbol_info['quoteAsset'],
                        "status": symbol_info['status']
                    }
                }
            else:
                return {"valid": False, "message": "交易对不存在"}
                
    except Exception as e:
        return {"valid": False, "message": f"验证失败: {e}"}
