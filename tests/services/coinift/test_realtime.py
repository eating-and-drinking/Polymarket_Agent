#!/usr/bin/env python
"""
Coinift 服务真实 API 测试

运行方式：
    python tests/services/coinift/test_realtime.py

注意：
    1. 需要先在 .env 中配置 COINIFT_EMAIL 和 COINIFT_PASSWORD
    2. 需要设置代理（HTTP_PROXY/HTTPS_PROXY）访问币印网站
"""
import asyncio
import sys
import os

import pytest

# 添加 backend 路径
backend_path = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, backend_path)

from app.services.coinift import get_coinift_service  # noqa: E402


pytestmark = pytest.mark.skipif(
    os.getenv("RUN_REAL_COINIFT_TESTS") != "1",
    reason="Coinift realtime API test requires explicit RUN_REAL_COINIFT_TESTS=1 opt-in",
)


async def test_all_apis():
    """测试所有 API"""
    service = get_coinift_service()

    print("=" * 60)
    print("Coinift API 真实测试")
    print("=" * 60)

    # 1. 测试获取交易员数据
    print("\n[1] 测试获取交易员数据...")
    try:
        result = await service.get_banker(coinSymbol="BTC", tradingType="realtime")
        print(f"  状态: 成功")
        print(f"  数据类型: {type(result)}")
        if isinstance(result, dict):
            print(f"  响应 keys: {list(result.keys())[:10]}...")
        else:
            print(f"  响应: {str(result)[:200]}...")
    except Exception as e:
        print(f"  状态: 失败")
        print(f"  错误: {e}")

    # 2. 测试获取报警列表
    print("\n[2] 测试获取报警列表...")
    try:
        result = await service.get_alerts(page=1, pageSize=20)
        print(f"  状态: 成功")
        print(f"  数据类型: {type(result)}")
        if isinstance(result, dict):
            print(f"  响应 keys: {list(result.keys())[:10]}...")
        else:
            print(f"  响应: {str(result)[:200]}...")
    except Exception as e:
        print(f"  状态: 失败")
        print(f"  错误: {e}")

    # 3. 测试获取战斗室数据
    print("\n[3] 测试获取战斗室数据...")
    try:
        result = await service.get_war_room(coinSymbol="BTC", timeframe="15min")
        print(f"  状态: 成功")
        print(f"  数据类型: {type(result)}")
        if isinstance(result, dict):
            print(f"  响应 keys: {list(result.keys())[:10]}...")
        else:
            print(f"  响应: {str(result)[:200]}...")
    except Exception as e:
        print(f"  状态: 失败")
        print(f"  错误: {e}")

    print("\n" + "=" * 60)
    print("测试完成")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(test_all_apis())
