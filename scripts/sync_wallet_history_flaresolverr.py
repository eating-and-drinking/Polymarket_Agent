#!/usr/bin/env python3
"""
钱包历史战绩同步脚本 - 直接API访问版本
不再需要 FlareSolverr 或浏览器，直接调用 API
专门用于获取钱包的历史交易记录并保存到 history_performance 字段

使用方法：
python sync_wallet_history_flaresolverr.py
"""

import json
import logging
import random
import time
from typing import Any, Dict, List

import requests
import psycopg2
import os
import sys

# 直接从环境变量构建 DATABASE_URL，避免依赖 pydantic_settings
from urllib.parse import quote_plus

_pg_user = os.environ.get("POSTGRES_USER", "postgres")
_pg_pass = os.environ.get("POSTGRES_PASSWORD", "postgres")
_pg_host = os.environ.get("POSTGRES_HOST", "postgres")
_pg_port = os.environ.get("POSTGRES_PORT", "5432")
_pg_db = os.environ.get("POSTGRES_DB", "binance_trading")
DATABASE_URL = f"postgresql://{_pg_user}:{quote_plus(_pg_pass)}@{_pg_host}:{_pg_port}/{_pg_db}"

# 设置日志
logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
logger = logging.getLogger("history_sync")


def get_api_headers() -> dict:
    """获取API请求头（与浏览器保持一致）"""
    return {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Cache-Control": "no-cache",
        "Content-Type": "application/json",
        "Origin": "https://hyperx.trade",
        "Pragma": "no-cache",
        "Priority": "u=1, i",
        "Referer": "https://hyperx.trade/",
        "sec-ch-ua": '"Not:A-Brand";v="99", "Google Chrome";v="145", "Chromium";v="145"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "same-site",
        "x-faster100x-api-token": "d6d0fe383c5f9f69618f0c44",
    }


def save_wallet_batch_immediately(wallet_batch: List[Dict[str, Any]]) -> bool:
    """立即保存钱包批次到数据库"""
    try:
        case_statements = []
        addresses = []

        for wallet in wallet_batch:
            address = wallet["address"]
            history_data = wallet.get("history_performance", [])

            if history_data:
                json_data = json.dumps(history_data, ensure_ascii=False).replace("'", "''")
                case_statements.append(f"WHEN '{address}' THEN '{json_data}'::jsonb")
                addresses.append(f"'{address}'")

        if not case_statements:
            logger.info("批次无有效数据需要保存")
            return True

        sql = f"""
        BEGIN;
        UPDATE hl_wallets
        SET history_performance = CASE address
            {" ".join(case_statements)}
            ELSE history_performance
        END,
        last_sync_at = NOW()
        WHERE address IN ({", ".join(addresses)});
        COMMIT;
        """

        conn = psycopg2.connect(DATABASE_URL)
        cursor = conn.cursor()
        cursor.execute(sql)
        conn.commit()
        cursor.close()
        conn.close()

        update_count = len([w for w in wallet_batch if w.get("history_performance")])
        logger.info(f"💾 批次保存成功: {update_count} 个钱包有数据")
        return True

    except Exception as e:
        logger.error(f"❌ 批次保存异常: {e}")
        return False


def get_database_wallets() -> List[Dict[str, Any]]:
    """从数据库获取钱包列表，优先返回history_performance为空的钱包，然后按优先级排序"""
    try:
        sql = """
        SELECT address, category,
               COALESCE(CAST(stats_all->>'total_realized_pnl' AS DOUBLE PRECISION),
                       CAST(stats_all->>'pnl' AS DOUBLE PRECISION), 0) as total_pnl,
               CASE
                   WHEN history_performance IS NULL OR history_performance::text = '[]' THEN 1
                   ELSE 2
               END as has_history_data
        FROM hl_wallets
        WHERE is_active = true
        ORDER BY
            has_history_data ASC,
            CASE
                WHEN category = 'RECOMMENDED' THEN 1
                WHEN category = 'KOL_VC' THEN 2
                ELSE 3
            END,
            COALESCE(CAST(stats_all->>'total_realized_pnl' AS DOUBLE PRECISION),
                    CAST(stats_all->>'pnl' AS DOUBLE PRECISION), 0) DESC;
        """

        conn = psycopg2.connect(DATABASE_URL)
        cursor = conn.cursor()
        cursor.execute(sql)
        result = cursor.fetchall()
        cursor.close()
        conn.close()

        wallets = []
        for row in result:
            wallets.append({
                "address": row[0],
                "category": row[1],
                "total_pnl": row[2]
            })
        logger.info(f"📋 从数据库读取到 {len(wallets)} 个钱包")
        return wallets
    except Exception as e:
        logger.error(f"❌ 读取钱包列表失败: {e}")
        return []


