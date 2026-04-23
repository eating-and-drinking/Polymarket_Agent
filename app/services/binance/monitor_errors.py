"""币安监控服务错误类型定义

错误分类（基于币安官方文档）：
https://developers.binance.com/docs/zh-CN/derivatives/usds-margined-futures/error-code

处理策略：
- RECOVERABLE: 可恢复错误，自动重连
- NON_RECOVERABLE: 不可恢复错误，停止监控并通知用户
- TEMPORARY: 临时错误，暂停后继续
"""

from enum import Enum


class BinanceErrorCode(int, Enum):
    """币安错误码（官方文档定义）"""

    # ==================== 网络/连接错误 (1xxx) ====================
    UNKNOWN = -1000
    DISCONNECTED = -1001
    UNAUTHORIZED = -1002
    TOO_MANY_REQUESTS = -1003
    UNEXPECTED_RESP = -1006
    TIMEOUT = -1007
    REQUEST_THROTTLED = -1008

    # ==================== API Key 错误 (2xxx) ====================
    BAD_API_KEY_FMT = -2014
    REJECTED_MBX_KEY = -2015
    API_KEYS_LOCKED = -2017
    BALANCE_NOT_SUFFICIENT = -2018
    MARGIN_NOT_SUFFICIENT = -2019
    USER_IN_LIQUIDATION = -2023

    # ==================== 权限错误 (4xxx) ====================
    REDUCE_ONLY_ORDER_PERMISSION = -4087
    NO_PLACE_ORDER_PERMISSION = -4088
    REDUCE_ONLY_MARGIN_CHECK_FAILED = -4118
    ADJUST_LEVERAGE_KYC_LIMIT = -4206

    # ==================== 其他错误 ====================
    INVALID_API_KEY_TYPE = -4056
    INVALID_RSA_PUBLIC_KEY = -4057
    INACTIVE_ACCOUNT = -4109

    # ==================== 限流/风控 (4xxx) ====================
    TRADING_QUANTITATIVE_RULE = -4400
    LARGE_POSITION_SYM_RULE = -4401
    COMPLIANCE_BLACK_SYMBOL_RESTRICTION = -4402
    ADJUST_LEVERAGE_COMPLIANCE_FAILED = -4403


class BinanceMonitorErrorType(str, Enum):
    """币安监控错误类型（内部使用）"""

    # ==================== 可恢复错误（自动重连）====================
    NETWORK_ERROR = "NETWORK_ERROR"  # 网络错误
    WEBSOCKET_CLOSED = "WEBSOCKET_CLOSED"  # WebSocket 连接关闭
    HEARTBEAT_TIMEOUT = "HEARTBEAT_TIMEOUT"  # 心跳超时
    LISTEN_KEY_EXPIRED = "LISTEN_KEY_EXPIRED"  # listenKey 过期（预期行为）
    SERVER_ERROR = "SERVER_ERROR"  # 服务器错误 (5xx)
    TIMEOUT = "TIMEOUT"  # 请求超时
    UNKNOWN = "UNKNOWN"  # 未知错误

    # ==================== 临时错误（暂停后继续）====================
    RATE_LIMITED = "RATE_LIMITED"  # 限流 (-1003, -1008, -4400, -4401)
    INSUFFICIENT_BALANCE = "INSUFFICIENT_BALANCE"  # 余额不足 (-2018)
    COMPLIANCE_RESTRICTION = "COMPLIANCE_RESTRICTION"  # 合规限制 (-4402, -4403)

    # ==================== 不可恢复错误（停止监控）====================
    BAD_API_KEY_FMT = "BAD_API_KEY_FMT"  # API Key 格式无效 (-2014)
    INVALID_API_KEY = "INVALID_API_KEY"  # 无效 API Key (-2015, -4056, -4057)
    API_KEY_LOCKED = "API_KEY_LOCKED"  # API Key 被锁定 (-2017)
    UNAUTHORIZED = "UNAUTHORIZED"  # 无权限 (-1002)
    NO_PLACE_ORDER_PERMISSION = "NO_PLACE_ORDER_PERMISSION"  # 无下单权限 (-4088)
    ACCOUNT_INACTIVE = "ACCOUNT_INACTIVE"  # 账户归档 (-4109)
    ACCOUNT_IN_LIQUIDATION = "ACCOUNT_IN_LIQUIDATION"  # 账户强平中 (-2023)


class BinanceMonitorErrorCategory(str, Enum):
    """错误类别"""
    RECOVERABLE = "recoverable"  # 可恢复
    NON_RECOVERABLE = "non_recoverable"  # 不可恢复
    TEMPORARY = "temporary"  # 临时


