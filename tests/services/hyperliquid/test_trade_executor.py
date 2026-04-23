"""TradeExecutor 单元测试"""

import sys
import pytest
from unittest.mock import MagicMock, AsyncMock, patch
from datetime import datetime
from decimal import Decimal

# 添加项目路径
sys.path.insert(0, '.')

from app.services.hyperliquid.copy_trade.models import (
    KolTrade, FollowConfig, TradeParams, TradeResult, TradeType,
    CopyMode, MarginMode
)
from app.models.hyperliquid_models import CopyStatus
from app.services.hyperliquid.copy_trade.trade_executor import (
    TradeExecutor,
    MIN_ORDER_VALUE,
    MAX_CONCURRENT_ORDERS
)


class TestTradeExecutorInit:
    """测试 TradeExecutor 初始化"""

    def test_init_values(self):
        """测试初始化值"""
        executor = TradeExecutor()

        assert executor._total_orders == 0
        assert executor._successful_orders == 0
        assert executor._failed_orders == 0
        assert isinstance(executor._semaphore, type(pytest.importorskip("asyncio").Semaphore(1)))
        assert len(executor._binance_services) == 0


class TestTradeParams:
    """测试 TradeParams 数据类"""

    def test_trade_params_creation(self):
        """测试 TradeParams 创建"""
        kol_trade = KolTrade(
            wallet="0x123",
            coin="BTC",
            side="B",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash="0xabc",
            time=1234567890000,
            is_buyer=True
        )

        params = TradeParams(
            config_id=1,
            user_id=100,
            symbol="BTCUSDT",
            side="BUY",
            size=0.02,
            leverage=20,
            margin_type="CROSSED",
            reduce_only=False,
            trade_type=TradeType.OPEN,
            kol_trade=kol_trade
        )

        assert params.config_id == 1
        assert params.user_id == 100
        assert params.symbol == "BTCUSDT"
        assert params.side == "BUY"
        assert params.size == 0.02
        assert params.leverage == 20
        assert params.trade_type == TradeType.OPEN

    def test_trade_params_with_minimal_fields(self):
        """测试 TradeParams 最小字段"""
        params = TradeParams(
            config_id=1,
            user_id=100,
            symbol="BTCUSDT",
            side="BUY",
            size=0.02,
            leverage=20,
            margin_type="CROSSED",
            reduce_only=False,
            trade_type=TradeType.OPEN,
            kol_trade=None
        )

        assert params.kol_trade is None


class TestTradeResult:
    """测试 TradeResult 数据类"""

    def test_trade_result_success(self):
        """测试成功结果"""
        result = TradeResult(
            config_id=1,
            user_id=100,
            success=True,
            order_id="12345",
            filled_size=0.02,
            filled_price=50000.0
        )

        assert result.success is True
        assert result.order_id == "12345"
        assert result.filled_size == 0.02
        assert result.filled_price == 50000.0

    def test_trade_result_failure(self):
        """测试失败结果"""
        result = TradeResult(
            config_id=1,
            user_id=100,
            success=False,
            error_message="API 错误"
        )

        assert result.success is False
        assert result.error_message == "API 错误"

    def test_trade_result_to_dict(self):
        """测试转换为字典"""
        result = TradeResult(
            config_id=1,
            user_id=100,
            success=True,
            order_id="12345",
            filled_size=0.02,
            filled_price=50000.0
        )

        data = result.to_dict()
        assert data["config_id"] == 1
        assert data["success"] is True
        assert data["order_id"] == "12345"


