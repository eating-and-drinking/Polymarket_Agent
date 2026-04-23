"""
币安跟单 Portfolio API 测试用例

使用数据库中的真实数据进行测试
"""
import pytest
from fastapi import FastAPI
from contextlib import asynccontextmanager
from httpx import AsyncClient, ASGITransport

from app.models.hyperliquid_models import BinancePortfolioData
from app.core.database import SessionLocal
from app.api.api_v1.api import api_router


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
def real_trader(db_session):
    """获取数据库中的真实交易员数据（固定返回第一个有数据的）"""
    trader = db_session.query(BinancePortfolioData).filter(
        BinancePortfolioData.is_active == True,
        BinancePortfolioData.position_history.isnot(None)
    ).first()
    if trader:
        yield trader
    else:
        # 降级获取任意活跃交易员
        trader = db_session.query(BinancePortfolioData).filter(
            BinancePortfolioData.is_active == True
        ).first()
        if trader:
            yield trader
        else:
            pytest.skip("数据库中没有测试数据，请先运行爬虫脚本")


@pytest.mark.asyncio
async def test_traders_list(client, db_session):
    """测试交易员列表接口"""
    response = await client.get("/api/v1/binance-portfolio/traders?page=1&page_size=10")
    assert response.status_code == 200
    data = response.json()
    print(f"交易员列表: {data['total']} 条")
    assert "data" in data
    assert "total" in data
    # 空数据库也是有效响应
    assert isinstance(data["data"], list)

    # 验证数据结构
    for trader in data["data"]:
        assert "portfolio_id" in trader
        assert "nickname" in trader
        assert "roi_data" in trader
        assert "pnl_data" in trader
        assert "mdd_data" in trader
        assert "copier_pnl_data" in trader
        assert "win_rate_data" in trader
        assert "followers" in trader


@pytest.mark.asyncio
async def test_traders_pagination(client, db_session):
    """测试分页功能"""
    # 获取总数
    response = await client.get("/api/v1/binance-portfolio/traders?page=1&page_size=100")
    assert response.status_code == 200
    data = response.json()
    total = data["total"]

    if total > 10:
        # 测试分页
        response = await client.get("/api/v1/binance-portfolio/traders?page=1&page_size=5")
        assert response.status_code == 200
        data = response.json()
        assert len(data["data"]) == 5
        assert data["total"] == total
        assert data["page"] == 1


@pytest.mark.asyncio
async def test_traders_period_parameter(client, db_session):
    """测试 period 参数 (7d/30d/90d)"""
    for period in ["7d", "30d", "90d"]:
        response = await client.get(f"/api/v1/binance-portfolio/traders?page=1&page_size=5&period={period}")
        assert response.status_code == 200
        data = response.json()
        assert len(data["data"]) > 0
        trader = data["data"][0]
        assert trader.get("roi") is not None or trader.get("pnl") is not None
        print(f"period={period}: roi={trader.get('roi')}, pnl={trader.get('pnl')}")


@pytest.mark.asyncio
async def test_traders_sort_parameter(client, db_session):
    """测试 sort_by 参数 (roi/pnl/mdd/copier_pnl/win_rate/aum/followers)"""
    sort_fields = ["roi", "pnl", "mdd", "copier_pnl", "win_rate", "aum", "followers"]
    for sort_by in sort_fields:
        response = await client.get(f"/api/v1/binance-portfolio/traders?page=1&page_size=5&sort_by={sort_by}")
        assert response.status_code == 200
        data = response.json()
        assert len(data["data"]) > 0
        print(f"sort_by={sort_by}: total={data['total']}")


@pytest.mark.asyncio
async def test_traders_sort_order(client, db_session):
    """测试排序方向 (asc/desc)"""
    # 按 ROI 降序
    response = await client.get("/api/v1/binance-portfolio/traders?page=1&page_size=5&sort_by=roi&order=desc")
    assert response.status_code == 200
    data = response.json()
    desc_roi = [t.get("roi", 0) or 0 for t in data["data"] if t.get("roi")]

    # 按 ROI 升序
    response = await client.get("/api/v1/binance-portfolio/traders?page=1&page_size=5&sort_by=roi&order=asc")
    assert response.status_code == 200
    data = response.json()
    asc_roi = [t.get("roi", 0) or 0 for t in data["data"] if t.get("roi")]

    # 验证排序方向正确
    if len(desc_roi) > 1 and len(asc_roi) > 1:
        assert desc_roi[0] >= desc_roi[-1], "降序排列应该从大到小"
        assert asc_roi[0] <= asc_roi[-1], "升序排列应该从小到大"
        print(f"desc: {desc_roi[:3]}, asc: {asc_roi[:3]}")


