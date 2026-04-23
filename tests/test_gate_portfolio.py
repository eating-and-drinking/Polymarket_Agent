"""
Gate 跟单 Portfolio API 测试用例

使用真实的 PostgreSQL 数据库进行集成测试
"""
import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.models.hyperliquid_models import GatePortfolioData
from app.core.database import get_async_db, AsyncSessionLocal
from app.api.api_v1.api import api_router


@pytest.fixture(scope="function")
def test_app():
    """创建测试用的 FastAPI 应用"""
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def test_lifespan(app: FastAPI):
        yield

    app = FastAPI(lifespan=test_lifespan)
    app.include_router(api_router, prefix="/api/v1")

    # 覆盖数据库依赖 - 使用真实的 AsyncSessionLocal
    async def override_get_async_db():
        async with AsyncSessionLocal() as session:
            yield session

    app.dependency_overrides[get_async_db] = override_get_async_db

    return app


@pytest_asyncio.fixture(scope="function")
async def client(test_app):
    """创建异步测试客户端"""
    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


async def get_real_trader() -> GatePortfolioData:
    """获取数据库中的真实交易员数据（独立 session）"""
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(GatePortfolioData).filter(
                GatePortfolioData.is_active == True,
                GatePortfolioData.detail_raw.isnot(None)
            )
        )
        trader = result.scalars().first()

        if not trader:
            result = await session.execute(
                select(GatePortfolioData).filter(GatePortfolioData.is_active == True)
            )
            trader = result.scalars().first()

        if not trader:
            pytest.skip("数据库中没有测试数据，请先运行爬虫脚本")

        # 返回一个 detached 的对象（只读）
        await session.refresh(trader)
        return trader


@pytest.mark.asyncio
async def test_traders_list(client):
    """测试交易员列表接口"""
    response = await client.get("/api/v1/gate-portfolio/traders?page=1&page_size=10")
    assert response.status_code == 200
    data = response.json()
    print(f"交易员列表: {data.get('total', 0)} 条")
    assert "data" in data
    assert "total" in data
    assert isinstance(data["data"], list)


@pytest.mark.asyncio
async def test_trader_detail(client):
    """测试交易员详情接口"""
    trader = await get_real_trader()
    response = await client.get(f"/api/v1/gate-portfolio/{trader.portfolio_id}/detail")
    assert response.status_code == 200
    data = response.json()

    # 验证基础字段
    assert data["portfolio_id"] == trader.portfolio_id
    assert data["nickname"] == trader.nickname
    assert data["aum"] == trader.aum
    assert data["followers"] == trader.followers

    # 验证新增字段
    assert "total_copy_count" in data
    assert "start_time" in data
    assert "sharp_ratio" in data
    assert "trade_num" in data
    assert "win_num" in data
    assert "loss_num" in data
    assert "max_drawdown" in data
    assert "profit_sharing_rate" in data
    assert "duration_days" in data
    assert "min_follow_amount" in data
    assert "max_follow_amount" in data
    assert "status" in data
    assert "level" in data

    print(f"交易员详情: {data['nickname']}, total_copy={data.get('total_copy_count')}, sharp={data.get('sharp_ratio')}")


@pytest.mark.asyncio
async def test_trader_detail_fields_alignment(client):
    """验证详情接口返回的字段与数据库对齐"""
    trader = await get_real_trader()
    response = await client.get(f"/api/v1/gate-portfolio/{trader.portfolio_id}/detail")
    assert response.status_code == 200
    data = response.json()

    # 验证新增字段与数据库一致
    assert data["total_copy_count"] == trader.total_copy_count
    assert data["trade_num"] == trader.trade_num
    assert data["win_num"] == trader.win_num
    assert data["loss_num"] == trader.loss_num
    assert data["max_drawdown"] == trader.max_drawdown
    assert data["profit_sharing_rate"] == trader.profit_sharing_rate
    assert data["duration_days"] == trader.duration_days
    assert data["status"] == trader.status
    assert data["level"] == trader.level


@pytest.mark.asyncio
async def test_trader_not_found(client):
    """测试不存在的交易员"""
    response = await client.get("/api/v1/gate-portfolio/nonexistent_id/detail")
    assert response.status_code == 404
    assert "detail" in response.json()


@pytest.mark.asyncio
async def test_trader_roi(client):
    """测试收益率曲线接口"""
    trader = await get_real_trader()
    response = await client.get(f"/api/v1/gate-portfolio/{trader.portfolio_id}/roi")
    assert response.status_code == 200
    data = response.json()
    assert data["portfolio_id"] == trader.portfolio_id
    assert "data" in data


@pytest.mark.asyncio
async def test_trader_pnl(client):
    """测试盈亏曲线接口"""
    trader = await get_real_trader()
    response = await client.get(f"/api/v1/gate-portfolio/{trader.portfolio_id}/pnl")
    assert response.status_code == 200
    data = response.json()
    assert data["portfolio_id"] == trader.portfolio_id
    assert "data" in data


@pytest.mark.asyncio
async def test_trader_performance(client):
    """测试项目表现接口"""
    trader = await get_real_trader()
    response = await client.get(f"/api/v1/gate-portfolio/{trader.portfolio_id}/performance")
    assert response.status_code == 200
    data = response.json()
    assert data["portfolio_id"] == trader.portfolio_id
    assert "data" in data
    assert isinstance(data["data"], list)


@pytest.mark.asyncio
async def test_trader_orders(client):
    """测试订单历史接口"""
    trader = await get_real_trader()
    response = await client.get(f"/api/v1/gate-portfolio/{trader.portfolio_id}/orders")
    assert response.status_code == 200
    data = response.json()
    assert data["portfolio_id"] == str(trader.portfolio_id)
    assert "data" in data


@pytest.mark.asyncio
async def test_trader_followers(client):
    """测试跟单者列表接口"""
    trader = await get_real_trader()
    response = await client.get(f"/api/v1/gate-portfolio/{trader.portfolio_id}/followers")
    assert response.status_code == 200
    data = response.json()
    assert data["portfolio_id"] == trader.portfolio_id
    assert "data" in data


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