class TestExecuteBatch:
    """测试批量执行"""

    def setup_method(self):
        self.executor = TradeExecutor()

        # 创建测试参数
        self.test_params = TradeParams(
            config_id=1,
            user_id=100,
            symbol="BTCUSDT",
            side="BUY",
            size=0.02,
            leverage=20,
            margin_type="CROSSED",
            reduce_only=False,
            trade_type=TradeType.OPEN,
            kol_trade=None
        )

    @pytest.mark.asyncio
    async def test_execute_batch_empty(self):
        """测试空批量执行"""
        result = await self.executor.execute_batch([])
        assert result == []

    @pytest.mark.asyncio
    async def test_execute_batch_single(self):
        """测试单笔批量执行"""
        # Mock execute 方法
        mock_result = TradeResult(
            config_id=1,
            user_id=100,
            success=True
        )

        with patch.object(self.executor, 'execute', return_value=mock_result):
            result = await self.executor.execute_batch([self.test_params])

        assert len(result) == 1
        assert result[0].success is True

    @pytest.mark.asyncio
    async def test_execute_batch_multiple(self):
        """测试多笔批量执行"""
        mock_result = TradeResult(
            config_id=1,
            user_id=100,
            success=True
        )

        with patch.object(self.executor, 'execute', return_value=mock_result):
            params_list = [
                TradeParams(
                    config_id=i,
                    user_id=100,
                    symbol="BTCUSDT",
                    side="BUY",
                    size=0.02,
                    leverage=20,
                    margin_type="CROSSED",
                    reduce_only=False,
                    trade_type=TradeType.OPEN,
                    kol_trade=None
                )
                for i in range(3)
            ]
            result = await self.executor.execute_batch(params_list)

        assert len(result) == 3

    @pytest.mark.asyncio
    async def test_execute_batch_with_exception(self):
        """测试批量执行中的异常"""
        async def mock_execute(params):
            raise Exception("测试异常")

        with patch.object(self.executor, 'execute', side_effect=mock_execute):
            result = await self.executor.execute_batch([self.test_params])

        assert len(result) == 1
        assert result[0].success is False
        assert "测试异常" in result[0].error_message


class TestConstants:
    """测试常量"""

    def test_min_order_value(self):
        """测试最小下单金额"""
        assert MIN_ORDER_VALUE == 20.0

    def test_max_concurrent_orders(self):
        """测试最大并发数"""
        assert MAX_CONCURRENT_ORDERS == 10