def batch_save_wallet_history(wallet_batches: List[List[Dict[str, Any]]]) -> Dict[str, int]:
    """批量保存钱包历史战绩到数据库"""
    stats = {"success": 0, "failed": 0, "total": 0}

    for batch_idx, batch in enumerate(wallet_batches, 1):
        if not batch:
            continue

        logger.info(f"💾 保存第 {batch_idx}/{len(wallet_batches)} 批 ({len(batch)} 个钱包)")

        case_statements = []
        addresses = []

        for wallet in batch:
            address = wallet["address"]
            history_data = wallet.get("history_performance", [])

            if history_data:
                json_data = json.dumps(history_data, ensure_ascii=False).replace("'", "''")
                case_statements.append(f"WHEN '{address}' THEN '{json_data}'::jsonb")
                addresses.append(f"'{address}'")
                stats["total"] += 1

        if not case_statements:
            logger.info(f"第 {batch_idx} 批无数据需要保存")
            continue

        sql = f"""
        BEGIN;
        UPDATE hl_wallets 
        SET history_performance = CASE address 
            {" ".join(case_statements)}
            ELSE history_performance 
        END,
        last_sync_at = NOW()
        WHERE address IN ({", ".join(addresses)});
        COMMIT;
        """

        try:
            conn = psycopg2.connect(DATABASE_URL)
            cursor = conn.cursor()
            cursor.execute(sql)
            conn.commit()
            cursor.close()
            conn.close()

            update_count = len([w for w in batch if w.get("history_performance")])
            stats["success"] += update_count
            logger.info(f"✅ 第 {batch_idx} 批保存成功: {update_count} 个钱包")
        except Exception as e:
            stats["failed"] += len(batch)
            logger.error(f"❌ 第 {batch_idx} 批保存异常: {e}")

        if batch_idx < len(wallet_batches):
            time.sleep(1)

    return stats