# 错误码到错误类型的映射
BINANCE_CODE_TO_ERROR_TYPE = {
    # 网络/连接错误 -> 可恢复
    BinanceErrorCode.UNKNOWN: BinanceMonitorErrorType.UNKNOWN,
    BinanceErrorCode.DISCONNECTED: BinanceMonitorErrorType.NETWORK_ERROR,
    BinanceErrorCode.TIMEOUT: BinanceMonitorErrorType.TIMEOUT,
    BinanceErrorCode.UNEXPECTED_RESP: BinanceMonitorErrorType.NETWORK_ERROR,
    BinanceErrorCode.REQUEST_THROTTLED: BinanceMonitorErrorType.RATE_LIMITED,

    # API Key 错误 -> 不可恢复
    BinanceErrorCode.BAD_API_KEY_FMT: BinanceMonitorErrorType.BAD_API_KEY_FMT,
    BinanceErrorCode.REJECTED_MBX_KEY: BinanceMonitorErrorType.INVALID_API_KEY,
    BinanceErrorCode.API_KEYS_LOCKED: BinanceMonitorErrorType.API_KEY_LOCKED,
    BinanceErrorCode.INVALID_API_KEY_TYPE: BinanceMonitorErrorType.INVALID_API_KEY,
    BinanceErrorCode.INVALID_RSA_PUBLIC_KEY: BinanceMonitorErrorType.INVALID_API_KEY,

    # 账户状态错误
    BinanceErrorCode.BALANCE_NOT_SUFFICIENT: BinanceMonitorErrorType.INSUFFICIENT_BALANCE,
    BinanceErrorCode.MARGIN_NOT_SUFFICIENT: BinanceMonitorErrorType.INSUFFICIENT_BALANCE,
    BinanceErrorCode.USER_IN_LIQUIDATION: BinanceMonitorErrorType.ACCOUNT_IN_LIQUIDATION,
    BinanceErrorCode.INACTIVE_ACCOUNT: BinanceMonitorErrorType.ACCOUNT_INACTIVE,

    # 权限错误
    BinanceErrorCode.UNAUTHORIZED: BinanceMonitorErrorType.UNAUTHORIZED,
    BinanceErrorCode.NO_PLACE_ORDER_PERMISSION: BinanceMonitorErrorType.NO_PLACE_ORDER_PERMISSION,

    # 限流/风控 -> 临时
    BinanceErrorCode.TOO_MANY_REQUESTS: BinanceMonitorErrorType.RATE_LIMITED,
    BinanceErrorCode.TRADING_QUANTITATIVE_RULE: BinanceMonitorErrorType.RATE_LIMITED,
    BinanceErrorCode.LARGE_POSITION_SYM_RULE: BinanceMonitorErrorType.RATE_LIMITED,
    BinanceErrorCode.COMPLIANCE_BLACK_SYMBOL_RESTRICTION: BinanceMonitorErrorType.COMPLIANCE_RESTRICTION,
    BinanceErrorCode.ADJUST_LEVERAGE_COMPLIANCE_FAILED: BinanceMonitorErrorType.COMPLIANCE_RESTRICTION,
}


# 错误类型分类映射
ERROR_TYPE_CATEGORY = {
    # 可恢复错误
    BinanceMonitorErrorType.NETWORK_ERROR: BinanceMonitorErrorCategory.RECOVERABLE,
    BinanceMonitorErrorType.WEBSOCKET_CLOSED: BinanceMonitorErrorCategory.RECOVERABLE,
    BinanceMonitorErrorType.HEARTBEAT_TIMEOUT: BinanceMonitorErrorCategory.RECOVERABLE,
    BinanceMonitorErrorType.LISTEN_KEY_EXPIRED: BinanceMonitorErrorCategory.RECOVERABLE,
    BinanceMonitorErrorType.SERVER_ERROR: BinanceMonitorErrorCategory.RECOVERABLE,
    BinanceMonitorErrorType.TIMEOUT: BinanceMonitorErrorCategory.RECOVERABLE,
    BinanceMonitorErrorType.UNKNOWN: BinanceMonitorErrorCategory.RECOVERABLE,

    # 临时错误
    BinanceMonitorErrorType.RATE_LIMITED: BinanceMonitorErrorCategory.TEMPORARY,
    BinanceMonitorErrorType.INSUFFICIENT_BALANCE: BinanceMonitorErrorCategory.TEMPORARY,
    BinanceMonitorErrorType.COMPLIANCE_RESTRICTION: BinanceMonitorErrorCategory.TEMPORARY,

    # 不可恢复错误
    BinanceMonitorErrorType.BAD_API_KEY_FMT: BinanceMonitorErrorCategory.NON_RECOVERABLE,
    BinanceMonitorErrorType.INVALID_API_KEY: BinanceMonitorErrorCategory.NON_RECOVERABLE,
    BinanceMonitorErrorType.API_KEY_LOCKED: BinanceMonitorErrorCategory.NON_RECOVERABLE,
    BinanceMonitorErrorType.UNAUTHORIZED: BinanceMonitorErrorCategory.NON_RECOVERABLE,
    BinanceMonitorErrorType.NO_PLACE_ORDER_PERMISSION: BinanceMonitorErrorCategory.NON_RECOVERABLE,
    BinanceMonitorErrorType.ACCOUNT_INACTIVE: BinanceMonitorErrorCategory.NON_RECOVERABLE,
    BinanceMonitorErrorType.ACCOUNT_IN_LIQUIDATION: BinanceMonitorErrorCategory.NON_RECOVERABLE,
}


