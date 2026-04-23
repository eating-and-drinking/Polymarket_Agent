"""
Hyperliquid 排行榜 API 集成测试

使用数据库中的真实数据进行测试
"""
import pytest
from fastapi import FastAPI
from contextlib import asynccontextmanager

from app.models.hyperliquid_models import HLWallet
from app.core.database import SessionLocal
from app.api.api_v1.api import api_router
from sqlalchemy.orm import Session


def create_test_app():
    """创建独立的测试app，跳过所有外部服务初始化"""
    @asynccontextmanager
    async def test_lifespan(app: FastAPI):
        yield

    app = FastAPI(lifespan=test_lifespan)
    app.include_router(api_router, prefix="/api/v1")
    return app


@pytest.fixture(scope="function")
async def client():
    """创建异步测试客户端"""
    from httpx import AsyncClient, ASGITransport
    test_app = create_test_app()
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://test") as ac:
        yield ac


@pytest.fixture(scope="function")
def db_session():
    """获取数据库会话"""
    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture(scope="function")
def real_wallet(db_session):
    """获取数据库中的真实钱包数据"""
    wallet = db_session.query(HLWallet).filter(
        HLWallet.is_active == True,
        HLWallet.stats_all.isnot(None)
    ).first()
    if wallet:
        yield wallet
    else:
        # 降级获取任意活跃钱包
        wallet = db_session.query(HLWallet).filter(
            HLWallet.is_active == True
        ).first()
        if wallet:
            yield wallet
        else:
            pytest.skip("数据库中没有测试数据，请先运行钱包同步脚本")


class TestLeaderboardAPI:
    """排行榜 API 集成测试"""

    @pytest.mark.asyncio
    async def test_leaderboard_default_params(self, client, db_session):
        """测试默认参数获取排行榜"""
        # 检查有 stats_7d 数据的活跃钱包数量（过滤后）
        count_with_stats = db_session.query(HLWallet).filter(
            HLWallet.is_active == True,
            HLWallet.stats_7d.isnot(None)
        ).count()

        response = await client.get("/api/v1/hyperliquid/wallets/leaderboard")

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert "data" in data
        assert "total" in data
        # 如果有数据，返回的total应该大于0且不超过有stats_7d的数量
        if count_with_stats > 0:
            assert data["total"] > 0
            assert data["total"] <= count_with_stats

    @pytest.mark.asyncio
    async def test_leaderboard_with_pagination(self, client):
        """测试分页参数"""
        response = await client.get("/api/v1/hyperliquid/wallets/leaderboard?page=1&page_size=5")

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert len(data["data"]) <= 5

    @pytest.mark.asyncio
    async def test_leaderboard_period_7d(self, client):
        """测试 7d 周期"""
        response = await client.get("/api/v1/hyperliquid/wallets/leaderboard?period=7d")

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True

    @pytest.mark.asyncio
    async def test_leaderboard_period_30d(self, client):
        """测试 30d 周期"""
        response = await client.get("/api/v1/hyperliquid/wallets/leaderboard?period=30d")

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True

    @pytest.mark.asyncio
    async def test_leaderboard_period_90d(self, client):
        """测试 90d 周期"""
        response = await client.get("/api/v1/hyperliquid/wallets/leaderboard?period=90d")

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True

    @pytest.mark.asyncio
    async def test_leaderboard_sort_by_pnl(self, client):
        """测试按 pnl 排序"""
        response = await client.get("/api/v1/hyperliquid/wallets/leaderboard?sort_by=pnl&order=desc")

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True

    @pytest.mark.asyncio
    async def test_leaderboard_sort_by_roi(self, client):
        """测试按 roi 排序"""
        response = await client.get("/api/v1/hyperliquid/wallets/leaderboard?sort_by=roi&order=desc")

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True

    @pytest.mark.asyncio
    async def test_leaderboard_sort_by_win_rate(self, client):
        """测试按 win_rate 排序"""
        response = await client.get("/api/v1/hyperliquid/wallets/leaderboard?sort_by=win_rate&order=desc")

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True

    @pytest.mark.asyncio
    async def test_leaderboard_sort_by_aum(self, client):
        """测试按 aum 排序"""
        response = await client.get("/api/v1/hyperliquid/wallets/leaderboard?sort_by=aum&order=desc")

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True

    @pytest.mark.asyncio
    async def test_leaderboard_sort_by_long_pnl(self, client):
        """测试按 long_pnl 排序"""
        response = await client.get("/api/v1/hyperliquid/wallets/leaderboard?sort_by=long_pnl&order=desc")

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True

    @pytest.mark.asyncio
    async def test_leaderboard_sort_by_short_pnl(self, client):
        """测试按 short_pnl 排序"""
        response = await client.get("/api/v1/hyperliquid/wallets/leaderboard?sort_by=short_pnl&order=desc")

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True

    @pytest.mark.asyncio
    async def test_leaderboard_sort_by_total_trades(self, client):
        """测试按 total_trades 排序"""
        response = await client.get("/api/v1/hyperliquid/wallets/leaderboard?sort_by=total_trades&order=desc")

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True

    @pytest.mark.asyncio
    async def test_leaderboard_order_asc(self, client):
        """测试升序排序"""
        response = await client.get("/api/v1/hyperliquid/wallets/leaderboard?sort_by=roi&order=asc")

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True

    @pytest.mark.asyncio
    async def test_leaderboard_invalid_period(self, client):
        """测试无效周期参数（应回退到默认 7d）"""
        response = await client.get("/api/v1/hyperliquid/wallets/leaderboard?period=invalid")

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True

    @pytest.mark.asyncio
    async def test_leaderboard_invalid_sort_by(self, client):
        """测试无效排序字段（应回退到默认 roi）"""
        response = await client.get("/api/v1/hyperliquid/wallets/leaderboard?sort_by=invalid")

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True


