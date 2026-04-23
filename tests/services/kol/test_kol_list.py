"""
KOL 列表接口测试
"""
import os
import socket
from urllib.parse import urlparse

os.environ.setdefault('SECRET_KEY', 'test-secret-key-12345678901234567890')

import pytest
from app.core.config import DATABASE_URL
from app.api.endpoints.kol import KolListResponse, KolListItem, KolStats, router


def _database_available(database_url: str) -> bool:
    parsed = urlparse(database_url)
    host = parsed.hostname or "localhost"
    port = parsed.port or 5432
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


class TestKolListModels:
    """KOL 列表模型测试"""

    def test_kol_list_response_model(self):
        """测试响应模型"""
        response = KolListResponse(
            success=True,
            data=[],
            total=0,
            timestamp=1234567890
        )

        assert response.success is True
        assert response.data == []
        assert response.total == 0
        assert response.timestamp == 1234567890

    def test_kol_list_item_hyperliquid(self):
        """测试 Hyperliquid KOL 列表项"""
        item = KolListItem(
            id=1,
            platform="hyperliquid",
            username="trader1",
            display_address="0x123...abc",
            stats=KolStats(pnl_7d=10.5, win_rate=65.0, total_trades=100),
            is_active=True,
            created_at="2024-01-01T00:00:00"
        )

        assert item.platform == "hyperliquid"
        assert item.stats.pnl_7d == 10.5
        assert item.stats.win_rate == 65.0
        assert item.stats.total_trades == 100

    def test_kol_list_item_binance(self):
        """测试 Binance KOL 列表项"""
        item = KolListItem(
            id=2,
            platform="binance",
            username="binance_trader",
            display_address="Main Account",
            is_active=True,
            created_at="2024-01-01T00:00:00"
        )

        assert item.platform == "binance"
        assert item.stats is None

    def test_kol_list_item_gate(self):
        """测试 Gate KOL 列表项"""
        item = KolListItem(
            id=3,
            platform="gate",
            username="gate_trader",
            display_address="Gate Account",
            is_active=False,
            created_at="2024-01-01T00:00:00"
        )

        assert item.platform == "gate"
        assert item.is_active is False

    def test_kol_stats_model(self):
        """测试统计数据模型"""
        stats = KolStats(
            pnl_24h=5.5,
            pnl_7d=12.3,
            win_rate=68.5,
            total_trades=200
        )

        assert stats.pnl_24h == 5.5
        assert stats.pnl_7d == 12.3
        assert stats.win_rate == 68.5
        assert stats.total_trades == 200

    def test_kol_stats_partial(self):
        """测试部分统计数据"""
        stats = KolStats(pnl_7d=10.0)

        assert stats.pnl_7d == 10.0
        assert stats.win_rate is None
        assert stats.total_trades is None


class TestKolListSorting:
    """KOL 列表排序测试"""

    def test_sort_by_created_at(self):
        """测试按创建时间排序"""
        items = [
            KolListItem(id=1, platform="hyperliquid", username="a", is_active=True, created_at="2024-01-01"),
            KolListItem(id=2, platform="hyperliquid", username="b", is_active=True, created_at="2024-01-03"),
            KolListItem(id=3, platform="hyperliquid", username="c", is_active=True, created_at="2024-01-02"),
        ]

        # 按时间倒序
        items.sort(key=lambda x: x.created_at, reverse=True)

        assert items[0].id == 2
        assert items[1].id == 3
        assert items[2].id == 1


class TestKolListEndpoint:
    """KOL 列表接口测试"""

    def test_kol_list_endpoint_exists(self):
        """测试接口存在"""
        routes = [r.path for r in router.routes]
        assert "/list" in routes

    @pytest.mark.asyncio
    async def test_kol_list_api_call(self, client):
        """测试 KOL 列表 API 调用"""
        if not _database_available(DATABASE_URL):
            pytest.skip("Database not available for KOL list API test")

        # 测试不带参数
        response = await client.get('/api/v1/kol/list')
        assert response.status_code == 200
        data = response.json()
        assert "success" in data
        assert "data" in data
        assert "total" in data
        assert "timestamp" in data

        # 测试过滤平台参数
        response = await client.get('/api/v1/kol/list?platform=hyperliquid')
        assert response.status_code == 200

        # 测试排序参数
        response = await client.get('/api/v1/kol/list?sort_by=performance')
        assert response.status_code == 200

        # 测试数量限制
        response = await client.get('/api/v1/kol/list?limit=10')
        assert response.status_code == 200
        data = response.json()
        assert len(data["data"]) <= 10


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
