"""测试脚本：向 Redis 发送 KOL 消息，验证 follower 行为"""

import asyncio
import json
import sys

sys.path.insert(0, ".")

from backend.follower.core.redis import get_redis


async def main():
    redis = await get_redis()
    pubsub = redis.pubsub()

    # kol:add 消息 (Hyperliquid)
    hl_message = {
        "type": "kol:add",
        "id": 999,  # 用一个测试 ID
        "platform": "hyperliquid",
        "kol_address": "0x1234567890abcdef1234567890abcdef12345678",
        "is_active": True,
        "is_testnet": False,
    }

    # kol:add 消息 (Binance testnet)
    bn_message = {
        "type": "kol:add",
        "id": 998,  # 用一个测试 ID
        "platform": "binance",
        "api_key": "test_api_key",
        "api_secret": "test_secret",
        "is_active": True,
        "is_testnet": True,
    }

    # kol:remove 消息
    remove_message = {
        "type": "kol:remove",
        "kol_id": 999,
    }

    print("发送 kol:add (Hyperliquid)...")
    await redis.publish("kol:add", json.dumps(hl_message))
    print(f"  已发送: {hl_message}")

    await asyncio.sleep(1)

    print("发送 kol:add (Binance)...")
    await redis.publish("kol:add", json.dumps(bn_message))
    print(f"  已发送: {bn_message}")

    await asyncio.sleep(1)

    print("发送 kol:remove...")
    await redis.publish("kol:remove", json.dumps(remove_message))
    print(f"  已发送: {remove_message}")

    await pubsub.close()
    print("Done!")


if __name__ == "__main__":
    asyncio.run(main())
