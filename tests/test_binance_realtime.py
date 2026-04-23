"""测试币安实时交易监控

注意：这是一个集成测试，需要真实的币安 API 连接。
在单元测试环境中会跳过。
"""

import asyncio
import sys
import pytest
sys.path.insert(0, '.')

from app.services.binance.monitor_service import get_binance_monitor


@pytest.mark.skip(reason="需要真实的币安 API 连接")
async def test_realtime_events():
    """测试实时事件接收 - 集成测试，需要真实连接"""
    monitor = get_binance_monitor()

    # 统计
    event_count = {"ORDER_TRADE_UPDATE": 0, "ACCOUNT_UPDATE": 0, "other": 0}

    def event_callback(event):
        """事件回调 - 打印事件"""
        event_type = event.get("e", "unknown")
        event_count[event_type] = event_count.get(event_type, 0) + 1

        print(f"\n{'='*60}")
        print(f"收到事件: {event_type}")
        print(f"时间戳: {event.get('E', 'N/A')}")

        if event_type == "ORDER_TRADE_UPDATE":
            o = event.get("o", {})
            print(f"交易对: {o.get('s', 'N/A')}")
            print(f"方向: {o.get('S', 'N/A')}")  # BUY/SELL
            print(f"类型: {o.get('o', 'N/A')}")  # LIMIT/MARKET
            print(f"状态: {o.get('X', 'N/A')}")  # FILLED/NEW
            print(f"数量: {o.get('q', 'N/A')}")
            print(f"价格: {o.get('p', 'N/A')}")
            print(f"订单ID: {o.get('i', 'N/A')}")

        elif event_type == "ACCOUNT_UPDATE":
            a = event.get("a", {})
            print(f"更新类型: {a.get('m', 'N/A')}")  # DEPOSIT/WITHDRAW
            balances = a.get("B", [])
            for b in balances[:3]:  # 只显示前3个
                print(f"  资产: {b.get('a', 'N/A')}, 余额: {b.get('wb', 'N/A')}")

        print(f"用户ID: {event.get('_user_id', 'N/A')}")
        print(f"{'='*60}\n")

        # 统计
        if event_type == "ORDER_TRADE_UPDATE":
            event_count["ORDER_TRADE_UPDATE"] += 1
        elif event_type == "ACCOUNT_UPDATE":
            event_count["ACCOUNT_UPDATE"] += 1

    # 添加回调
    monitor.add_callback(event_callback)

    # 获取监控状态
    stats = monitor.get_all_stats()
    print(f"\n监控状态:")
    print(f"  运行中: {stats['running']}")
    print(f"  监控用户数: {stats['user_count']}")
    print(f"  KOL账户数: {stats['kol_account_count']}")
    print(f"  用户详情: {stats['users']}")

    print(f"\n监听中... 按 Ctrl+C 停止")
    print(f"统计: {event_count}")

    # 保持运行
    try:
        while True:
            await asyncio.sleep(10)
            print(f"\n当前统计: {event_count}")
    except KeyboardInterrupt:
        print("\n停止测试")


if __name__ == "__main__":
    asyncio.run(test_realtime_events())
