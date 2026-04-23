"""币安API服务"""

import asyncio
import hashlib
import hmac
import json
import logging
import os
import ssl
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

import aiohttp
import websockets
from websockets.asyncio.connection import Connection

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.models import SystemConfig
from app.utils.encryption import encryption_service
from app.utils.logger import setup_logger

# 修复 websockets 库的 bug：connection_lost 可能在 connection_made 之前被调用
_original_connection_lost = Connection.connection_lost


def _fixed_connection_lost(self, exc):
    if hasattr(self, "recv_messages"):
        _original_connection_lost(self, exc)
    else:
        self.protocol.receive_eof()


Connection.connection_lost = _fixed_connection_lost


logger = setup_logger(__name__)

# 币安API日志记录器
binance_api_logger = None


def get_binance_logger():
    """获取币安API日志记录器"""
    global binance_api_logger
    if binance_api_logger is None:
        # 创建日志目录
        log_dir = Path("./logs/binance")
        log_dir.mkdir(parents=True, exist_ok=True)

        # 清理7天前的日志文件
        try:
            cutoff_date = datetime.now() - timedelta(days=7)
            for log_file_path in log_dir.glob("requests_*.log"):
                try:
                    # 从文件名中提取日期：requests_YYYY-MM-DD.log
                    filename = log_file_path.stem  # requests_YYYY-MM-DD
                    date_str = filename.replace("requests_", "")
                    file_date = datetime.strptime(date_str, "%Y-%m-%d")

                    # 如果文件日期早于7天前，删除
                    if file_date < cutoff_date:
                        log_file_path.unlink()
                        logger.debug(f"删除过期日志文件: {log_file_path.name}")
                except (ValueError, OSError) as e:
                    # 如果文件名格式不正确或删除失败，记录但不影响主流程
                    logger.debug(f"处理日志文件 {log_file_path.name} 时出错: {e}")
        except Exception as e:
            # 清理失败不影响日志记录器初始化
            logger.debug(f"清理旧日志文件时出错: {e}")

        # 创建日志文件路径（按日期）
        today = datetime.now().strftime("%Y-%m-%d")
        log_file = log_dir / f"requests_{today}.log"

        # 创建日志记录器
        binance_api_logger = logging.getLogger("binance_requests")
        binance_api_logger.setLevel(logging.INFO)

        # 避免重复添加handler
        if binance_api_logger.handlers:
            return binance_api_logger

        # 创建文件处理器
        handler = logging.FileHandler(str(log_file), encoding="utf-8")
        handler.setLevel(logging.INFO)

        # 设置日志格式（简化）
        formatter = logging.Formatter("%(asctime)s | %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
        handler.setFormatter(formatter)

        # 添加到记录器
        binance_api_logger.addHandler(handler)
        binance_api_logger.propagate = False

    return binance_api_logger


def _format_exception_message(exc: Exception) -> str:
    """Return a stable exception summary even when str(exc) is empty."""
    message = str(exc).strip()
    exc_name = type(exc).__name__
    return f"{exc_name}: {message}" if message else exc_name


def _format_request_context(
    method: str,
    endpoint: str,
    params: Optional[Dict],
    base_url: str,
    timeout_seconds: int,
    api_key: Optional[str] = None,
) -> str:
    """Build a compact request context string for timeout/network logs."""
    network = "testnet" if "testnet" in base_url else "prod"
    context_parts = [
        f"{method} {endpoint}",
        f"url={base_url}{endpoint}",
        f"network={network}",
        f"timeout={timeout_seconds}s",
    ]
    if api_key:
        context_parts.append(f"api_key={api_key[:8]}***")
    if params:
        for key in ("symbol", "orderId", "fromId", "limit", "startTime"):
            if key in params and params[key] is not None:
                context_parts.append(f"{key}={params[key]}")
    return " | ".join(context_parts)


# 接口功能说明映射
API_DESCRIPTIONS = {
    # 订单相关
    "POST /fapi/v1/order": "下单",
    "DELETE /fapi/v1/order": "取消订单",
    "GET /fapi/v1/order": "查询订单",
    "POST /fapi/v1/batchOrders": "批量下单",
    "GET /fapi/v1/openOrders": "获取当前委托",
    "DELETE /fapi/v1/openOrders": "批量取消订单",
    # 账户相关
    "GET /fapi/v2/account": "获取账户信息",
    "GET /fapi/v2/balance": "获取余额",
    # 持仓相关
    "GET /fapi/v2/positionRisk": "获取持仓信息",
    "POST /fapi/v1/leverage": "修改杠杆",
    "POST /fapi/v1/marginType": "修改保证金类型",
    # 市场数据
    "GET /fapi/v1/ticker/price": "获取最新价格",
    "GET /fapi/v1/ticker/24hr": "获取24小时行情",
    "GET /fapi/v1/exchangeInfo": "获取交易对信息",
    "GET /fapi/v1/depth": "获取市场深度",
    "GET /fapi/v1/klines": "获取K线数据",
    # 交易历史
    "GET /fapi/v1/userTrades": "获取成交历史",
    "GET /fapi/v1/income": "获取资金流水",
}


class BinanceAPIError(Exception):
    """币安API异常"""

    pass


class BinanceService:
    """币安API服务（非单例，每次创建独立实例）"""

    def __init__(self, is_testnet: bool = False):
        """初始化币安API服务实例"""
        # 根据 is_testnet 选择正确的 URL
        if is_testnet:
            self.base_url = settings.BINANCE_TESTNET_URL
            self.ws_url = settings.BINANCE_TESTNET_WS_URL
        else:
            self.base_url = settings.BINANCE_API_BASE_URL
            self.ws_url = settings.BINANCE_WS_BASE_URL
        self.is_testnet = is_testnet
        self.session = None
        self.ws_connections = {}
        self.last_push_time = {}
        self.api_timeout = 60
        self.reconnect_errors = {}
        self.time_offset = 0
        self.active_stream_tasks = {}
        self.stream_locks = {}
        self.reconnect_delay = 2

    def _decrypt_keys(self, api_key: str, secret_key: str) -> tuple:
        """解密并返回 API 密钥对（简化重复代码）"""
        return (self._decrypt_if_needed(api_key), self._decrypt_if_needed(secret_key))

    def _decrypt_if_needed(self, key: str) -> str:
        """统一解密API密钥"""
        if not key:
            return key

        # 去除首尾空白字符
        key = key.strip()

        try:
            if encryption_service.is_encrypted(key):
                decrypted = encryption_service.decrypt(key)
                decrypted = decrypted.strip()

                # 验证解密后的密钥格式（币安API密钥通常是64字符的十六进制字符串）
                if decrypted and len(decrypted) >= 20:  # 币安API密钥至少20字符
                    return decrypted
                else:
                    logger.error(f"解密后的密钥格式无效: 长度={len(decrypted) if decrypted else 0}")
                    raise ValueError(f"解密后的密钥格式无效: 长度={len(decrypted) if decrypted else 0}")
        except ValueError as e:
            logger.exception(f"API密钥格式验证失败: {e}")
            raise
        except Exception as e:
            logger.exception(f"解密API密钥失败: {e}, 密钥前缀: {key[:20] if len(key) > 20 else key}...")
            # 如果解密失败，但密钥看起来像明文API密钥，直接返回
            if key and len(key) >= 20 and not key.startswith("gAAAAA"):  # Fernet加密的字符串通常以gAAAAA开头
                logger.warning("密钥可能未加密，直接使用原始值")
                return key
            raise ValueError(f"无法解密API密钥: {e}")

        # 未加密的密钥，直接返回
        return key

    async def get_api_timeout(self) -> int:
        """从数据库获取API请求超时配置"""

        def _sync_get_timeout() -> Optional[int]:
            try:
                db = SessionLocal()
                try:
                    config = db.query(SystemConfig).filter(SystemConfig.config_key == "api_timeout").first()

                    if config and config.config_value is not None:
                        config_val = str(config.config_value)
                        if config_val:
                            return int(config_val)
                    return None
                finally:
                    db.close()
            except Exception as e:
                logger.warning(f"获取API超时配置失败: {e}")
                return None

        try:
            timeout = await asyncio.to_thread(_sync_get_timeout)
            if timeout is not None:
                self.api_timeout = timeout
                return timeout
        except Exception as e:
            logger.warning(f"获取API超时配置失败，使用默认值60秒: {e}")

        return self.api_timeout

    async def initialize(self):
        """初始化服务"""
        if self.session and not self.session.closed:
            return

        # 从数据库获取超时配置
        api_timeout = await self.get_api_timeout()

        # 创建SSL上下文
        # 使用系统默认的CA证书
        ssl_context = ssl.create_default_context()

        # 币安私有接口常绑定固定白名单 IP，不能继承系统代理环境变量。
        proxy = (
            os.environ.get("HTTP_PROXY")
            or os.environ.get("HTTPS_PROXY")
            or os.environ.get("http_proxy")
            or os.environ.get("https_proxy")
        )
        if proxy:
            logger.debug("检测到代理环境变量，但 Binance API 请求将忽略它以保持稳定出口 IP")

        # 使用connector pool和超时设置
        timeout = aiohttp.ClientTimeout(total=api_timeout, connect=10)
        connector = aiohttp.TCPConnector(
            limit=100, limit_per_host=30, ttl_dns_cache=300, force_close=False, ssl=ssl_context
        )
        self.session = aiohttp.ClientSession(timeout=timeout, connector=connector, trust_env=False)

        # 同步币安服务器时间
        await self._sync_server_time()

        logger.info(f"币安API服务初始化完成（API超时: {api_timeout}秒）")

    async def close(self, caller: str = "unknown"):
        """关闭服务"""
        # 关闭所有WebSocket连接
        ws_count = len(self.ws_connections)
        for symbol, ws in list(self.ws_connections.items()):
            try:
                await ws.close()
            except Exception as e:
                logger.debug(f"关闭 {symbol} WebSocket 失败: {e}")

        if self.session and not self.session.closed:
            try:
                await self.session.close()
                # 等待连接完全关闭
                await asyncio.sleep(0.25)
                logger.info(f"币安API服务已关闭 | 调用者: {caller} | WS连接: {ws_count}个")
            except Exception as e:
                logger.exception(f"关闭币安API服务失败 | 调用者: {caller} | 错误: {e}")
        elif self.session:
            logger.debug(f"币安API服务已是关闭状态 | 调用者: {caller}")

    async def __aenter__(self):
        """支持 async with 语法的上下文管理器入口"""
        await self.initialize()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """支持 async with 语法的上下文管理器退出"""
        await self.close(caller="context_manager")
        return False

    def _generate_signature(self, params: str, secret_key: str) -> str:
        """生成签名"""
        return hmac.new(secret_key.encode("utf-8"), params.encode("utf-8"), hashlib.sha256).hexdigest()

    def _format_price(self, price: float) -> float:
        """格式化价格显示"""
        if price < 1:
            # 价格小于1时，保留5-6位小数
            return round(price, 6)
        elif price < 10:
            # 价格1-10时，保留4位小数
            return round(price, 4)
        elif price < 100:
            # 价格10-100时，保留3位小数
            return round(price, 3)
        else:
            # 价格大于100时，保留2位小数
            return round(price, 2)

    async def _sync_server_time(self):
        """同步币安服务器时间"""
        # 确保session已创建
        if not self.session or self.session.closed:
            return

        try:
            # 记录请求开始时间
            local_time_before = int(time.time() * 1000)

            # 获取币安服务器时间
            url = f"{self.base_url}/fapi/v1/time"
            async with self.session.get(url) as response:
                if response.status == 200:
                    data = await response.json()
                    server_time = data.get("serverTime", 0)

                    if server_time == 0:
                        logger.debug("币安服务器返回的时间戳无效，将使用本地时间")
                        return

                    # 记录请求结束时间
                    local_time_after = int(time.time() * 1000)

                    # 计算往返时间
                    rtt = local_time_after - local_time_before

                    # 计算时间差：服务器时间 - (请求开始时间 + RTT/2)
                    # 使用中间值来减少网络延迟的影响
                    local_time_mid = local_time_before + rtt // 2
                    self.time_offset = server_time - local_time_mid

                    # 计算时间差（毫秒）
                    offset_seconds = self.time_offset / 1000.0
                    if abs(offset_seconds) > 5:
                        logger.debug(
                            f"警告：本地时间与币安服务器时间相差 {abs(offset_seconds):.3f}秒，建议同步系统时间"
                        )
                else:
                    logger.debug("获取币安服务器时间失败，将使用本地时间")
        except Exception as e:
            logger.debug(f"同步币安服务器时间失败，将使用本地时间: {e}")

    def _get_adjusted_timestamp(self) -> int:
        """获取调整后的时间戳（考虑服务器时间差）"""
        local_timestamp = int(time.time() * 1000)
        adjusted_timestamp = local_timestamp + self.time_offset
        return adjusted_timestamp

    async def _make_request(
        self,
        method: str,
        endpoint: str,
        params: Optional[Dict] = None,
        headers: Optional[Dict] = None,
        signed: bool = False,
        api_key: Optional[str] = None,
        secret_key: Optional[str] = None,
    ) -> Any:
        """发送HTTP请求"""
        if not self.session or self.session.closed:
            if self.session and self.session.closed:
                logger.warning("Session已关闭，自动重新初始化")
            await self.initialize()

        url = f"{self.base_url}{endpoint}"

        if params is None:
            params = {}

        if headers is None:
            headers = {}

        # 添加时间戳
        if signed:
            timestamp = self._get_adjusted_timestamp()
            params["timestamp"] = timestamp
            params["recvWindow"] = 60000

        # 记录币安API请求到专门日志
        api_logger = get_binance_logger()

        # 准备日志信息
        log_params = params.copy()
        if "signature" in log_params:
            log_params["signature"] = "***"  # 隐藏签名

        log_api_key = api_key[:8] + "***" if api_key else None

        api_key_combined = f"{method} {endpoint}"
        api_desc = API_DESCRIPTIONS.get(api_key_combined, f"未知接口 ({api_key_combined})")

        # 格式化请求日志
        request_log = []
        request_log.append("=" * 80)
        request_log.append(f">>> 【币安API请求】{api_desc}")
        request_log.append("=" * 80)
        request_log.append(f"请求方法: {method}")
        request_log.append(f"请求地址: {url}")
        request_log.append("--- 请求头 (Headers) ---")
        if log_api_key:
            request_log.append(f"  X-MBX-APIKEY: {log_api_key}")
        request_log.append("  Content-Type: application/x-www-form-urlencoded")
        request_log.append("--- 请求参数 (Parameters) ---")
        request_log.append(json.dumps(log_params, ensure_ascii=False, indent=2))
        request_log.append("")

        api_logger.info("\n".join(request_log))

        # 生成签名
        if signed and secret_key:
            query_string = urlencode(params)
            signature = self._generate_signature(query_string, secret_key)
            params["signature"] = signature

        # 添加API密钥
        if api_key:
            headers["X-MBX-APIKEY"] = api_key

        # 重试逻辑
        max_retries = 3
        start_time = time.time()

        for retry in range(max_retries):
            try:
                session = self.session  # type: ignore[assignment]
                assert session is not None, "Session not initialized"
                async with session.request(
                    method=method,
                    url=url,
                    params=params if method == "GET" else None,
                    data=params if method != "GET" else None,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=self.api_timeout),
                ) as response:
                    response_time = (time.time() - start_time) * 1000
                    data = await response.json()

                    # 获取接口说明
                    api_desc = API_DESCRIPTIONS.get(f"{method} {endpoint}", f"未知接口 ({method} {endpoint})")

                    # 记录响应信息（完整格式）
                    response_log = []
                    if response.status == 200:
                        response_log.append("<<< 【币安API响应】成功 ✓")
                    else:
                        response_log.append("<<< 【币安API响应】失败 ✗")
                    response_log.append("=" * 80)
                    response_log.append(f"接口名称: {api_desc}")
                    response_log.append(f"请求地址: {method} {endpoint}")
                    response_log.append("--- 响应头 (Response Headers) ---")
                    response_log.append(f"  状态码: {response.status}")
                    response_log.append(f"  耗时: {response_time:.2f}ms")
                    response_log.append("--- 响应体 (Response Body) ---")

                    # 对于持仓信息接口，只记录有持仓的数据
                    if endpoint == "/fapi/v2/positionRisk" and isinstance(data, list):
                        # 过滤出有持仓的数据
                        active_positions = [p for p in data if float(p.get("positionAmt", 0)) != 0]
                        if active_positions:
                            response_log.append(f"总记录数: {len(data)} 条，有效持仓: {len(active_positions)} 条")
                            response_log.append(json.dumps(active_positions, ensure_ascii=False, indent=2))
                        else:
                            response_log.append(f"总记录数: {len(data)} 条，无持仓")
                    else:
                        # 其他接口正常记录，但限制长度
                        response_str = json.dumps(data, ensure_ascii=False, indent=2)
                        if len(response_str) > 5000:
                            response_log.append(f"响应数据过大 (长度: {len(response_str)} 字符)，仅显示前5000字符:")
                            response_log.append(response_str[:5000] + "\n... (已截断)")
                        else:
                            response_log.append(response_str)

                    response_log.append("=" * 80)
                    response_log.append("")

                    if response.status == 200:
                        api_logger.info("\n".join(response_log))
                    else:
                        api_logger.error("\n".join(response_log))

                    # 检查是否是时间戳错误（-1021）
                    if response.status != 200:
                        error_code = data.get("code") if isinstance(data, dict) else None
                        if error_code == -1021 and signed:
                            # 时间戳错误，重新同步时间并重试
                            await self._sync_server_time()
                            # 如果还有重试次数，重新生成时间戳并重试
                            if retry < max_retries - 1:
                                await asyncio.sleep(0.5)
                                continue
                        # 业务权限类错误降级为 warning，不触发报警
                        _BUSINESS_CODES = {-2015, -2014}
                        if error_code in _BUSINESS_CODES:
                            logger.warning(f"API请求失败(业务错误): {data}")
                            raise BinanceAPIError(f"API请求失败: {data}")
                        raise BinanceAPIError(f"API请求失败: {data}")

                    return data

            except asyncio.CancelledError:
                # Respect task cancellation during shutdown; do not rewrite it as an API failure.
                raise
            except (asyncio.TimeoutError, aiohttp.ClientConnectorError) as e:
                error_detail = _format_exception_message(e)
                elapsed_ms = (time.time() - start_time) * 1000
                request_context = _format_request_context(
                    method, endpoint, params, self.base_url, self.api_timeout, api_key
                )
                if retry < max_retries - 1:
                    logger.warning(
                        f"币安API请求失败（第{retry + 1}次重试）: {error_detail} | "
                        f"{request_context} | elapsed={elapsed_ms:.2f}ms"
                    )
                    api_desc = API_DESCRIPTIONS.get(f"{method} {endpoint}", f"未知接口 ({method} {endpoint})")
                    retry_log = []
                    retry_log.append("--- 【重试】币安API请求失败，正在重试... ---")
                    retry_log.append(f"接口名称: {api_desc}")
                    retry_log.append(f"请求地址: {method} {endpoint}")
                    retry_log.append(f"重试次数: 第{retry + 1}次 / 最多{max_retries}次")
                    retry_log.append(f"错误信息: {error_detail}")
                    retry_log.append(f"请求上下文: {request_context}")
                    retry_log.append(f"本次耗时: {elapsed_ms:.2f}ms")
                    retry_log.append("")
                    api_logger.warning("\n".join(retry_log))
                    await asyncio.sleep(1)
                    continue
                else:
                    error_kind = "请求超时" if isinstance(e, asyncio.TimeoutError) else "连接失败"
                    logger.error(
                        f"币安API{error_kind}（超过最大重试次数）: {request_context} | "
                        f"retries={max_retries} | elapsed={elapsed_ms:.2f}ms"
                    )
                    api_desc = API_DESCRIPTIONS.get(f"{method} {endpoint}", f"未知接口 ({method} {endpoint})")
                    error_log = []
                    error_log.append("=" * 80)
                    error_log.append("<<< 【币安API响应】失败 ✗ (超过最大重试次数)")
                    error_log.append("=" * 80)
                    error_log.append(f"接口名称: {api_desc}")
                    error_log.append(f"请求地址: {method} {endpoint}")
                    error_log.append(f"失败原因: {error_kind}")
                    error_log.append(f"错误详情: {error_detail}")
                    error_log.append(f"请求上下文: {request_context}")
                    error_log.append(f"本次耗时: {elapsed_ms:.2f}ms")
                    error_log.append("=" * 80)
                    error_log.append("")
                    api_logger.error("\n".join(error_log))
                    raise BinanceAPIError(f"{error_kind}: {method} {endpoint}")
            except Exception as e:
                error_detail = _format_exception_message(e)
                logger.error(f"币安API请求失败: {error_detail}")
                api_desc = API_DESCRIPTIONS.get(f"{method} {endpoint}", f"未知接口 ({method} {endpoint})")
                error_log = []
                error_log.append("=" * 80)
                error_log.append("<<< 【币安API响应】异常 ✗")
                error_log.append("=" * 80)
                error_log.append(f"接口名称: {api_desc}")
                error_log.append(f"请求地址: {method} {endpoint}")
                error_log.append(f"异常类型: {type(e).__name__}")
                error_log.append(f"异常详情: {error_detail}")
                error_log.append("=" * 80)
                error_log.append("")
                api_logger.error("\n".join(error_log))
                raise BinanceAPIError(f"请求失败: {e}")

    async def get_exchange_info(self) -> Dict:
        """获取交易所信息"""
        return await self._make_request("GET", "/fapi/v1/exchangeInfo")

    async def get_symbol_info(self, symbol: str) -> Optional[Dict]:
        """获取交易对信息"""
        exchange_info = await self.get_exchange_info()
        for symbol_info in exchange_info.get("symbols", []):
            if symbol_info["symbol"] == symbol:
                return symbol_info
        return None

    async def get_ticker_price(self, symbol: str) -> Dict:
        """获取价格信息"""
        params = {"symbol": symbol}
        return await self._make_request("GET", "/fapi/v1/ticker/price", params)

    async def get_24hr_ticker(self, symbol: str) -> Dict:
        """获取24小时价格变动"""
        params = {"symbol": symbol}
        return await self._make_request("GET", "/fapi/v1/ticker/24hr", params)

    async def get_all_24hr_tickers(self) -> List[Dict]:
        """获取所有交易对的24小时行情"""
        return await self._make_request("GET", "/fapi/v1/ticker/24hr", {})

    async def get_account_info(self, api_key: str, secret_key: str) -> Dict:
        """获取账户信息"""
        # 统一解密API密钥
        api_key, secret_key = self._decrypt_keys(api_key, secret_key)

        return await self._make_request("GET", "/fapi/v2/account", signed=True, api_key=api_key, secret_key=secret_key)

    async def get_balance(self, api_key: str, secret_key: str) -> float:
        """获取USDT余额"""
        # 统一解密API密钥
        api_key, secret_key = self._decrypt_keys(api_key, secret_key)

        account_info = await self.get_account_info(api_key, secret_key)
        for asset in account_info.get("assets", []):
            if asset["asset"] == "USDT":
                return float(asset["walletBalance"])
        return 0.0

    async def get_assets(self, api_key: str, secret_key: str) -> Dict:
        """获取用户所有资产和持仓列表"""
        # 统一解密API密钥
        api_key, secret_key = self._decrypt_keys(api_key, secret_key)

        # 调用 account API 获取 assets 和持仓的 initialMargin, maintMargin
        account_info = await self.get_account_info(api_key, secret_key)

        # 处理 assets
        assets = account_info.get("assets", [])
        assets_result = []
        for asset in assets:
            # 只返回有余额的资产
            wallet_balance = float(asset.get("walletBalance", 0))
            if wallet_balance > 0:
                assets_result.append(
                    {
                        "asset": asset["asset"],
                        "walletBalance": wallet_balance,
                        "availableBalance": float(asset.get("availableBalance", 0)),
                        "unrealizedProfit": float(asset.get("unrealizedProfit", 0)),
                        "marginBalance": float(asset.get("marginBalance", 0)),
                        "updateTime": account_info.get("updateTime", 0),
                    }
                )

        # 从 account_info 中获取持仓的 initialMargin 和 maintMargin
        account_positions = account_info.get("positions", [])
        margin_data = {}  # {symbol: {initialMargin, maintMargin}}
        for pos in account_positions:
            symbol = pos.get("symbol")
            if symbol:
                margin_data[symbol] = {
                    "initialMargin": pos.get("initialMargin"),
                    "maintMargin": pos.get("maintMargin"),
                }

        # 调用 positionRisk API 获取完整持仓数据
        positions = await self._make_request(
            "GET", "/fapi/v2/positionRisk", signed=True, api_key=api_key, secret_key=secret_key
        )
        positions_result = []
        for position in positions:
            position_amt = position.get("positionAmt")
            if position_amt is not None and float(position_amt) != 0:
                symbol = position.get("symbol")
                entry_price = float(position.get("entryPrice") or 0)
                mark_price = float(position.get("markPrice") or 0)
                pos_amt = float(position_amt)

                # 计算收益率: (markPrice - entryPrice) / entryPrice * 100
                return_rate = None
                if entry_price > 0 and pos_amt != 0:
                    return_rate = (mark_price - entry_price) / entry_price * 100

                positions_result.append(
                    {
                        "symbol": symbol,
                        "positionSide": position.get("positionSide"),
                        "positionAmt": position_amt,
                        "entryPrice": position.get("entryPrice"),
                        "markPrice": position.get("markPrice"),
                        "unRealizedProfit": position.get("unRealizedProfit"),
                        "isolatedMargin": position.get("isolatedMargin"),
                        "notional": position.get("notional"),
                        "liquidationPrice": position.get("liquidationPrice"),
                        "leverage": position.get("leverage"),
                        "marginType": position.get("marginType"),
                        "updateTime": position.get("updateTime"),
                        # 补充字段
                        "initialMargin": margin_data.get(symbol, {}).get("initialMargin"),
                        "maintMargin": margin_data.get(symbol, {}).get("maintMargin"),
                        "returnRate": return_rate,
                    }
                )

        return {"assets": assets_result, "positions": positions_result, "updateTime": account_info.get("updateTime", 0)}

    async def place_order(
        self,
        symbol: str,
        side: str,
        order_type: str,
        quantity: float,
        api_key: str,
        secret_key: str,
        price: Optional[float] = None,
        stop_price: Optional[float] = None,
        time_in_force: str = "GTC",
        position_side: Optional[str] = None,
        close_position: bool = False,
        reduce_only: bool = False,
    ) -> Dict:
        """下单"""
        # 统一解密API密钥
        api_key, secret_key = self._decrypt_keys(api_key, secret_key)

        # 根据买卖方向确定持仓方向
        # original_position_side = position_side
        if position_side is None:
            position_side = "LONG" if side == "BUY" else "SHORT"
            logger.info(f"🔍 [DEBUG] position_side自动计算: {position_side} (side={side})")
        else:
            logger.info(f"🔍 [DEBUG] position_side前端传递: {position_side} (side={side})")

        params: Dict[str, Any] = {
            "symbol": symbol,
            "side": side,
            "type": order_type,
            "positionSide": position_side,
            "newOrderRespType": "RESULT",
        }

        # closePosition 模式：触发时平掉全部仓位，不需要指定数量
        if close_position:
            params["closePosition"] = "true"
        else:
            params["quantity"] = quantity

        # reduceOnly 参数：减仓/平仓订单不受最小金额限制
        if reduce_only:
            params["reduceOnly"] = "true"

        # 只在需要时添加timeInForce（市价单不需要）
        if order_type in ["LIMIT", "STOP", "TAKE_PROFIT"] and time_in_force:
            params["timeInForce"] = time_in_force

        # 条件委托单的特殊处理
        if order_type in ["STOP_MARKET", "TAKE_PROFIT_MARKET"]:
            # STOP_MARKET 和 TAKE_PROFIT_MARKET 只需要 stopPrice（触发价）
            # 触发后会以市价执行，不需要 price 参数
            if stop_price:
                params["stopPrice"] = stop_price
        elif order_type in ["STOP", "TAKE_PROFIT"]:
            # STOP 和 TAKE_PROFIT 是限价条件委托单，需要stopPrice和price
            if stop_price:
                params["stopPrice"] = stop_price
            if price:
                params["price"] = price
        else:
            # 其他订单类型正常添加价格参数
            if price:
                params["price"] = price
            if stop_price:
                params["stopPrice"] = stop_price

        # 所有条件单统一使用Algo Order API（包括限价和市价）
        if order_type in ["STOP", "TAKE_PROFIT", "STOP_MARKET", "TAKE_PROFIT_MARKET"]:
            # 条件单必须有 stop_price（触发价格）
            if not stop_price or stop_price <= 0:
                raise ValueError(f"条件单 {order_type} 必须提供有效的 stop_price（触发价格），当前值: {stop_price}")

            algo_params = {
                "symbol": symbol,
                "side": side,
                "positionSide": position_side,
                "type": order_type,
                "algoType": "CONDITIONAL",
                "workingType": "MARK_PRICE",
                "priceProtect": "true",
                "triggerPrice": stop_price,  # 直接设置，已验证非空
            }

            # closePosition 模式：触发时平掉全部仓位
            if close_position:
                algo_params["closePosition"] = "true"
            else:
                algo_params["quantity"] = quantity

            # 限价条件单需要price参数
            if order_type in ["STOP", "TAKE_PROFIT"] and price:
                algo_params["price"] = price

            return await self._make_request(
                "POST", "/fapi/v1/algoOrder", params=algo_params, signed=True, api_key=api_key, secret_key=secret_key
            )

        return await self._make_request(
            "POST", "/fapi/v1/order", params=params, signed=True, api_key=api_key, secret_key=secret_key
        )

    async def place_batch_orders(self, orders: List[Dict], api_key: str, secret_key: str) -> Dict:
        """批量下单"""
        # 统一解密API密钥
        api_key, secret_key = self._decrypt_keys(api_key, secret_key)

        params = {"batchOrders": json.dumps(orders)}

        return await self._make_request(
            "POST", "/fapi/v1/batchOrders", params=params, signed=True, api_key=api_key, secret_key=secret_key
        )

    async def cancel_order(
        self, symbol: str, order_id: str, api_key: str, secret_key: str, is_algo_order: bool = False
    ) -> Dict:
        """取消订单（智能兼容普通订单和Algo订单）"""
        # 统一解密API密钥
        api_key, secret_key = self._decrypt_keys(api_key, secret_key)

        # Algo订单使用不同的取消端点
        if is_algo_order:
            params = {"algoId": order_id}
            return await self._make_request(
                "DELETE", "/fapi/v1/algoOrder", params=params, signed=True, api_key=api_key, secret_key=secret_key
            )

        # 普通订单
        params = {"symbol": symbol, "orderId": order_id}

        # 尝试取消普通订单，如果失败则尝试Algo订单
        try:
            return await self._make_request(
                "DELETE", "/fapi/v1/order", params=params, signed=True, api_key=api_key, secret_key=secret_key
            )
        except BinanceAPIError as e:
            # 如果是订单不存在错误，尝试作为Algo订单取消
            if "-2011" in str(e):  # Unknown order sent
                logger.info(f"普通订单不存在，尝试作为Algo订单取消: {order_id}")
                params = {"algoId": order_id}
                return await self._make_request(
                    "DELETE", "/fapi/v1/algoOrder", params=params, signed=True, api_key=api_key, secret_key=secret_key
                )
            raise

    async def get_order(self, symbol: str, order_id: str, api_key: str, secret_key: str) -> Dict:
        """查询普通订单"""
        api_key, secret_key = self._decrypt_keys(api_key, secret_key)

        params = {"symbol": symbol, "orderId": order_id}

        return await self._make_request(
            "GET", "/fapi/v1/order", params=params, signed=True, api_key=api_key, secret_key=secret_key
        )

    async def get_algo_order(self, algo_id: str, api_key: str, secret_key: str) -> Dict:
        """查询单个Algo订单（止盈止损单）"""
        api_key, secret_key = self._decrypt_keys(api_key, secret_key)

        # 查询所有Algo订单历史
        params = {}
        result = await self._make_request(
            "GET", "/fapi/v1/algoOrders", params=params, signed=True, api_key=api_key, secret_key=secret_key
        )

        # 从结果中找到指定的Algo订单
        orders = result.get("algoOrders", []) if isinstance(result, dict) else result
        for order in orders:
            if str(order.get("algoId")) == str(algo_id):
                return order
        return {}

    async def get_open_algo_orders(self, symbol: str, api_key: str, secret_key: str) -> List[Dict]:
        """获取未成交的Algo订单（止盈止损单）"""
        api_key, secret_key = self._decrypt_keys(api_key, secret_key)

        params = {}
        if symbol:
            params["symbol"] = symbol

        result = await self._make_request(
            "GET", "/fapi/v1/openAlgoOrders", params=params, signed=True, api_key=api_key, secret_key=secret_key
        )

        if isinstance(result, dict) and "algoOrders" in result:
            return result["algoOrders"]
        elif isinstance(result, list):
            return result
        return []

    async def get_open_orders(self, symbol: str, api_key: str, secret_key: str) -> List[Dict]:
        """获取未成交订单（普通订单）"""
        params = {"symbol": symbol}

        return await self._make_request(
            "GET", "/fapi/v1/openOrders", params=params, signed=True, api_key=api_key, secret_key=secret_key
        )

    async def close_position(self, symbol: str, api_key: str, secret_key: str, side: Optional[str] = None) -> Dict:
        """平仓"""
        api_key, secret_key = self._decrypt_keys(api_key, secret_key)

        position_info = await self.get_position_info(symbol, api_key, secret_key)

        if not position_info or position_info.get("positionAmt", 0) == 0:
            raise BinanceAPIError("该币对没有持仓")

        position_amt = abs(position_info.get("positionAmt", 0))
        position_side = position_info.get("side", "LONG")

        if side is None:
            side = "SELL" if position_side == "LONG" else "BUY"

        params = {
            "symbol": symbol,
            "side": side,
            "type": "MARKET",
            "quantity": position_amt,
            "positionSide": position_side,
            "newOrderRespType": "RESULT",
        }

        return await self._make_request(
            "POST", "/fapi/v1/order", params=params, signed=True, api_key=api_key, secret_key=secret_key
        )

    async def start_price_stream(self, symbols: List[str]):
        """启动价格流"""
        for symbol in symbols:
            # 获取或创建该交易对的锁
            if symbol not in self.stream_locks:
                self.stream_locks[symbol] = asyncio.Lock()

            # 使用锁确保同一时间只有一个任务启动
            async with self.stream_locks[symbol]:
                # 检查是否已经有活跃的任务
                if symbol in self.active_stream_tasks:
                    task = self.active_stream_tasks[symbol]
                    # 如果任务还在运行，跳过
                    if not task.done():
                        logger.debug(f"{symbol} 价格流已在运行，跳过重复启动")
                        continue
                    else:
                        # 任务已结束，清理
                        del self.active_stream_tasks[symbol]

                # 如果已经有WebSocket连接，先关闭
                if symbol in self.ws_connections:
                    try:
                        await self.ws_connections[symbol].close()
                    except Exception:
                        pass
                    del self.ws_connections[symbol]

                # 创建新任务
                task = asyncio.create_task(self._price_stream(symbol))
                self.active_stream_tasks[symbol] = task
                logger.debug(f"启动{symbol}价格流任务")

    async def _price_stream(self, symbol: str):
        """价格流处理 - 使用miniTicker获取实时价格"""
        # 使用miniTicker: 推送频率高（每秒多次），包含完整的24小时统计数据
        stream_name = f"{symbol.lower()}@miniTicker"
        url = f"{self.ws_url}/ws/{stream_name}"

        try:
            # 币安WebSocket Stream规则：
            async with websockets.connect(url, ping_interval=None, ping_timeout=600, close_timeout=10) as websocket:
                self.ws_connections[symbol] = websocket
                # 连接成功，重置失败计数
                if symbol in self.reconnect_errors:
                    if self.reconnect_errors[symbol] > 0:
                        logger.info(f"{symbol} 价格流重连成功")
                    del self.reconnect_errors[symbol]
                logger.debug(f"{symbol} MiniTicker流已连接: {url}")

                try:
                    async for message in websocket:
                        try:
                            current_time = time.time()
                            last_push = self.last_push_time.get(symbol, 0)

                            if current_time - last_push < 0.5:
                                continue

                            data = json.loads(message)

                            price = self._format_price(float(data.get("c", 0)))  # 最新成交价
                            open_price = float(data.get("o", 0))  # 24小时前开盘价
                            high = float(data.get("h", 0))  # 24小时内最高价
                            low = float(data.get("l", 0))  # 24小时内最低价
                            volume = float(data.get("v", 0))  # 24小时内成交量
                            quote_volume = float(data.get("q", 0))  # 24小时内成交额

                            # 计算涨跌
                            change = float(data.get("c", 0)) - open_price
                            change_percent = (change / open_price * 100) if open_price > 0 else 0

                            # 导入Redis客户端
                            from app.core.redis_client import redis_client

                            price_data = {
                                "symbol": symbol,
                                "price": price,
                                "volume": volume,
                                "timestamp": current_time,
                                "change": self._format_price(change),
                                "changePercent": change_percent,
                                "high": self._format_price(high),
                                "low": self._format_price(low),
                                "openPrice": self._format_price(open_price),
                                "quoteVolume": quote_volume,
                                "bidPrice": 0,  # miniTicker不包含
                                "askPrice": 0,
                                "lastQty": 0,
                                "openTime": 0,
                                "closeTime": 0,
                                "count": 0,
                            }

                            # 发布到频道 (实时推送) - 直接发布dict，Redis客户端会序列化
                            await redis_client.publish(f"price:{symbol}", price_data)

                            # 更新推送时间
                            self.last_push_time[symbol] = current_time

                        except Exception as e:
                            logger.exception(f"处理价格数据失败: {e}")
                except websockets.exceptions.ConnectionClosed:
                    # 连接关闭异常，需要重连
                    raise
                except Exception as e:
                    # 其他异常也需要重连
                    logger.exception(f"{symbol} 价格流消息循环异常: {e}")
                    raise

        except (
            websockets.exceptions.ConnectionClosed,
            websockets.exceptions.ConnectionClosedOK,
            websockets.exceptions.ConnectionClosedError,
        ) as e:
            # WebSocket连接关闭异常（包括正常关闭和异常关闭）
            # 记录重连失败次数
            self.reconnect_errors[symbol] = self.reconnect_errors.get(symbol, 0) + 1
            error_count = self.reconnect_errors[symbol]

            # 根据环境和失败次数决定日志级别
            if settings.ENVIRONMENT == "production":
                if error_count == 1:
                    logger.warning(f"{symbol} 价格流连接关闭（将重连）: {e}")
                elif error_count >= 3:
                    logger.exception(f"{symbol} 价格流连续关闭{error_count}次（将重连）: {e}")
                else:
                    logger.debug(f"{symbol} 价格流连接关闭（将重连）: {e}")
            else:
                logger.warning(f"{symbol} 价格流连接关闭（将重连）: {e}")

            # 触发重连逻辑
            await self._reconnect_price_stream(symbol)

        except Exception as e:
            # 记录重连失败次数
            self.reconnect_errors[symbol] = self.reconnect_errors.get(symbol, 0) + 1
            error_count = self.reconnect_errors[symbol]

            # 根据环境和失败次数决定日志级别
            if settings.ENVIRONMENT == "production":
                if error_count == 1:
                    # 首次失败，记录WARNING（用于监控）
                    logger.warning(f"{symbol} 价格流连接失败（将重连）: {e}")
                elif error_count >= 3:
                    # 连续失败3次以上，记录ERROR（可能存在问题）
                    logger.exception(f"{symbol} 价格流连续失败{error_count}次（将重连）: {e}")
                else:
                    # 偶尔失败，使用DEBUG级别（不输出到生产日志）
                    logger.debug(f"{symbol} 价格流连接失败（将重连）: {e}")
            else:
                # 开发环境，记录WARNING便于调试
                logger.warning(f"{symbol} 价格流连接失败（将重连）: {e}")

            # 触发重连逻辑
            await self._reconnect_price_stream(symbol)

        finally:
            if symbol in self.ws_connections:
                del self.ws_connections[symbol]

    async def _reconnect_price_stream(self, symbol: str):
        """重连价格流"""
        try:
            error_count = self.reconnect_errors.get(symbol, 0)
            logger.debug(f"{symbol} 将在 {self.reconnect_delay} 秒后重连（第 {error_count} 次）")
            await asyncio.sleep(self.reconnect_delay)

            # 检查是否在系统监控列表中
            is_monitored = await self._is_symbol_monitored(symbol)
            if is_monitored:
                await self.start_price_stream([symbol])
                return
            else:
                logger.info(f"{symbol} 不在监控列表，停止重连")
                # 清理重连相关数据
                if symbol in self.reconnect_errors:
                    del self.reconnect_errors[symbol]
                return
        except Exception as e:
            # 重连逻辑中的异常也要记录，避免静默失败
            logger.exception(f"{symbol} 重连价格流失败: {e}")
            if symbol in self.reconnect_errors:
                del self.reconnect_errors[symbol]

    async def _is_symbol_monitored(self, symbol: str) -> bool:
        """检查交易对是否在监控列表中（从数据库配置获取）"""
        try:
            from app.core.database import get_db
            from app.models.models import SystemConfig

            db = next(get_db())
            try:
                config = db.query(SystemConfig).filter(SystemConfig.config_key == "monitored_symbols").first()

                if config and config.config_value is not None:
                    config_val = str(config.config_value)
                    if config_val:
                        monitored_symbols = {s.strip() for s in config_val.split(",") if s.strip()}
                        return symbol in monitored_symbols
                return False
            finally:
                db.close()
        except Exception as e:
            logger.exception(f"检查监控列表失败: {e}")
            return False

    async def validate_symbol(self, symbol: str) -> bool:
        """验证交易对是否有效"""
        try:
            symbol_info = await self.get_symbol_info(symbol)
            return symbol_info is not None
        except Exception as e:
            logger.exception(f"验证交易对失败: {e}")
            return False

    async def get_account_trades(
        self,
        symbol: str,
        api_key: str,
        secret_key: str,
        order_id: Optional[str] = None,
        start_time: Optional[int] = None,
        from_id: Optional[int] = None,
        limit: int = 500,
    ) -> List[Dict]:
        """查询账户成交历史"""
        # 统一解密API密钥
        api_key, secret_key = self._decrypt_keys(api_key, secret_key)

        params = {"symbol": symbol, "limit": limit}
        if order_id:
            params["orderId"] = order_id
        if start_time:
            params["startTime"] = start_time
        if from_id:
            params["fromId"] = from_id

        return await self._make_request(
            "GET", "/fapi/v1/userTrades", params=params, signed=True, api_key=api_key, secret_key=secret_key
        )

    async def get_position_info(self, symbol: str, api_key: str, secret_key: str) -> Dict:
        """获取持仓信息"""
        # 统一解密API密钥
        api_key, secret_key = self._decrypt_keys(api_key, secret_key)

        params = {"symbol": symbol}

        positions = await self._make_request(
            "GET", "/fapi/v2/positionRisk", params=params, signed=True, api_key=api_key, secret_key=secret_key
        )

        for position in positions:
            if position["symbol"] == symbol and float(position["positionAmt"]) != 0:
                return {
                    "symbol": position["symbol"],
                    "positionAmt": float(position["positionAmt"]),
                    "entryPrice": float(position["entryPrice"]),
                    "markPrice": float(position["markPrice"]),
                    "unRealizedProfit": float(position["unRealizedProfit"]),
                    "liquidationPrice": float(position["liquidationPrice"]),
                    "leverage": int(position["leverage"]),
                    "marginType": position["marginType"],
                    "side": "LONG" if float(position["positionAmt"]) > 0 else "SHORT",
                }
        return {}

    async def get_all_positions(self, api_key: str, secret_key: str) -> List[Dict]:
        """获取所有持仓"""
        # 统一解密API密钥
        api_key, secret_key = self._decrypt_keys(api_key, secret_key)

        positions = await self._make_request(
            "GET", "/fapi/v2/positionRisk", signed=True, api_key=api_key, secret_key=secret_key
        )

        result = []
        for position in positions:
            if float(position["positionAmt"]) != 0:
                # 获取percentage字段，可能不存在
                percentage = float(position.get("percentage", 0))

                result.append(
                    {
                        "symbol": position["symbol"],
                        "positionAmt": float(position["positionAmt"]),
                        "entryPrice": float(position["entryPrice"]),
                        "markPrice": float(position["markPrice"]),
                        "unRealizedProfit": float(position["unRealizedProfit"]),
                        "liquidationPrice": float(position["liquidationPrice"]),
                        "leverage": int(position["leverage"]),
                        "marginType": position["marginType"],
                        "side": "LONG" if float(position["positionAmt"]) > 0 else "SHORT",
                        "percentage": percentage,
                    }
                )
        return result

    async def change_leverage(self, symbol: str, leverage: int, api_key: str, secret_key: str) -> Dict:
        """调整杠杆倍数"""
        # 统一解密API密钥
        api_key, secret_key = self._decrypt_keys(api_key, secret_key)

        params = {"symbol": symbol, "leverage": leverage}

        return await self._make_request(
            "POST", "/fapi/v1/leverage", params=params, signed=True, api_key=api_key, secret_key=secret_key
        )

    async def change_margin_type(
        self,
        symbol: str,
        margin_type: str,  # 'ISOLATED' or 'CROSSED'
        api_key: str,
        secret_key: str,
    ) -> Dict:
        """调整保证金模式"""
        # 统一解密API密钥
        api_key, secret_key = self._decrypt_keys(api_key, secret_key)

        params = {"symbol": symbol, "marginType": margin_type}

        return await self._make_request(
            "POST", "/fapi/v1/marginType", params=params, signed=True, api_key=api_key, secret_key=secret_key
        )

    async def get_market_depth(self, symbol: str, limit: int = 20) -> Dict:
        """获取市场深度（买卖盘）"""
        params = {"symbol": symbol, "limit": limit}

        return await self._make_request("GET", "/fapi/v1/depth", params=params)

    async def get_klines(self, symbol: str, interval: str, limit: int = 500) -> List[List]:
        """获取K线数据"""
        params = {
            "symbol": symbol,
            "interval": interval,  # 1m, 5m, 15m, 1h, 4h, 1d
            "limit": limit,
        }

        return await self._make_request("GET", "/fapi/v1/klines", params=params)

    async def get_income_history(
        self,
        api_key: str,
        secret_key: str,
        start_time: Optional[int] = None,
        end_time: Optional[int] = None,
        income_type: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict]:
        """获取资金流水（收益历史）"""
        # 统一解密API密钥
        api_key, secret_key = self._decrypt_keys(api_key, secret_key)

        params: Dict = {"limit": limit}
        if start_time:
            params["startTime"] = start_time
        if end_time:
            params["endTime"] = end_time
        if income_type:
            params["incomeType"] = income_type

        return await self._make_request(
            "GET", "/fapi/v1/income", params=params, signed=True, api_key=api_key, secret_key=secret_key
        )


# 单例模式 - 分别维护生产网和测试网实例
_binance_service: Optional[BinanceService] = None
_binance_testnet_service: Optional[BinanceService] = None


def get_binance_service(is_testnet: bool = False) -> BinanceService:
    """获取 BinanceService 单例

    Args:
        is_testnet: 是否使用测试网，默认生产网
    """
    global _binance_service, _binance_testnet_service
    if is_testnet:
        if _binance_testnet_service is None:
            _binance_testnet_service = BinanceService(is_testnet=True)
        return _binance_testnet_service
    else:
        if _binance_service is None:
            _binance_service = BinanceService(is_testnet=False)
        return _binance_service
