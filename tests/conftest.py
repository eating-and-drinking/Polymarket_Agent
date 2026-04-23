"""
Pytest configuration for backend tests
"""
import pytest
import asyncio
from contextlib import asynccontextmanager
from httpx import AsyncClient, ASGITransport
from fastapi import FastAPI
from app.api.api_v1.api import api_router


# Session-scoped event loop - 整个测试会话只用一个 loop
@pytest.fixture(scope="session")
def event_loop():
    """创建一个 session 级别的事件循环。"""
    policy = asyncio.get_event_loop_policy()
    loop = policy.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture(scope="function")
def test_app():
    """创建测试用的 FastAPI 应用，跳过外部服务初始化"""

    @asynccontextmanager
    async def test_lifespan(app: FastAPI):
        """测试用的 lifespan，不启动外部服务"""
        logger = __import__('app.utils.logger', fromlist=['setup_logger']).setup_logger(__name__)
        logger.info("测试环境：跳过服务初始化")
        yield

    app = FastAPI(lifespan=test_lifespan)
    app.include_router(api_router, prefix="/api/v1")

    return app


@pytest.fixture(scope="function")
async def client(test_app):
    """创建异步测试客户端"""
    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