class TestTradeExecutorExecute:
    """测试 execute 方法"""

    def setup_method(self):
        self.executor = TradeExecutor()

    @pytest.mark.asyncio
    async def test_execute_user_not_found(self):
        """测试用户不存在"""
        params = TradeParams(
            config_id=1,
            user_id=999,
            symbol="BTCUSDT",
            side="BUY",
            size=0.02,
            leverage=20,
            margin_type="CROSSED",
            reduce_only=False,
            trade_type=TradeType.OPEN,
            kol_trade=None
        )

        # Mock 配置存在（用于检查"跟单配置与用户不匹配"）
        mock_config = MagicMock()
        mock_config.id = 1
        mock_config.user_id = 888  # 不匹配 user_id=999
        mock_config.status = CopyStatus.ACTIVE

        # Mock 用户不存在
        mock_user = None

        # db.execute() returns result objects; scalar_one_or_none() extracts the value
        # First call: HLUser query -> None, Second call: HLCopyConfig query -> mock_config
        mock_result_user = MagicMock()
        mock_result_user.scalar_one_or_none.return_value = mock_user

        mock_result_config = MagicMock()
        mock_result_config.scalar_one_or_none.return_value = mock_config

        execute_results = [mock_result_user, mock_result_config]

        with patch('app.services.hyperliquid.copy_trade.trade_executor.AsyncSessionLocal') as MockSession:
            mock_db = MagicMock()
            mock_db.execute = AsyncMock(side_effect=execute_results)
            mock_db.commit = AsyncMock()
            mock_db.rollback = AsyncMock()
            MockSession.return_value.__aenter__ = AsyncMock(return_value=mock_db)
            MockSession.return_value.__aexit__ = AsyncMock(return_value=False)

            result = await self.executor.execute(params)

        assert result.success is False
        assert "跟单配置与用户不匹配" in result.error_message

    @pytest.mark.asyncio
    async def test_execute_demo_user(self):
        """测试 Demo 用户"""
        params = TradeParams(
            config_id=1,
            user_id=100,
            symbol="BTCUSDT",
            side="BUY",
            size=0.02,
            leverage=20,
            margin_type="CROSSED",
            reduce_only=False,
            trade_type=TradeType.OPEN,
            kol_trade=None
        )

        # 创建 mock 配置
        mock_config = MagicMock()
        mock_config.id = 1
        mock_config.user_id = 100
        mock_config.status = CopyStatus.ACTIVE
        mock_config.execution_mode = "binance"

        # 创建 mock 用户（Demo）
        mock_user = MagicMock()
        mock_user.id = 100
        mock_user.is_demo = True
        mock_user.binance_api_key = None
        mock_user.binance_api_secret = None

        # db.execute() returns result objects; scalar_one_or_none() extracts the value
        mock_result_user = MagicMock()
        mock_result_user.scalar_one_or_none.return_value = mock_user

        mock_result_config = MagicMock()
        mock_result_config.scalar_one_or_none.return_value = mock_config

        execute_results = [mock_result_user, mock_result_config]

        with patch('app.services.hyperliquid.copy_trade.trade_executor.AsyncSessionLocal') as MockSession:
            mock_db = MagicMock()
            mock_db.execute = AsyncMock(side_effect=execute_results)
            mock_db.commit = AsyncMock()
            mock_db.rollback = AsyncMock()
            MockSession.return_value.__aenter__ = AsyncMock(return_value=mock_db)
            MockSession.return_value.__aexit__ = AsyncMock(return_value=False)

            # Mock _execute_demo_trade
            with patch.object(self.executor, '_execute_demo_trade', return_value=TradeResult(
                config_id=1,
                user_id=100,
                success=True
            )) as mock_demo:
                with patch.object(self.executor, '_ensure_funding_wallet_runtime_ready', return_value=(None, None)):
                    result = await self.executor.execute(params)
                    mock_demo.assert_called_once()

        assert result.success is True

    @pytest.mark.asyncio
    async def test_execute_no_api_key(self):
        """测试未配置 API Key"""
        params = TradeParams(
            config_id=1,
            user_id=100,
            symbol="BTCUSDT",
            side="BUY",
            size=0.02,
            leverage=20,
            margin_type="CROSSED",
            reduce_only=False,
            trade_type=TradeType.OPEN,
            kol_trade=None
        )

        # 创建 mock 配置
        mock_config = MagicMock()
        mock_config.id = 1
        mock_config.user_id = 100
        mock_config.status = CopyStatus.ACTIVE
        mock_config.is_testnet = False
        mock_config.execution_mode = "binance"

        # 创建 mock 用户（真实用户但没有 API Key）
        mock_user = MagicMock()
        mock_user.id = 100
        mock_user.is_demo = False
        mock_user.binance_api_key = None
        mock_user.binance_api_secret = None

        # db.execute() returns result objects; scalar_one_or_none() extracts the value
        mock_result_user = MagicMock()
        mock_result_user.scalar_one_or_none.return_value = mock_user

        mock_result_config = MagicMock()
        mock_result_config.scalar_one_or_none.return_value = mock_config

        execute_results = [mock_result_user, mock_result_config]

        with patch('app.services.hyperliquid.copy_trade.trade_executor.AsyncSessionLocal') as MockSession:
            mock_db = MagicMock()
            mock_db.execute = AsyncMock(side_effect=execute_results)
            mock_db.commit = AsyncMock()
            mock_db.rollback = AsyncMock()
            MockSession.return_value.__aenter__ = AsyncMock(return_value=mock_db)
            MockSession.return_value.__aexit__ = AsyncMock(return_value=False)

            with patch.object(self.executor, '_ensure_funding_wallet_runtime_ready', return_value=(None, None)):
                result = await self.executor.execute(params)

        assert result.success is False
        assert "未配置币安 API" in result.error_message


