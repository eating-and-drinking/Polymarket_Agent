"""从 API 获取 KOL 数据并发送到 Redis 频道，测试 follower

测试场景：
1. kol:add 已有 KOL -> 幂等跳过
2. kol:add 新 KOL (假数据) -> 添加成功
3. kol:remove 假 KOL -> 移除成功
4. kol:update 已有 KOL -> 更新成功
"""

import asyncio
import json
import sys

sys.path.insert(0, ".")

import aiohttp
from backend.follower.core.redis import get_redis

# 生成假 KOL ID（数据库中不存在的）
FAKE_HL_KOL_ID = 99999
FAKE_BN_KOL_ID = 99998


async def main():
    # 1. 从 API 获取 KOL 数据
    follower_api_key = "jbsPhI82XZhU_oBocmU78JDLuuWPBjIYhR6FKwEohhc"
    api_base = "http://127.0.0.1:8000"

    async with aiohttp.ClientSession() as session:
        async with session.get(
            f"{api_base}/api/v1/follower/kol/accounts", headers={"X-Follower-Key": follower_api_key}
        ) as resp:
            if resp.status == 200:
                existing_kols = await resp.json()
                print(f"获取到 {len(existing_kols)} 个已有 KOL")
            else:
                print(f"获取 KOL 失败: {resp.status}")
                existing_kols = []

    # 2. 连接 Redis 发送消息
    from backend.follower.core.redis import init_redis

    await init_redis()
    redis = await get_redis()

    # ========== 场景1: kol:add 已有 KOL (应该幂等跳过) ==========
    print("\n========== 场景1: kol:add 已有 KOL (幂等测试) ==========")
    if existing_kols:
        existing = existing_kols[0]
        msg = {
            "type": "kol:add",
            "id": existing["id"],
            "platform": existing["platform"],
            "kol_address": existing.get("kol_address"),
            "api_key": existing.get("api_key"),
            "api_secret": existing.get("api_secret"),
            "is_active": existing["is_active"],
            "is_testnet": existing.get("is_testnet", False),
        }
        print(f"发送 kol:add 已有 KOL: id={existing['id']}, platform={existing['platform']}")
        await redis.publish("kol:add", json.dumps(msg))
        print("  -> 期望: follower 忽略此消息 (幂等)")

    await asyncio.sleep(1)

    # ========== 场景2: kol:add 新 KOL (假数据，应该添加成功) ==========
    print("\n========== 场景2: kol:add 新 KOL (假数据) ==========")

    # 假 HL KOL
    hl_msg = {
        "type": "kol:add",
        "id": FAKE_HL_KOL_ID,
        "platform": "hyperliquid",
        "kol_address": "0x" + "a" * 64,  # 64字符假地址
        "is_active": True,
        "is_testnet": False,
    }
    print(f"发送 kol:add 假 HL KOL: id={FAKE_HL_KOL_ID}")
    await redis.publish("kol:add", json.dumps(hl_msg))
    print("  -> 期望: follower 添加此 KOL")

    await asyncio.sleep(1)

    # 假 BN KOL
    bn_msg = {
        "type": "kol:add",
        "id": FAKE_BN_KOL_ID,
        "platform": "binance",
        "api_key": "fake_api_key_for_testing",
        "api_secret": "fake_secret_for_testing",
        "is_active": True,
        "is_testnet": True,
    }
    print(f"发送 kol:add 假 BN KOL: id={FAKE_BN_KOL_ID}")
    await redis.publish("kol:add", json.dumps(bn_msg))
    print("  -> 期望: follower 添加此 KOL")

    await asyncio.sleep(2)

    # ========== 场景3: kol:remove 假 KOL (应该移除成功) ==========
    print("\n========== 场景3: kol:remove 假 KOL ==========")

    remove_hl = {"type": "kol:remove", "kol_id": FAKE_HL_KOL_ID}
    print(f"发送 kol:remove HL KOL: id={FAKE_HL_KOL_ID}")
    await redis.publish("kol:remove", json.dumps(remove_hl))
    print("  -> 期望: follower 移除此 KOL")

    await asyncio.sleep(1)

    remove_bn = {"type": "kol:remove", "kol_id": FAKE_BN_KOL_ID}
    print(f"发送 kol:remove BN KOL: id={FAKE_BN_KOL_ID}")
    await redis.publish("kol:remove", json.dumps(remove_bn))
    print("  -> 期望: follower 移除此 KOL")

    await asyncio.sleep(2)

    # ========== 场景4: kol:update 已有 KOL (应该更新) ==========
    print("\n========== 场景4: kol:update 已有 KOL ==========")
    if existing_kols:
        existing = existing_kols[0]
        update_msg = {
            "type": "kol:update",
            "id": existing["id"],
            "platform": existing["platform"],
            "kol_address": existing.get("kol_address"),
            "api_key": existing.get("api_key"),
            "api_secret": existing.get("api_secret"),
            "is_active": not existing["is_active"],  # 翻转状态
            "is_testnet": existing.get("is_testnet", False),
        }
        print(f"发送 kol:update 已有 KOL: id={existing['id']}, is_active={update_msg['is_active']}")
        await redis.publish("kol:update", json.dumps(update_msg))
        print("  -> 期望: follower 更新此 KOL")

    print("\n========== 测试完成! ==========")


if __name__ == "__main__":
    asyncio.run(main())
