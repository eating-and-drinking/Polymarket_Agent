"""
币印 Coinift API - 交易员数据接口

提供从币印平台获取的交易员数据。
"""
from fastapi import APIRouter, HTTPException, Query, Depends, Request
from typing import Optional, List
from pydantic import BaseModel, Field, field_validator, ConfigDict
from app.services.coinift import get_coinift_service
from app.services.coinift.client import CoiniftService
from app.utils.logger import setup_logger
from app.models.hyperliquid_models import HLUser, CoiniftOperationLog
from app.core.database import get_async_db
from app.core.config import settings
from app.api.endpoints.hyperliquid_auth import get_current_hl_user_optional, get_current_hl_user
from app.api.responses import ApiListResponse
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

logger = setup_logger(__name__)
router = APIRouter()


# ==================== 请求模型 ====================

class BankerRequest(BaseModel):
    """交易员数据请求"""
    coinSymbol: str = Field(..., min_length=1, description="币种，如 BTC")
    tradingType: str = Field(default="realtime", description="交易类型")

    @field_validator("tradingType")
    @classmethod
    def validate_trading_type(cls, v):
        if v not in CoiniftService.VALID_TRADING_TYPES:
            raise ValueError(f"tradingType 无效，支持的值: {', '.join(CoiniftService.VALID_TRADING_TYPES)}")
        return v


class WarRoomRequest(BaseModel):
    """战斗室数据请求"""
    coinSymbol: str = Field(..., min_length=1, description="币种，如 BTC")
    timeframe: str = Field(default="15min", description="时间周期")

    @field_validator("timeframe")
    @classmethod
    def validate_timeframe(cls, v):
        if v not in CoiniftService.VALID_TIMEFRAMES:
            raise ValueError(f"timeframe 无效，支持的值: {', '.join(CoiniftService.VALID_TIMEFRAMES)}")
        return v


# ==================== 响应模型 ====================

class OperationLogResponse(BaseModel):
    """操作日志响应"""
    id: int
    operation_type: str
    coin_symbol: str
    result_status: str
    result_message: Optional[str] = None
    created_at: str

    model_config = ConfigDict(from_attributes=True)


# ==================== 辅助函数 ====================

def _handle_service_error(e: Exception, action: str) -> HTTPException:
    """统一处理服务异常"""
    logger.exception(f"{action}失败: {e}")
    error_msg = str(e)
    if "不能为空" in error_msg or "无效" in error_msg or "必须在" in error_msg:
        return HTTPException(status_code=422, detail=error_msg)
    return HTTPException(status_code=500, detail=f"{action}失败: {error_msg}")


async def _save_operation_log(
    db: AsyncSession,
    user_id: int,
    operation_type: str,
    coin_symbol: str,
    request_params: dict,
    result_status: str,
    result_message: Optional[str] = None,
    result_data: Optional[dict] = None,
    ip_address: Optional[str] = None
):
    """保存操作日志"""
    try:
        log = CoiniftOperationLog(
            user_id=user_id,
            operation_type=operation_type,
            coin_symbol=coin_symbol,
            request_params=request_params,
            result_status=result_status,
            result_message=result_message,
            result_data=result_data,
            ip_address=ip_address
        )
        db.add(log)
        await db.commit()
    except Exception as e:
        logger.exception(f"保存操作日志失败: {e}")
        await db.rollback()


# ==================== API 接口 ====================


@router.post("/banker")
async def get_banker(
    data: BankerRequest,
    request: Request,
    db: AsyncSession = Depends(get_async_db),
    current_user: Optional[HLUser] = Depends(get_current_hl_user_optional)
):
    """
    获取交易员数据

    - **coinSymbol**: 币种，如 "BTC"（必填）
    - **tradingType**: 交易类型，默认 "realtime"，可选 "intraday", "longterm"
    """
    # 检查服务开关
    if not settings.COINIFT_ENABLED:
        raise HTTPException(status_code=400, detail="Coinift 服务已关闭")

    # 获取 IP 地址
    ip_address = request.client.host if request.client else None

    # 保存请求参数
    request_params = {
        "coinSymbol": data.coinSymbol,
        "tradingType": data.tradingType
    }

    try:
        service = get_coinift_service()
        result = await service.get_banker(
            coinSymbol=data.coinSymbol,
            tradingType=data.tradingType
        )

        # 如果返回超时，修改 message 提示用户
        # 如果返回超时，修改 data 中的 message 提示用户
        if result.get("data", {}).get("status") == "timeout":
            result["data"]["message"] = "该币庄家不在场，代表大资金未进场，不建议您此刻入场交易"

        # 只有登录用户才保存日志
        if current_user:
            await _save_operation_log(
                db=db,
                user_id=current_user.id,
                operation_type="banker",
                coin_symbol=data.coinSymbol,
                request_params=request_params,
                result_status="success",
                result_message=result.get("data", {}).get("message"),  # 从 data 中获取 message
                result_data={"trader_count": len(result.get("data", []))} if result.get("success") else None,
                ip_address=ip_address
            )

        return result
    except ValueError as e:
        # 只有登录用户才保存日志
        if current_user:
            await _save_operation_log(
                db=db,
                user_id=current_user.id,
                operation_type="banker",
                coin_symbol=data.coinSymbol,
                request_params=request_params,
                result_status="failed",
                result_message=str(e),
                ip_address=ip_address
            )
        raise _handle_service_error(e, "获取交易员数据")
    except Exception as e:
        # 外部接口调用失败，不保存历史记录
        raise _handle_service_error(e, "获取交易员数据")