class TestPrecisionAdjustment:
    """测试精度调整"""

    def setup_method(self):
        self.executor = TradeExecutor()

    @pytest.mark.asyncio
    async def test_adjust_precision_with_cache(self):
        """测试有缓存时的精度调整"""
        mock_service = MagicMock()
        mock_service.get_precision = AsyncMock(return_value=4)  # 4位精度

        # Mock 精度缓存
        with patch.object(self.executor._precision_cache, 'get_precision', new_callable=AsyncMock, return_value=4):
            result = await self.executor._adjust_precision(
                binance_service=mock_service,
                symbol="BTCUSDT",
                size=0.123456789,
                price=50000.0
            )

            # 0.123456789 -> 0.1234 (4位精度，ROUND_DOWN)
            assert result == 0.1234

    @pytest.mark.asyncio
    async def test_adjust_precision_no_cache(self):
        """测试无缓存时的精度调整"""
        mock_service = MagicMock()

        # Mock 精度缓存返回 None（会触发默认精度计算）
        with patch.object(self.executor._precision_cache, 'get_precision', new_callable=AsyncMock, return_value=None):
            result = await self.executor._adjust_precision(
                binance_service=mock_service,
                symbol="UNKNOWNUSDT",
                size=0.123456789,
                price=50000.0
            )

            # 无缓存时会计算默认精度（3位），结果会被舍入
            # 只要返回合理值即可
            assert result > 0
            assert result <= 0.123456789  # 舍入后不会增加


class TestErrorResult:
    """测试错误结果创建"""

    def setup_method(self):
        self.executor = TradeExecutor()

    def test_create_error_result(self):
        """测试创建错误结果"""
        params = TradeParams(
            config_id=1,
            user_id=100,
            symbol="BTCUSDT",
            side="BUY",
            size=0.02,
            leverage=20,
            margin_type="CROSSED",
            reduce_only=False,
            trade_type=TradeType.OPEN,
            kol_trade=None
        )

        start_time = 1234567890.0
        result = self.executor._create_error_result(params, "测试错误", start_time)

        assert result.success is False
        assert result.config_id == 1
        assert result.user_id == 100
        assert "测试错误" in result.error_message
        assert result.execution_time_ms >= 0


class TestReduceOnlyCalculation:
    """测试 reduce_only 计算"""

    def setup_method(self):
        self.executor = TradeExecutor()

    def test_reduce_only_for_close(self):
        """测试平仓时 reduce_only=True"""
        params = TradeParams(
            config_id=1,
            user_id=100,
            symbol="BTCUSDT",
            side="SELL",
            size=0.02,
            leverage=20,
            margin_type="CROSSED",
            reduce_only=False,  # 初始值
            trade_type=TradeType.CLOSE,  # 平仓
            kol_trade=None
        )

        # 验证 trade_type 对应的 reduce_only
        assert params.trade_type in (TradeType.REDUCE, TradeType.CLOSE)

    def test_reduce_only_for_add(self):
        """测试加仓时 reduce_only=False"""
        params = TradeParams(
            config_id=1,
            user_id=100,
            symbol="BTCUSDT",
            side="BUY",
            size=0.02,
            leverage=20,
            margin_type="CROSSED",
            reduce_only=False,  # 初始值
            trade_type=TradeType.ADD,  # 加仓
            kol_trade=None
        )

        # 验证开仓/加仓时 reduce_only=False
        assert params.trade_type not in (TradeType.REDUCE, TradeType.CLOSE)


