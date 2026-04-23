"""测试交易信号发布功能

验证 SignalPublisher 是否正常工作，发布的消息格式是否正确。
"""

import asyncio
import json
import sys

sys.path.insert(0, ".")

from backend.follower.pubsub.publisher import SignalPublisher
from backend.follower.schemas.kol import KolTradeEvent


async def main():
    # 初始化 Redis
    from backend.follower.core.redis import get_redis, init_redis

    await init_redis()
    redis = await get_redis()

    publisher = SignalPublisher()

    # 创建测试信号 (模拟 Hyperliquid KOL 交易)
    # HL: 用 wallet 标识，kol_id 为 None
    hl_event = KolTradeEvent(
        type="kol_trade",
        platform="hyperliquid",
        kol_id=None,
        wallet="0x1234567890abcdef1234567890abcdef12345678",
        coin="BTC",
        side="Buy",
        sz="0.01",
        px="50000.0",
        value="500.0",
        tid=1234567890,
        hash="0xabcdef1234567890abcdef1234567890abcdef1234567890abcdef12345678",
        time=1700000000000,
    )

    # 创建测试信号 (模拟 Binance KOL 交易)
    # Binance: 用 kol_id 标识，wallet 为 None
    bn_event = KolTradeEvent(
        type="kol_trade",
        platform="binance",
        kol_id=2,
        wallet=None,
        coin="ETH",
        side="Sell",
        sz="1.5",
        px="3000.0",
        value="4500.0",
        tid=9876543210,
        hash="bn_123456789",
        time=1700001000000,
    )

    # 订阅信号频道
    await redis.pubsub().subscribe("kol:signal:0x1234567890abcdef1234567890abcdef12345678", "kol:signal:2")
    pubsub = redis.pubsub()
    await pubsub.subscribe("kol:signal:0x1234567890abcdef1234567890abcdef12345678", "kol:signal:2")
    print("已订阅 kol:signal:0x1234567890abcdef1234567890abcdef12345678 和 kol:signal:2")

    # 发布 Hyperliquid 信号
    print("\n========== 测试 Hyperliquid 信号 ==========")
    await publisher.publish_trade_signal(hl_event)
    print(
        f"已发布: platform={hl_event.platform}, wallet={hl_event.wallet}, "
        f"{hl_event.side} {hl_event.sz} {hl_event.coin} @ {hl_event.px}"
    )

    await asyncio.sleep(0.5)

    # 接收消息
    print("\n========== 接收消息 ==========")
    message_count = 0
    async for msg in pubsub.listen():
        if msg["type"] == "message":
            message_count += 1
            data = json.loads(msg["data"])
            print(f"\n频道: {msg['channel']}")
            print(f"消息内容:")
            print(json.dumps(data, indent=2))

            if message_count >= 2:
                break

    print(f"\n========== 共接收 {message_count} 条消息 ==========")

    # 测试 Binance 信号
    print("\n========== 测试 Binance 信号 ==========")
    await publisher.publish_trade_signal(bn_event)
    print(
        f"已发布: platform={bn_event.platform}, kol_id={bn_event.kol_id}, "
        f"{bn_event.side} {bn_event.sz} {bn_event.coin} @ {bn_event.px}"
    )

    await asyncio.sleep(0.5)

    async for msg in pubsub.listen():
        if msg["type"] == "message":
            data = json.loads(msg["data"])
            print(f"\n频道: {msg['channel']}")
            print(f"消息内容:")
            print(json.dumps(data, indent=2))
            break

    await pubsub.unsubscribe()
    await pubsub.aclose()
    print("\n测试完成!")


if __name__ == "__main__":
    asyncio.run(main())