class TestLeaderboardResponseFields:
    """排行榜响应字段测试"""

    @pytest.mark.asyncio
    async def test_response_has_binance_fields(self, client, real_wallet):
        """测试响应包含 Binance 兼容字段"""
        response = await client.get("/api/v1/hyperliquid/wallets/leaderboard?page_size=1")

        assert response.status_code == 200
        data = response.json()

        if len(data["data"]) > 0:
            wallet = data["data"][0]
            # 验证统一字段
            assert "nickname" in wallet
            assert "aum" in wallet
            assert "pnl" in wallet
            assert "win_rate" in wallet
            # 验证多周期数据
            assert "roi_data" in wallet
            assert "pnl_data" in wallet
            assert "mdd_data" in wallet
            assert "win_rate_data" in wallet
            # 验证扩展字段
            assert "followers" in wallet
            assert "max_copy" in wallet
            assert "copier_pnl" in wallet
            assert "portfolio_type" in wallet
            # 验证 portfolio_type 为 hyperliquid
            assert wallet["portfolio_type"] == "hyperliquid"

    @pytest.mark.asyncio
    async def test_response_has_period_combinations(self, client, real_wallet):
        """测试响应包含所有周期组合数据"""
        response = await client.get("/api/v1/hyperliquid/wallets/leaderboard?page_size=1")

        assert response.status_code == 200
        data = response.json()

        if len(data["data"]) > 0:
            wallet = data["data"][0]
            # 验证 roi_data 包含 7d, 30d, 90d
            assert "7d" in wallet["roi_data"]
            assert "30d" in wallet["roi_data"]
            assert "90d" in wallet["roi_data"]
            # 验证 pnl_data 包含 7d, 30d, 90d
            assert "7d" in wallet["pnl_data"]
            assert "30d" in wallet["pnl_data"]
            assert "90d" in wallet["pnl_data"]


class TestAll21Combinations:
    """测试所有 21 种排序组合"""

    @pytest.mark.parametrize("period", ["7d", "30d", "90d"])
    @pytest.mark.parametrize("sort_by", ["pnl", "win_rate", "aum", "roi", "long_pnl", "short_pnl", "total_trades"])
    @pytest.mark.asyncio
    async def test_all_combinations(self, client, period, sort_by):
        """测试所有 21 种 period × sort_by 组合"""
        response = await client.get(
            f"/api/v1/hyperliquid/wallets/leaderboard?period={period}&sort_by={sort_by}&order=desc"
        )

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