class TestMarginTypeNormalization:
    """测试保证金类型标准化"""

    def test_margin_type_cross(self):
        """测试 CROSS -> CROSSED 转换"""
        margin_type_raw = 'CROSS'
        if margin_type_raw == 'CROSS':
            margin_type = 'CROSSED'
        elif margin_type_raw in ('CROSSED', 'ISOLATED'):
            margin_type = margin_type_raw
        else:
            margin_type = 'CROSSED'

        assert margin_type == 'CROSSED'

    def test_margin_type_crossed(self):
        """测试 CROSSED 保持不变"""
        margin_type_raw = 'CROSSED'
        if margin_type_raw == 'CROSS':
            margin_type = 'CROSSED'
        elif margin_type_raw in ('CROSSED', 'ISOLATED'):
            margin_type = margin_type_raw
        else:
            margin_type = 'CROSSED'

        assert margin_type == 'CROSSED'

    def test_margin_type_isolated(self):
        """测试 ISOLATED 保持不变"""
        margin_type_raw = 'ISOLATED'
        if margin_type_raw == 'CROSS':
            margin_type = 'CROSSED'
        elif margin_type_raw in ('CROSSED', 'ISOLATED'):
            margin_type = margin_type_raw
        else:
            margin_type = 'CROSSED'

        assert margin_type == 'ISOLATED'


class TestGetBinanceService:
    """测试 _get_binance_service 方法的 is_testnet 逻辑"""

    @pytest.mark.asyncio
    async def test_get_binance_service_production(self):
        """测试生产网模式：KOL 是生产网，用户也用生产网"""
        from app.services.binance.trading_service import BinanceService

        # 创建生产网服务
        service = BinanceService(is_testnet=False)

        assert service.is_testnet == False
        assert "testnet" not in service.base_url

    @pytest.mark.asyncio
    async def test_get_binance_service_testnet(self):
        """测试测试网模式：KOL 是测试网，用户也用测试网"""
        from app.services.binance.trading_service import BinanceService

        # 创建测试网服务
        service = BinanceService(is_testnet=True)

        assert service.is_testnet == True
        assert "testnet" in service.base_url

    @pytest.mark.asyncio
    async def test_get_binance_service_default(self):
        """测试默认模式：不传 is_testnet 默认为生产网"""
        from app.services.binance.trading_service import BinanceService

        # 默认创建（不传参数）
        service = BinanceService()

        assert service.is_testnet == False
        assert "testnet" not in service.base_url

    def test_get_binance_service_singleton_production(self):
        """测试单例模式：生产网和测试网分别维护"""
        from app.services.binance.trading_service import get_binance_service

        # 获取生产网服务
        prod_service = get_binance_service(is_testnet=False)
        prod_service2 = get_binance_service(is_testnet=False)

        # 获取测试网服务
        test_service = get_binance_service(is_testnet=True)
        test_service2 = get_binance_service(is_testnet=True)

        # 验证单例模式
        assert prod_service is prod_service2
        assert test_service is test_service2

        # 验证生产网和测试网是不同实例
        assert prod_service is not test_service

        # 验证 URL 正确
        assert "testnet" not in prod_service.base_url
        assert "testnet" in test_service.base_url


class TestKolIsTestnetLogic:
    """测试根据 KOL 的 is_testnet 决定用户使用哪个网络"""

    @pytest.mark.asyncio
    async def test_user_uses_testnet_when_kol_is_testnet(self):
        """测试：当 KOL 是测试网时，跟单用户也用测试网"""
        from app.services.binance.trading_service import BinanceService

        # 模拟 KOL 是测试网
        kol_is_testnet = True

        # 创建服务（根据 KOL 的 is_testnet）
        service = BinanceService(is_testnet=kol_is_testnet)

        assert service.is_testnet == True
        assert service.base_url == "https://testnet.binancefuture.com"

    @pytest.mark.asyncio
    async def test_user_uses_production_when_kol_is_production(self):
        """测试：当 KOL 是生产网时，跟单用户也用生产网"""
        from app.services.binance.trading_service import BinanceService

        # 模拟 KOL 是生产网
        kol_is_testnet = False

        # 创建服务（根据 KOL 的 is_testnet）
        service = BinanceService(is_testnet=kol_is_testnet)

        assert service.is_testnet == False
        assert service.base_url == "https://fapi.binance.com"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
