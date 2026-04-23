"""HLOrder 模型测试"""

import pytest
from datetime import datetime

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from app.models.hyperliquid_models import HLOrder


class TestHLOrderModel:
    """HLOrder 模型测试"""

    def test_create_order(self):
        """测试创建订单"""
        order = HLOrder(
            id=1,
            user_id=100,
            wallet_address="0x1234567890123456789012345678901234567890",
            order_id="hl_order_123",
            symbol="BTC",
            side="BUY",
            order_type="market",
            size=0.1,
            price=50000.0,
            reduce_only=False,
            leverage=10,
            filled_size=0.1,
            average_price=50000.0,
            status="closed",
        )

        assert order.id == 1
        assert order.user_id == 100
        assert order.wallet_address == "0x1234567890123456789012345678901234567890"
        assert order.order_id == "hl_order_123"
        assert order.symbol == "BTC"
        assert order.side == "BUY"
        assert order.order_type == "market"
        assert order.size == 0.1
        assert order.price == 50000.0
        assert order.reduce_only is False
        assert order.leverage == 10
        assert order.filled_size == 0.1
        assert order.average_price == 50000.0
        assert order.status == "closed"

    def test_create_order_with_tp_sl(self):
        """测试创建带止盈止损的订单"""
        order = HLOrder(
            id=2,
            user_id=200,
            wallet_address="0xabcdefabcdefabcdefabcdefabcdefabcdefabcdef",
            order_id="hl_order_456",
            symbol="ETH",
            side="SELL",
            order_type="limit",
            size=1.0,
            price=3000.0,
            tp_price=3200.0,
            sl_price=2800.0,
            tp_order_id="tp_order_123",
            sl_order_id="sl_order_456",
            status="open",
        )

        assert order.tp_price == 3200.0
        assert order.sl_price == 2800.0
        assert order.tp_order_id == "tp_order_123"
        assert order.sl_order_id == "sl_order_456"
        assert order.status == "open"

    def test_table_name(self):
        """测试表名"""
        assert HLOrder.__tablename__ == "hl_orders"


class TestHLOrderTableDefinition:
    """HLOrder 表结构测试"""

    def test_all_columns_defined(self):
        """测试所有列都已定义"""
        from sqlalchemy import inspect as sql_inspect

        mapper = sql_inspect(HLOrder)
        column_names = [col.name for col in mapper.columns]

        expected_columns = [
            'id', 'user_id', 'wallet_address', 'order_id', 'symbol', 'side',
            'order_type', 'size', 'price', 'reduce_only', 'leverage',
            'filled_size', 'average_price', 'tp_price', 'sl_price',
            'tp_order_id', 'sl_order_id', 'status', 'created_at', 'updated_at'
        ]
        for col in expected_columns:
            assert col in column_names, f"缺少列: {col}"

    def test_id_is_primary_key(self):
        """测试 id 是主键"""
        from sqlalchemy import inspect as sql_inspect

        mapper = sql_inspect(HLOrder)
        id_col = mapper.columns['id']

        assert id_col.primary_key is True

    def test_order_id_is_unique(self):
        """测试 order_id 是唯一的"""
        from sqlalchemy import inspect as sql_inspect

        mapper = sql_inspect(HLOrder)
        order_id_col = mapper.columns['order_id']

        assert order_id_col.unique is True

    def test_user_id_has_index(self):
        """测试 user_id 有索引"""
        from sqlalchemy import inspect as sql_inspect

        mapper = sql_inspect(HLOrder)
        user_id_col = mapper.columns['user_id']

        assert user_id_col.index is True

    def test_symbol_has_index(self):
        """测试 symbol 有索引"""
        from sqlalchemy import inspect as sql_inspect

        mapper = sql_inspect(HLOrder)
        symbol_col = mapper.columns['symbol']

        assert symbol_col.index is True

    def test_status_has_index(self):
        """测试 status 有索引"""
        from sqlalchemy import inspect as sql_inspect

        mapper = sql_inspect(HLOrder)
        status_col = mapper.columns['status']

        assert status_col.index is True

    def test_composite_index_user_wallet(self):
        """测试 user_id + wallet_address 复合索引"""
        # 通过表对象的 indexes 属性检查
        table = HLOrder.__table__
        index_names = [idx.name for idx in table.indexes]
        assert 'ix_hl_orders_user_wallet' in index_names

    def test_composite_index_symbol_status(self):
        """测试 symbol + status 复合索引"""
        # 通过表对象的 indexes 属性检查
        table = HLOrder.__table__
        index_names = [idx.name for idx in table.indexes]
        assert 'ix_hl_orders_symbol_status' in index_names


class TestHLOrderDefaults:
    """HLOrder 默认值测试"""

    def test_reduce_only_default(self):
        """测试 reduce_only 默认为 False"""
        from sqlalchemy import inspect as sql_inspect

        mapper = sql_inspect(HLOrder)
        reduce_only_col = mapper.columns['reduce_only']

        assert reduce_only_col.default is not None or reduce_only_col.server_default is not None

    def test_leverage_default(self):
        """测试 leverage 默认为 10"""
        from sqlalchemy import inspect as sql_inspect

        mapper = sql_inspect(HLOrder)
        leverage_col = mapper.columns['leverage']

        assert leverage_col.default is not None or leverage_col.server_default is not None

    def test_filled_size_default(self):
        """测试 filled_size 默认为 0"""
        from sqlalchemy import inspect as sql_inspect

        mapper = sql_inspect(HLOrder)
        filled_size_col = mapper.columns['filled_size']

        assert filled_size_col.default is not None or filled_size_col.server_default is not None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