# 用户友好的错误消息
ERROR_USER_MESSAGES = {
    BinanceMonitorErrorType.BAD_API_KEY_FMT: "API Key 格式无效，请检查后重新输入",
    BinanceMonitorErrorType.INVALID_API_KEY: "API Key 无效，请检查 API Key 是否正确",
    BinanceMonitorErrorType.API_KEY_LOCKED: "API Key 已被锁定，请联系币安客服或重新创建",
    BinanceMonitorErrorType.UNAUTHORIZED: "API Key 无权限，请确保已开通行情读取权限",
    BinanceMonitorErrorType.NO_PLACE_ORDER_PERMISSION: "账户无下单权限，无法进行交易监控",
    BinanceMonitorErrorType.ACCOUNT_INACTIVE: "账户已归档，请转入任意资产激活账户",
    BinanceMonitorErrorType.ACCOUNT_IN_LIQUIDATION: "账户正处于强平模式，请先处理仓位",
    BinanceMonitorErrorType.RATE_LIMITED: "请求过于频繁，请稍后重试",
    BinanceMonitorErrorType.INSUFFICIENT_BALANCE: "账户余额不足，请充值后继续",
    BinanceMonitorErrorType.COMPLIANCE_RESTRICTION: "因合规限制，无法访问该服务",
}


def get_error_category(error_type: BinanceMonitorErrorType) -> BinanceMonitorErrorCategory:
    """获取错误类别"""
    return ERROR_TYPE_CATEGORY.get(error_type, BinanceMonitorErrorCategory.RECOVERABLE)


def is_recoverable_error(error_type: BinanceMonitorErrorType) -> bool:
    """判断是否为可恢复错误"""
    category = get_error_category(error_type)
    return category == BinanceMonitorErrorCategory.RECOVERABLE


def should_stop_monitoring(error_type: BinanceMonitorErrorType) -> bool:
    """判断是否应该停止监控"""
    category = get_error_category(error_type)
    return category == BinanceMonitorErrorCategory.NON_RECOVERABLE


def parse_binance_error_code(error_code: int) -> BinanceMonitorErrorType:
    """根据币安错误码解析错误类型"""
    try:
        code = BinanceErrorCode(error_code)
        return BINANCE_CODE_TO_ERROR_TYPE.get(code, BinanceMonitorErrorType.UNKNOWN)
    except ValueError:
        return BinanceMonitorErrorType.UNKNOWN


def get_user_message(error_type: BinanceMonitorErrorType) -> str:
    """获取用户友好的错误消息"""
    return ERROR_USER_MESSAGES.get(error_type, "发生未知错误，请稍后重试")


def parse_exception_error(exception: Exception) -> BinanceMonitorErrorType:
    """根据异常消息解析错误类型（兜底方案）"""
    error_msg = str(exception).lower()

    # WebSocket 关闭 - 必须在 "connection" 检查之前
    if "closed" in error_msg:
        return BinanceMonitorErrorType.WEBSOCKET_CLOSED

    # 网络错误
    if "connection" in error_msg:
        if "refused" in error_msg:
            return BinanceMonitorErrorType.NETWORK_ERROR
        return BinanceMonitorErrorType.NETWORK_ERROR

    # 超时错误
    if "timeout" in error_msg or "timed out" in error_msg:
        return BinanceMonitorErrorType.TIMEOUT

    # SSL 错误
    if "ssl" in error_msg:
        return BinanceMonitorErrorType.NETWORK_ERROR

    # API Key 相关
    if "api key" in error_msg or "apikey" in error_msg:
        if "format" in error_msg:
            return BinanceMonitorErrorType.BAD_API_KEY_FMT
        if "locked" in error_msg:
            return BinanceMonitorErrorType.API_KEY_LOCKED
        return BinanceMonitorErrorType.INVALID_API_KEY

    # 权限相关
    if "permission" in error_msg or "access" in error_msg or "unauthorized" in error_msg:
        return BinanceMonitorErrorType.UNAUTHORIZED

    # 账户状态
    if "frozen" in error_msg or "banned" in error_msg:
        return BinanceMonitorErrorType.ACCOUNT_INACTIVE
    if "liquidation" in error_msg or "liquidate" in error_msg:
        return BinanceMonitorErrorType.ACCOUNT_IN_LIQUIDATION
    if "inactive" in error_msg or "archived" in error_msg:
        return BinanceMonitorErrorType.ACCOUNT_INACTIVE

    # IP 限制
    if "ip" in error_msg and ("not" in error_msg or "restrict" in error_msg):
        return BinanceMonitorErrorType.UNAUTHORIZED

    return BinanceMonitorErrorType.UNKNOWN