@router.get("/alerts")
async def get_alerts(
    page: int = Query(default=1, ge=1, description="页码"),
    pageSize: int = Query(default=20, ge=1, le=100, description="每页数量"),
    alertType: Optional[str] = Query(default=None, description="报警类型: long/short"),
    coinSymbol: Optional[str] = Query(default=None, description="币种，如 BTC"),
):
    """
    获取报警列表

    - **page**: 页码，默认 1
    - **pageSize**: 每页数量，默认 20，最大 100
    - **alertType**: 报警类型，可选 "long" 或 "short"
    - **coinSymbol**: 币种，如 "BTC"
    """
    # 检查服务开关
    if not settings.COINIFT_ENABLED:
        raise HTTPException(status_code=400, detail="Coinift 服务已关闭")

    try:
        service = get_coinift_service()
        result = await service.get_alerts(
            page=page,
            pageSize=pageSize,
            alertType=alertType,
            coinSymbol=coinSymbol,
        )
        return result
    except ValueError as e:
        raise _handle_service_error(e, "获取报警列表")
    except Exception as e:
        raise _handle_service_error(e, "获取报警列表")


@router.post("/war-room")
async def get_war_room(
    data: WarRoomRequest,
    request: Request,
    db: AsyncSession = Depends(get_async_db),
    current_user: Optional[HLUser] = Depends(get_current_hl_user_optional)
):
    """
    获取战斗室数据

    - **coinSymbol**: 币种，如 "BTC"（必填）
    - **timeframe**: 时间周期，默认 "15min"，可选 "1h", "4h"
    """
    # 检查服务开关
    if not settings.COINIFT_ENABLED:
        raise HTTPException(status_code=400, detail="Coinift 服务已关闭")

    # 获取 IP 地址
    ip_address = request.client.host if request.client else None

    # 保存请求参数
    request_params = {
        "coinSymbol": data.coinSymbol,
        "timeframe": data.timeframe
    }

    try:
        service = get_coinift_service()
        result = await service.get_war_room(
            coinSymbol=data.coinSymbol,
            timeframe=data.timeframe
        )

        # 只有登录用户才保存日志
        if current_user:
            # war-room 返回的 data 是对象，包含 bullishZones/bearishZones 等
            await _save_operation_log(
                db=db,
                user_id=current_user.id,
                operation_type="war_room",
                coin_symbol=data.coinSymbol,
                request_params=request_params,
                result_status="success",
                result_message=str(result.get("data")) if result.get("success") else None,
                ip_address=ip_address
            )

        return result
    except ValueError as e:
        # 只有登录用户才保存日志
        if current_user:
            await _save_operation_log(
                db=db,
                user_id=current_user.id,
                operation_type="war_room",
                coin_symbol=data.coinSymbol,
                request_params=request_params,
                result_status="failed",
                result_message=str(e),
                ip_address=ip_address
            )
        raise _handle_service_error(e, "获取战斗室数据")
    except Exception as e:
        # 外部接口调用失败，不保存历史记录
        raise _handle_service_error(e, "获取战斗室数据")


# ==================== 历史记录查询接口 ====================

@router.get("/history", response_model=ApiListResponse[OperationLogResponse])
async def get_operation_history(
    operation_type: Optional[str] = Query(default=None, description="操作类型: banker, war_room"),
    limit: int = Query(default=5, ge=1, le=50, description="返回数量，默认5条，最大50条"),
    offset: int = Query(default=0, ge=0, description="偏移量，默认0，用于分页"),
    db: AsyncSession = Depends(get_async_db),
    current_user: Optional[HLUser] = Depends(get_current_hl_user_optional)
):
    """
    获取当前用户的操作历史记录

    - **operation_type**: 操作类型，可选 "banker" 或 "war_room"
    - **limit**: 返回数量，默认 5 条，最大 50 条
    - **offset**: 偏移量，默认 0，用于分页
    """
    # 未登录用户返回空列表
    if not current_user:
        return ApiListResponse(
            data=[],
            total=0,
            limit=limit
        )

    # 构建基础查询
    base_filter = CoiniftOperationLog.user_id == current_user.id
    if operation_type:
        base_filter = (base_filter) & (CoiniftOperationLog.operation_type == operation_type)

    # 获取总数
    count_result = await db.execute(
        select(func.count()).select_from(CoiniftOperationLog).where(base_filter)
    )
    total = count_result.scalar() or 0

    # 按时间倒序排列，默认返回5条
    logs_result = await db.execute(
        select(CoiniftOperationLog)
        .where(base_filter)
        .order_by(CoiniftOperationLog.created_at.desc())
        .offset(offset)
        .limit(limit)
    )
    logs = logs_result.scalars().all()

    data = [
        OperationLogResponse(
            id=log.id,
            operation_type=log.operation_type,
            coin_symbol=log.coin_symbol,
            result_status=log.result_status,
            result_message=log.result_message,
            created_at=log.created_at.isoformat() if log.created_at else ""
        )
        for log in logs
    ]

    return ApiListResponse(
        data=data,
        total=total,
        limit=limit
    )
