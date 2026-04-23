"""
数据库模型与表结构一致性集成测试

验证 SQLAlchemy 模型定义的字段与数据库实际表结构一致。
防止因模型添加字段但未执行数据库迁移导致的生产环境错误。
"""
import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import OperationalError

from app.core.config import DATABASE_URL
from app.models.hyperliquid_models import (
    HLWallet, HLCopyConfig, HLCopyTrade, HLCopyPosition,
    BinanceKolAccount, GateKolAccount, BinancePortfolioData, GatePortfolioData
)


class TestModelSchemaConsistency:
    """测试模型与数据库表结构一致性"""

    @pytest.fixture(scope="class")
    def engine(self):
        """创建数据库引擎"""
        engine = create_engine(DATABASE_URL)
        try:
            with engine.connect():
                pass
        except OperationalError:
            engine.dispose()
            pytest.skip("PostgreSQL not available for model schema integration tests")
        yield engine
        engine.dispose()

    @pytest.fixture(scope="class")
    def inspector(self, engine):
        """创建表检查器"""
        return inspect(engine)

    def _get_model_columns(self, model):
        """获取模型定义的所有列名"""
        columns = []
        for attr_name in dir(model):
            attr = getattr(model, attr_name, None)
            if hasattr(attr, 'type'):
                columns.append(attr_name)
        return set(columns)

    def _get_table_columns(self, inspector, table_name):
        """获取数据库表的所有列名"""
        try:
            columns = inspector.get_columns(table_name)
            return {col['name'] for col in columns}
        except Exception:
            return set()

    def test_hl_copy_configs_schema(self, inspector):
        """测试 hl_copy_configs 表结构一致性"""
        model_columns = self._get_model_columns(HLCopyConfig)
        table_columns = self._get_table_columns(inspector, 'hl_copy_configs')

        # 模型中有但表中没有的列
        missing_in_db = model_columns - table_columns

        # 表中有但模型中没有的列（可能是遗留列，可以警告）
        extra_in_db = table_columns - model_columns

        if missing_in_db:
            pytest.fail(
                f"模型定义的列在数据库中不存在: {missing_in_db}\n"
                f"模型列: {model_columns}\n"
                f"数据库列: {table_columns}"
            )

        print(f"✓ hl_copy_configs 表结构一致 (模型: {len(model_columns)} 列, 数据库: {len(table_columns)} 列)")

    def test_hl_wallets_schema(self, inspector):
        """测试 hl_wallets 表结构一致性"""
        model_columns = self._get_model_columns(HLWallet)
        table_columns = self._get_table_columns(inspector, 'hl_wallets')

        missing_in_db = model_columns - table_columns

        if missing_in_db:
            pytest.fail(f"模型定义的列在数据库中不存在: {missing_in_db}")

        print(f"✓ hl_wallets 表结构一致")

    def test_binance_kol_accounts_schema(self, inspector):
        """测试 binance_kol_accounts 表结构一致性"""
        model_columns = self._get_model_columns(BinanceKolAccount)
        table_columns = self._get_table_columns(inspector, 'binance_kol_accounts')

        missing_in_db = model_columns - table_columns

        if missing_in_db:
            pytest.fail(f"模型定义的列在数据库中不存在: {missing_in_db}")

        print(f"✓ binance_kol_accounts 表结构一致")

    def test_gate_kol_accounts_schema(self, inspector):
        """测试 gate_kol_accounts 表结构一致性"""
        model_columns = self._get_model_columns(GateKolAccount)
        table_columns = self._get_table_columns(inspector, 'gate_kol_accounts')

        missing_in_db = model_columns - table_columns

        if missing_in_db:
            pytest.fail(f"模型定义的列在数据库中不存在: {missing_in_db}")

        print(f"✓ gate_kol_accounts 表结构一致")

    def test_binance_portfolio_data_schema(self, inspector):
        """测试 binance_portfolio_data 表结构一致性"""
        model_columns = self._get_model_columns(BinancePortfolioData)
        table_columns = self._get_table_columns(inspector, 'binance_portfolio_data')

        missing_in_db = model_columns - table_columns

        if missing_in_db:
            pytest.fail(f"模型定义的列在数据库中不存在: {missing_in_db}")

        print(f"✓ binance_portfolio_data 表结构一致")

    def test_gate_portfolio_data_schema(self, inspector):
        """测试 gate_portfolio_data 表结构一致性"""
        model_columns = self._get_model_columns(GatePortfolioData)
        table_columns = self._get_table_columns(inspector, 'gate_portfolio_data')

        missing_in_db = model_columns - table_columns

        if missing_in_db:
            pytest.fail(f"模型定义的列在数据库中不存在: {missing_in_db}")

        print(f"✓ gate_portfolio_data 表结构一致")

    def test_hl_copy_positions_schema(self, inspector):
        """测试 hl_copy_positions 表结构一致性"""
        model_columns = self._get_model_columns(HLCopyPosition)
        table_columns = self._get_table_columns(inspector, 'hl_copy_positions')

        missing_in_db = model_columns - table_columns

        if missing_in_db:
            pytest.fail(f"模型定义的列在数据库中不存在: {missing_in_db}")

        print(f"✓ hl_copy_positions 表结构一致")

    def test_hl_copy_trades_schema(self, inspector):
        """测试 hl_copy_trades 表结构一致性"""
        model_columns = self._get_model_columns(HLCopyTrade)
        table_columns = self._get_table_columns(inspector, 'hl_copy_trades')

        missing_in_db = model_columns - table_columns

        if missing_in_db:
            pytest.fail(f"模型定义的列在数据库中不存在: {missing_in_db}")

        print(f"✓ hl_copy_trades 表结构一致")


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