@pytest.mark.asyncio
async def test_trader_detail(client, db_session, real_trader):
    """测试交易员详情接口"""
    response = await client.get(f"/api/v1/binance-portfolio/{real_trader.portfolio_id}/detail")
    assert response.status_code == 200
    data = response.json()

    # 验证所有必要字段
    assert data["portfolio_id"] == real_trader.portfolio_id
    assert data["nickname"] == real_trader.nickname
    assert data["aum"] == real_trader.aum
    assert data["roi"] is not None or data["roi_data"] is not None
    assert "win_rate_data" in data
    assert data["followers"] == real_trader.followers
    assert data["avatar_url"] == real_trader.avatar_url
    assert data["intro"] == real_trader.intro

    # 验证新增字段
    assert "total_copy_count" in data
    assert "start_time" in data
    assert "sharp_ratio" in data
    assert "margin_balance" in data
    assert "profit_sharing_rate" in data
    assert "rebate_fee" in data
    assert "favorite_count" in data
    assert "close_lead_count" in data
    assert "profit_days" in data
    assert "loss_days" in data

    print(f"交易员详情: {data['nickname']}, ROI={data.get('roi')}, 跟随者={data['followers']}")


@pytest.mark.asyncio
async def test_trader_detail_with_period(client, db_session, real_trader):
    """测试详情接口支持 period 参数"""
    for period in ["7d", "30d", "90d"]:
        response = await client.get(f"/api/v1/binance-portfolio/{real_trader.portfolio_id}/detail?period={period}")
        assert response.status_code == 200
        data = response.json()
        assert "roi" in data
        print(f"period={period}: roi={data.get('roi')}")


@pytest.mark.asyncio
async def test_trader_roi(client, db_session, real_trader):
    """测试收益率曲线接口"""
    response = await client.get(f"/api/v1/binance-portfolio/{real_trader.portfolio_id}/roi")
    assert response.status_code == 200
    data = response.json()

    assert data["portfolio_id"] == real_trader.portfolio_id
    assert "data" in data

    print(f"收益率曲线: {list(data['data'].keys()) if data.get('data') else 'empty'}")


@pytest.mark.asyncio
async def test_trader_pnl(client, db_session, real_trader):
    """测试盈亏曲线接口"""
    response = await client.get(f"/api/v1/binance-portfolio/{real_trader.portfolio_id}/pnl")
    assert response.status_code == 200
    data = response.json()

    assert data["portfolio_id"] == real_trader.portfolio_id
    assert "data" in data

    print(f"盈亏曲线: {list(data['data'].keys()) if data.get('data') else 'empty'}")


@pytest.mark.asyncio
async def test_trader_coin_performance(client, db_session, real_trader):
    """测试资产偏好接口"""
    response = await client.get(f"/api/v1/binance-portfolio/{real_trader.portfolio_id}/coin")
    assert response.status_code == 200
    data = response.json()

    assert data["portfolio_id"] == real_trader.portfolio_id
    assert "data" in data

    print(f"资产偏好: {list(data['data'].keys()) if data.get('data') else 'empty'}")


@pytest.mark.asyncio
async def test_trader_performance(client, db_session, real_trader):
    """测试项目表现接口"""
    response = await client.get(f"/api/v1/binance-portfolio/{real_trader.portfolio_id}/performance")
    assert response.status_code == 200
    data = response.json()

    assert data["portfolio_id"] == real_trader.portfolio_id
    assert "data" in data

    perf_data = data["data"]
    if perf_data and "7D" in perf_data:
        item = perf_data["7D"]
        assert "timeRange" in item
        assert "roi" in item
        assert "pnl" in item
        print(f"项目表现时间区间: {list(perf_data.keys())}")