def get_wallet_data(addresses: List[str]) -> Dict[str, int]:
    """直接获取钱包数据（不再需要 FlareSolverr）"""
    logger.info("🚀 开始直接API访问模式")

    # 获取API请求头
    headers = get_api_headers()

    session = requests.Session()
    session.headers.update(headers)

    # 批量获取钱包数据（边获取边保存模式）
    logger.info(f"📡 开始获取 {len(addresses)} 个钱包的历史战绩")
    success_count = 0
    failed_count = 0
    batch_wallets = []  # 临时批次
    batch_size = 10  # 每10个钱包保存一次

    for i, address in enumerate(addresses, 1):
        logger.info(f"\n[{i}/{len(addresses)}] 获取钱包: {address}")

        try:
            url = f"https://data-api.hyperx.trade/wallet_analysis/{address}"
            payload = {}  # 空body即可

            response = session.post(url, json=payload, timeout=30)

            # 429 限速处理：读 Retry-After 等待后重试一次
            if response.status_code == 429:
                retry_after = int(response.headers.get("Retry-After", 120))
                logger.warning(f"⚠️  429 限速，等待 {retry_after}s 后重试...")
                time.sleep(retry_after)
                response = session.post(url, json=payload, timeout=30)

            # 准备钱包数据对象
            wallet_data = {"address": address, "history_performance": [], "success": False}

            if response.status_code == 200:
                data = response.json()

                # 新API结构: wallet_metrics.all.complete_trades
                if (
                    data.get("wallet_metrics")
                    and data["wallet_metrics"].get("all")
                    and "complete_trades" in data["wallet_metrics"]["all"]
                ):
                    complete_trades = data["wallet_metrics"]["all"]["complete_trades"]
                    wallet_data["history_performance"] = complete_trades
                    wallet_data["success"] = True
                    logger.info(f"✅ 获取到 {len(complete_trades)} 条历史记录")
                    success_count += 1
                else:
                    wallet_data["error"] = "数据格式错误或无历史战绩"
                    logger.warning("⚠️  数据格式异常或无历史战绩")
                    failed_count += 1
            else:
                wallet_data["error"] = f"HTTP {response.status_code}"
                logger.warning(f"⚠️  HTTP错误: {response.status_code}")
                failed_count += 1

            # 添加到批次
            batch_wallets.append(wallet_data)

            # 每10个钱包保存一次
            if len(batch_wallets) >= batch_size:
                logger.info(f"💾 保存批次数据: {len(batch_wallets)} 个钱包")
                save_result = save_wallet_batch_immediately(batch_wallets)
                if save_result:
                    logger.info("✅ 批次保存成功")
                else:
                    logger.error("❌ 批次保存失败")
                batch_wallets = []  # 清空批次

            # 延迟避免频繁请求
            if i % 10 == 0:
                logger.info(f"📊 进度: {success_count}成功 {failed_count}失败")
                time.sleep(random.uniform(4, 6))  # 每10个钱包后更长延迟
            else:
                time.sleep(random.uniform(2, 3))  # 正常请求间隔2-3秒，避免429

        except Exception as e:
            logger.error(f"❌ 钱包 {address} 异常: {e}")
            failed_count += 1

    if batch_wallets:
        logger.info(f"💾 保存最后批次数据: {len(batch_wallets)} 个钱包")
        save_result = save_wallet_batch_immediately(batch_wallets)
        if save_result:
            logger.info("✅ 最后批次保存成功")
        else:
            logger.error("❌ 最后批次保存失败")
        batch_wallets = []

    logger.info(f"\n📊 获取完成: {success_count}成功 {failed_count}失败")
    return {"success": success_count, "failed": failed_count, "total": len(addresses)}


def main():
    """主函数 - 直接API访问获取钱包历史战绩"""
    import argparse

    parser = argparse.ArgumentParser(description="同步钱包历史战绩")
    parser.add_argument("--batch", type=int, default=None, help="当前批次索引 (0-based)")
    parser.add_argument("--total-batches", type=int, default=1, help="总批次数")
    args = parser.parse_args()

    logger.info("🚀 === 直接API访问模式同步钱包历史战绩 ===")

    try:
        # 1. 获取数据库中的钱包列表
        wallets = get_database_wallets()
        if not wallets:
            logger.error("❌ 未找到需要同步的钱包")
            return 1

        # 2. 如果指定了批次参数，按地址hash取模筛选本批次的钱包
        if args.batch is not None and args.total_batches > 1:
            original_count = len(wallets)
            # 用地址hash取模，确保同一地址始终在同一批次
            wallets = [w for w in wallets if hash(w["address"]) % args.total_batches == args.batch]
            logger.info(f"📦 分批模式: 第 {args.batch + 1}/{args.total_batches} 批")
            logger.info(f"📋 本批处理: {len(wallets)}/{original_count} 个钱包 (约 {100 // args.total_batches}%)")

        # 提取钱包地址
        addresses = [w["address"] for w in wallets]
        logger.info(f"📋 将同步 {len(addresses)} 个钱包")

        # 3. 直接获取并分批保存所有钱包数据
        stats = get_wallet_data(addresses)

        # 4. 显示最终结果
        logger.info("\n" + "=" * 80)
        logger.info("🎉 === 同步完成 ===")
        logger.info("📊 处理统计:")
        logger.info(f"   - 总钱包数: {len(wallets)}")
        logger.info(f"   - 获取成功: {stats.get('success', 0)}")
        logger.info(f"   - 获取失败: {stats.get('failed', 0)}")
        logger.info("=" * 80)

    except KeyboardInterrupt:
        logger.info("\n⚠️  用户中断同步")
        return 1
    except Exception as e:
        logger.error(f"❌ 同步失败: {e}")
        return 1

    return 0


if __name__ == "__main__":
    exit(main())