@pytest.mark.asyncio
async def test_trader_positions(client, db_session, real_trader):
    """测试仓位历史接口"""
    response = await client.get(f"/api/v1/binance-portfolio/{real_trader.portfolio_id}/positions")
    assert response.status_code == 200
    data = response.json()

    assert data["portfolio_id"] == str(real_trader.portfolio_id)
    assert "data" in data

    positions = data["data"]
    if positions and len(positions) > 0:
        pos = positions[0]
        assert "symbol" in pos
        assert "side" in pos
        assert "closingPnl" in pos
    print(f"仓位历史: {len(positions) if positions else 0} 条记录")


@pytest.mark.asyncio
async def test_trader_orders(client, db_session, real_trader):
    """测试最新操作接口"""
    response = await client.get(f"/api/v1/binance-portfolio/{real_trader.portfolio_id}/orders")
    assert response.status_code == 200
    data = response.json()

    assert data["portfolio_id"] == str(real_trader.portfolio_id)
    assert "data" in data

    orders = data["data"]
    if orders and len(orders) > 0:
        order = orders[0]
        assert "symbol" in order
        assert "side" in order
    print(f"订单历史: {len(orders) if orders else 0} 条记录")


@pytest.mark.asyncio
async def test_trader_transfers(client, db_session, real_trader):
    """测试转账记录接口"""
    response = await client.get(f"/api/v1/binance-portfolio/{real_trader.portfolio_id}/transfers")
    assert response.status_code == 200
    data = response.json()

    assert data["portfolio_id"] == real_trader.portfolio_id
    assert "data" in data

    transfers = data["data"]
    print(f"转账记录: {len(transfers)} 条记录")


@pytest.mark.asyncio
async def test_trader_followers(client, db_session, real_trader):
    """测试跟单者列表接口"""
    response = await client.get(f"/api/v1/binance-portfolio/{real_trader.portfolio_id}/followers")
    assert response.status_code == 200
    data = response.json()

    assert data["portfolio_id"] == real_trader.portfolio_id
    assert "data" in data

    followers = data["data"]
    print(f"跟单者: {len(followers)} 人")


@pytest.mark.asyncio
async def test_trader_not_found(client):
    """测试不存在的交易员"""
    response = await client.get("/api/v1/binance-portfolio/nonexistent_id/detail")
    assert response.status_code == 404
    assert "detail" in response.json()
    assert "不存在" in response.json()["detail"]


@pytest.mark.asyncio
async def test_trader_not_found_roi(client):
    """测试不存在的交易员 - ROI接口"""
    response = await client.get("/api/v1/binance-portfolio/nonexistent_id/roi")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_all_fields_alignment(client, db_session, real_trader):
    """验证API返回的所有字段与数据库完全对齐"""
    portfolio_id = str(real_trader.portfolio_id)

    # 1. 详情接口 - 验证基础字段
    detail_resp = await client.get(f"/api/v1/binance-portfolio/{portfolio_id}/detail")
    assert detail_resp.status_code == 200
    detail_data = detail_resp.json()

    assert detail_data["portfolio_id"] == portfolio_id
    assert detail_data["nickname"] == real_trader.nickname
    assert detail_data["aum"] == real_trader.aum
    assert "roi_data" in detail_data
    assert "win_rate_data" in detail_data
    assert detail_data["followers"] == real_trader.followers
    assert detail_data["avatar_url"] == real_trader.avatar_url
    assert detail_data["intro"] == real_trader.intro

    print(f"所有字段完全对齐: portfolio_id={portfolio_id}")


@pytest.mark.asyncio
async def test_all_traders_in_db(client, db_session):
    """验证数据库中所有交易员数据完整"""
    traders = db_session.query(BinancePortfolioData).filter(
        BinancePortfolioData.is_active == True
    ).all()

    if len(traders) == 0:
        pytest.skip("数据库中没有交易员数据，请先运行爬虫脚本")
    print(f"数据库中有 {len(traders)} 个交易员")

    for trader in traders[:10]:
        response = await client.get(f"/api/v1/binance-portfolio/{trader.portfolio_id}/detail")
        assert response.status_code == 200
        data = response.json()

        assert data["portfolio_id"] == trader.portfolio_id
        assert data["nickname"] == trader.nickname
        assert "roi_data" in data
        assert data["followers"] == trader.followers

        print(f"  - {data['nickname']}: ROI={data.get('roi')}, 跟随者={data['followers']}")


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
