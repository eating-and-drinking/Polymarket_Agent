#!/usr/bin/env python3
"""
统一钱包同步脚本 - 支持多种同步模式和多周期
使用最新的30+字段格式
直接使用API调用，无需浏览器

使用方法：
1. 同步推荐+KOL钱包（全周期）：
   python backend/scripts/sync_wallets_unified.py --mode special

2. 同步全部钱包（全周期，前5000）：
   python backend/scripts/sync_wallets_unified.py --mode all --pages 50

3. 获取排行榜前100（全周期）：
   python backend/scripts/sync_wallets_unified.py --mode top --pages 1

4. 多排序同步（4周期 × 8排序 × 30页 × 20条）：
   python backend/scripts/sync_wallets_unified.py --mode multi_sort --periods 1d,7d,30d,all

5. 仅同步指定周期：
   python backend/scripts/sync_wallets_unified.py --mode all --periods 1d,7d

6. 同步钱包历史交易记录：
   python backend/scripts/sync_wallets_unified.py --mode history
   python backend/scripts/sync_wallets_unified.py --mode history --addresses 0x123...,0x456...

7. 仅测试API连接：
   python backend/scripts/sync_wallets_unified.py --test-api
"""

import argparse
import json
import logging
import os
import subprocess
import sys
import time
from typing import Dict, List, Optional

import requests
import psycopg2

# 添加 backend 路径并导入配置
backend_path = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, backend_path)
from app.core.config import settings, DATABASE_URL

# 使用 Session 并配置代理
session = requests.Session()
# 清除 SOCKS 代理，避免需要额外依赖
for key in ["all_proxy", "ALL_PROXY"]:
    if os.environ.get(key, "").startswith("socks"):
        del os.environ[key]
# 配置代理
http_proxy = os.environ.get("http_proxy") or os.environ.get("HTTP_PROXY")
https_proxy = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
if http_proxy or https_proxy:
    session.proxies = {
        "http": http_proxy,
        "https": https_proxy,
    }

# 配置日志
logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
logger = logging.getLogger(__name__)

# API配置
API_BASE_URL = "https://data-api.hyperx.trade"
API_TOKEN = "f6c946f8dc3a9d00e928f02f"  # 从curl命令中提取的token

# 请求头
HEADERS = {
    "accept": "application/json, text/plain, */*",
    "accept-language": "zh-CN,zh;q=0.9",
    "cache-control": "no-cache",
    "content-type": "application/json",
    "origin": "https://hyperx.trade",
    "pragma": "no-cache",
    "priority": "u=1, i",
    "referer": "https://hyperx.trade/",
    "sec-ch-ua": '"Not:A-Brand";v="99", "Google Chrome";v="145", "Chromium";v="145"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-site",
    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36",
    "x-faster100x-api-token": API_TOKEN,
}


def test_api_connection() -> bool:
    """测试API连接是否正常"""
    try:
        response = session.post(
            f"{API_BASE_URL}/wallet_metrics_query",
            headers=HEADERS,
            json={"page": 1, "page_size": 1, "period": "all", "sort_by": "total_realized_pnl", "sort_desc": True},
            timeout=10,
        )

        if response.status_code == 200:
            data = response.json()
            # 检查返回的数据结构
            if isinstance(data, dict) and "total" in data and "results" in data:
                logger.info(f"✅ API连接测试成功，返回 {data.get('total', 0)} 条数据")
                return True
            else:
                logger.error(f"API返回数据结构异常: {type(data)}")
                return False
        else:
            logger.error(f"API请求失败，状态码: {response.status_code}")
            return False
    except Exception as e:
        logger.error(f"API连接测试异常: {e}")
        return False


def fetch_page_direct(
    page_num: int,
    page_size: int,
    period: str,
    user_address_list: Optional[List[str]] = None,
    max_retries: int = 3,
    sort_by: str = "total_realized_pnl",
) -> Optional[List[Dict]]:
    """直接调用API获取钱包数据"""

    for attempt in range(max_retries):
        try:
            request_body = {
                "page": page_num,
                "page_size": page_size,
                "period": period,
                "sort_by": sort_by,
                "sort_desc": True,
            }

            # 如果指定了地址列表，则使用user_address_list参数
            if user_address_list:
                request_body["user_address_list"] = user_address_list

            logger.debug(f"请求参数: {request_body}")

            response = session.post(
                f"{API_BASE_URL}/wallet_metrics_query", headers=HEADERS, json=request_body, timeout=30
            )

            if response.status_code == 200:
                data = response.json()
                # 根据实际API响应结构提取数据
                if isinstance(data, dict) and "results" in data:
                    wallets = data.get("results", [])
                    logger.info(f"[{period}] 第{page_num}页获取成功，返回{len(wallets)}条数据")
                    return wallets
                else:
                    logger.error(f"[{period}] 第{page_num}页API返回数据结构异常: {type(data)}")
                    if attempt < max_retries - 1:
                        time.sleep(2)
                        continue
                    return None
            else:
                logger.error(f"[{period}] 第{page_num}页请求失败，状态码: {response.status_code}")
                if attempt < max_retries - 1:
                    time.sleep(2)
                    continue
                return None

        except requests.exceptions.Timeout:
            logger.error(f"[{period}] 第{page_num}页请求超时")
            if attempt < max_retries - 1:
                time.sleep(2)
                continue
            return None
        except requests.exceptions.ConnectionError:
            logger.error(f"[{period}] 第{page_num}页连接错误")
            if attempt < max_retries - 1:
                time.sleep(5)  # 连接错误等待更长时间
                continue
            return None
        except Exception as e:
            logger.error(f"[{period}] 第{page_num}页请求异常: {e}")
            if attempt < max_retries - 1:
                time.sleep(2)
                continue
            return None

    return None


def execute_sql(sql: str, fetch: bool = True) -> Optional[List]:
    """执行 SQL 查询或写入"""
    try:
        conn = psycopg2.connect(DATABASE_URL)
        cursor = conn.cursor()
        cursor.execute(sql)
        if fetch:
            result = cursor.fetchall()
            cursor.close()
            conn.close()
            return result
        else:
            conn.commit()
            cursor.close()
            conn.close()
            return None
    except Exception as e:
        logger.error(f"SQL执行失败: {e}")
        return None


def execute_sql_query(sql: str, fetch: bool = True) -> Optional[List]:
    """执行 SQL 查询"""
    try:
        conn = psycopg2.connect(DATABASE_URL)
        cursor = conn.cursor()
        cursor.execute(sql)
        if fetch:
            result = cursor.fetchall()
            cursor.close()
            conn.close()
            return result
        else:
            conn.commit()
            cursor.close()
            conn.close()
            return None
    except Exception as e:
        logger.error(f"SQL执行失败: {e}")
        return None


def get_special_wallet_addresses():
    """从数据库获取RECOMMENDED和KOL_VC钱包地址"""
    sql = "SELECT address FROM hl_wallets WHERE category IN ('RECOMMENDED', 'KOL_VC')"
    result = execute_sql_query(sql)

    if result:
        addresses = [row[0].strip() for row in result if row[0].strip()]
        logger.info(f"从数据库读取到 {len(addresses)} 个特殊钱包地址")
        return addresses
    else:
        logger.error(f"读取钱包地址失败: {result.stderr}")
        return []


def parse_portfolio_data(portfolio: list, wallet_data: dict = None) -> dict:
    """解析 hyper_portfolio 数据并提取账户状态"""
    result = {
        "account_value_history_24h": [],
        "pnl_history_24h": [],
        "account_value_history_7d": [],
        "pnl_history_7d": [],
        "account_value_history_30d": [],
        "pnl_history_30d": [],
        "account_value_history_all": [],
        "pnl_history_all": [],
        "perp_account_value_history_24h": [],
        "perp_pnl_history_24h": [],
        "perp_account_value_history_7d": [],
        "perp_pnl_history_7d": [],
        "perp_account_value_history_30d": [],
        "perp_pnl_history_30d": [],
        "perp_account_value_history_all": [],
        "perp_pnl_history_all": [],
        "vlm_all": 0.0,
        "perp_vlm_all": 0.0,
    }

    if not portfolio or not isinstance(portfolio, list):
        return result

    period_mapping = {
        "day": ("24h", False),
        "week": ("7d", False),
        "month": ("30d", False),
        "allTime": ("all", False),
        "perpDay": ("24h", True),
        "perpWeek": ("7d", True),
        "perpMonth": ("30d", True),
        "perpAllTime": ("all", True),
    }

    for item in portfolio:
        if not isinstance(item, list) or len(item) < 2:
            continue

        period_name = item[0]
        period_data = item[1] if isinstance(item[1], dict) else {}

        if period_name not in period_mapping:
            continue

        suffix, is_perp = period_mapping[period_name]
        prefix = "perp_" if is_perp else ""

        # accountValueHistory
        account_history = period_data.get("accountValueHistory") or []
        account_points = []
        for p in account_history:
            if isinstance(p, list) and len(p) >= 2:
                try:
                    account_points.append([int(p[0]), float(p[1])])
                except:
                    continue
        result[f"{prefix}account_value_history_{suffix}"] = account_points

        # pnlHistory
        pnl_history = period_data.get("pnlHistory") or []
        pnl_points = []
        for p in pnl_history:
            if isinstance(p, list) and len(p) >= 2:
                try:
                    pnl_points.append([int(p[0]), float(p[1])])
                except:
                    continue
        result[f"{prefix}pnl_history_{suffix}"] = pnl_points

        # vlm
        if period_name == "allTime":
            try:
                result["vlm_all"] = float(period_data.get("vlm", "0") or 0)
            except:
                pass
        elif period_name == "perpAllTime":
            try:
                result["perp_vlm_all"] = float(period_data.get("vlm", "0") or 0)
            except:
                pass

    return result


def batch_save_wallets(wallets_data: list, period: str = "all") -> int:
    """批量保存钱包到数据库（使用事务提升性能5-10倍）

    Args:
        wallets_data: [(wallet_data, stats, portfolio_data), ...]
        period: '1d' | '7d' | '30d' | 'all'

    Returns:
        成功保存的钱包数量
    """
    if not wallets_data:
        return 0

    period_to_field = {"1d": "stats_24h", "7d": "stats_7d", "30d": "stats_30d", "all": "stats_all"}
    stats_field = period_to_field.get(period, "stats_all")

    sql_parts = []

    for wallet_data, stats, portfolio_data in wallets_data:
        address = wallet_data.get("user_address", "")
        if not address:
            continue

        display_address = f"{address[:6]}...{address[-4:]}"
        stats_json = json.dumps(stats).replace("'", "''")

        # 检查图表数据是否为空，防止空数据覆盖现有数据
        chart_fields_update = []
        chart_fields_insert = []
        chart_values_insert = []

        chart_data_mapping = {
            "account_value_history_24h": portfolio_data["account_value_history_24h"],
            "pnl_history_24h": portfolio_data["pnl_history_24h"],
            "account_value_history_7d": portfolio_data["account_value_history_7d"],
            "pnl_history_7d": portfolio_data["pnl_history_7d"],
            "account_value_history_30d": portfolio_data["account_value_history_30d"],
            "pnl_history_30d": portfolio_data["pnl_history_30d"],
            "account_value_history_all": portfolio_data["account_value_history_all"],
            "pnl_history_all": portfolio_data["pnl_history_all"],
            "perp_account_value_history_24h": portfolio_data["perp_account_value_history_24h"],
            "perp_pnl_history_24h": portfolio_data["perp_pnl_history_24h"],
            "perp_account_value_history_7d": portfolio_data["perp_account_value_history_7d"],
            "perp_pnl_history_7d": portfolio_data["perp_pnl_history_7d"],
            "perp_account_value_history_30d": portfolio_data["perp_account_value_history_30d"],
            "perp_pnl_history_30d": portfolio_data["perp_pnl_history_30d"],
            "perp_account_value_history_all": portfolio_data["perp_account_value_history_all"],
            "perp_pnl_history_all": portfolio_data["perp_pnl_history_all"],
        }

        # 构建动态SQL - 只有非空数据才更新
        for field_name, field_data in chart_data_mapping.items():
            json_str = json.dumps(field_data).replace("'", "''")
            json_value = f"'{json_str}'"
            chart_fields_insert.append(field_name)
            chart_values_insert.append(f"{json_value}::jsonb")

            # 只有当数据非空时才更新该字段
            if field_data and len(field_data) > 0:
                chart_fields_update.append(f"{field_name} = EXCLUDED.{field_name}")

        # 使用INSERT ... ON CONFLICT实现UPSERT
        # 构建动态UPDATE子句
        update_clauses = [
            "display_address = EXCLUDED.display_address",
            f"{stats_field} = EXCLUDED.{stats_field}",
            "vlm_all = EXCLUDED.vlm_all",
            "perp_vlm_all = EXCLUDED.perp_vlm_all",
            "last_sync_at = NOW()",
            "data_source = 'faster100x'",
            "last_action_coin = EXCLUDED.last_action_coin",
        ]
        update_clauses.extend(chart_fields_update)

        sql = f"""INSERT INTO hl_wallets (
            address, display_address, category, {stats_field},
            vlm_all, perp_vlm_all,
            {", ".join(chart_fields_insert)},
            is_active, weight, created_at, data_source, last_sync_at, last_action_coin
        ) VALUES (
            '{address}', '{display_address}', 'ALL', '{stats_json}'::jsonb,
            {portfolio_data["vlm_all"]}, {portfolio_data["perp_vlm_all"]},
            {", ".join(chart_values_insert)},
            true, 0, NOW(), 'faster100x', NOW(), ''
        )
        ON CONFLICT (address) DO UPDATE SET
            {", ".join(update_clauses)};
        """
        sql_parts.append(sql)

    # 使用事务批量执行
    full_sql = "BEGIN;\n" + "\n".join(sql_parts) + "\nCOMMIT;"

    try:
        conn = psycopg2.connect(DATABASE_URL)
        cursor = conn.cursor()
        cursor.execute(full_sql)
        conn.commit()
        cursor.close()
        conn.close()
    except Exception as e:
        logger.error(f"批量写入失败: {e}")
        return 0

    return len(wallets_data)


def sync_mode_special(periods: list, delay: float):
    """同步模式：推荐+KOL钱包（全周期）"""

    addresses = get_special_wallet_addresses()

    if not addresses:
        logger.error("没有找到需要同步的特殊钱包")
        return

    logger.info("=" * 80)
    logger.info(f"模式：推荐+KOL钱包同步")
    logger.info(f"钱包数量: {len(addresses)}")
    logger.info(f"周期: {periods}")
    logger.info("=" * 80)

    for period in periods:
        logger.info(f"\n{'=' * 80}")
        logger.info(f"开始同步周期: {period}")
        logger.info(f"{'=' * 80}")

        saved_count = 0
        batch_size = 20

        for i in range(0, len(addresses), batch_size):
            batch_addresses = addresses[i : i + batch_size]
            batch_num = i // batch_size + 1
            logger.info(f"[{period}] 批次 {batch_num}: {len(batch_addresses)} 个钱包")

            wallets = fetch_page_direct(1, batch_size, period, batch_addresses)
            if wallets is None:
                logger.error(f"[{period}] API请求失败，special模式停止")
                return

            if not wallets:
                logger.warning(f"[{period}] 批次 {batch_num} 没有获取到数据")
                continue

            # 准备批量数据
            batch_data = []
            for wallet_data in wallets:
                try:
                    wallet_data_copy = wallet_data.copy()
                    wallet_data_copy.pop("hyper_portfolio", None)
                    stats = wallet_data_copy
                    portfolio_data = parse_portfolio_data(wallet_data.get("hyper_portfolio"), wallet_data)
                    batch_data.append((wallet_data, stats, portfolio_data))
                except Exception as e:
                    logger.error(f"[{period}] 数据处理异常: {e}")

            # 批量写入
            count = batch_save_wallets(batch_data, period)
            saved_count += count
            logger.info(f"[{period}] ✅ 批次{batch_num}保存 {count}/{len(wallets)}")

            if i + batch_size < len(addresses):
                time.sleep(delay)

        logger.info(f"[{period}] 完成，成功 {saved_count}/{len(addresses)}")


def sync_mode_all(periods: list, pages: int, delay: float):
    """同步模式：全部钱包（排行榜前N页）"""

    logger.info("=" * 80)
    logger.info(f"模式：全部钱包同步（排行榜）")
    logger.info(f"页数: {pages} 页/周期 (每页20条)")
    logger.info(f"周期: {periods}")
    logger.info("=" * 80)

    for period in periods:
        logger.info(f"\n{'=' * 80}")
        logger.info(f"开始同步周期: {period}")
        logger.info(f"{'=' * 80}")

        period_saved = 0

        for page_num in range(1, pages + 1):
            logger.info(f"[{period}] 获取第 {page_num}/{pages} 页...")

            wallets = fetch_page_direct(page_num, 20, period)
            if wallets is None:
                logger.error(f"[{period}] 第 {page_num} 页API请求失败")
                continue

            if not wallets:
                logger.warning(f"[{period}] 第 {page_num} 页没有数据")
                break

            # 准备批量数据
            batch_data = []
            for wallet_data in wallets:
                try:
                    wallet_data_copy = wallet_data.copy()
                    wallet_data_copy.pop("hyper_portfolio", None)
                    stats = wallet_data_copy
                    portfolio_data = parse_portfolio_data(wallet_data.get("hyper_portfolio"), wallet_data)
                    batch_data.append((wallet_data, stats, portfolio_data))
                except Exception as e:
                    logger.error(f"[{period}] 数据处理异常: {e}")

            # 批量写入
            count = batch_save_wallets(batch_data, period)
            period_saved += count
            logger.info(f"[{period}] ✅ 第{page_num}页保存 {count}/{len(wallets)}，累计 {period_saved}")

            if page_num < pages:
                time.sleep(delay)

        logger.info(f"[{period}] 完成，共 {period_saved} 个钱包")


def sync_mode_multi_sort(periods: list, delay: float):
    """同步模式：多排序字段（4周期 × 8排序 × 30页 × 20条）"""

    # 8个排序字段
    sort_fields = [
        "total_realized_pnl",
        "win_rate",
        "cross_margin_summary_account_value",
        "roi",
        "total_long_realized_pnl",
        "total_short_realized_pnl",
        "last_trade_time",
        "complete_trade_interval_seconds_medium",
    ]

    logger.info("=" * 80)
    logger.info(f"模式：多排序钱包同步")
    logger.info(f"排序字段: {len(sort_fields)}个")
    logger.info(f"每个周期每个排序: 前30页 × 20条/页 = 600个钱包")
    logger.info(f"总计: 约{len(periods) * len(sort_fields) * 600}个钱包")
    logger.info(f"周期: {periods}")
    logger.info("=" * 80)

    total_saved = 0

    for period in periods:
        logger.info(f"\n{'=' * 80}")
        logger.info(f"开始同步周期: {period}")
        logger.info(f"{'=' * 80}")

        for sort_idx, sort_by in enumerate(sort_fields, 1):
            logger.info(f"\n{'=' * 80}")
            logger.info(f"[{period}] [{sort_idx}/{len(sort_fields)}] 排序字段: {sort_by}")
            logger.info(f"{'=' * 80}")

            saved_count = 0

            for page_num in range(1, 31):
                logger.info(f"[{period}] [{sort_by}] 获取第 {page_num}/30 页...")

                wallets = fetch_page_direct(page_num, 20, period, None, 3, sort_by)
                if wallets is None:
                    logger.error(f"[{period}] [{sort_by}] 第{page_num}页API请求失败")
                    continue

                if not wallets:
                    logger.warning(f"[{period}] [{sort_by}] 第{page_num}页没有数据")
                    continue

                # 准备批量数据
                batch_data = []
                for wallet_data in wallets:
                    try:
                        wallet_data_copy = wallet_data.copy()
                        wallet_data_copy.pop("hyper_portfolio", None)
                        stats = wallet_data_copy
                        portfolio_data = parse_portfolio_data(wallet_data.get("hyper_portfolio"), wallet_data)
                        batch_data.append((wallet_data, stats, portfolio_data))
                    except Exception as e:
                        logger.error(f"数据处理异常: {e}")

                # 批量写入
                count = batch_save_wallets(batch_data, period)
                saved_count += count
                logger.info(f"[{period}] [{sort_by}] ✅ 第{page_num}页保存 {count}/{len(wallets)}")

                time.sleep(delay)

            logger.info(f"[{period}] [{sort_by}] 完成，保存 {saved_count} 个钱包")
            total_saved += saved_count

            # 排序字段间增加额外延迟，避免频率过快
            if sort_idx < len(sort_fields):
                logger.info(f"排序字段切换，等待 {delay * 2} 秒...")
                time.sleep(delay * 2)

    logger.info(f"\n{'=' * 80}")
    logger.info(f"✅ 多排序同步完成！总计保存 {total_saved} 个钱包")
    logger.info(f"{'=' * 80}")


# ==================== 历史交易记录同步功能 ====================


def get_all_wallet_addresses(mode: str = "all") -> list:
    """从数据库获取钱包地址列表"""
    if mode == "special":
        sql = "SELECT address FROM hl_wallets WHERE category IN ('RECOMMENDED', 'KOL_VC') AND is_active = true"
    else:
        sql = "SELECT address FROM hl_wallets WHERE is_active = true"

    result = execute_sql_query(sql)

    if result:
        addresses = [row[0].strip() for row in result if row[0].strip()]
        logger.info(f"从数据库读取到 {len(addresses)} 个钱包地址")
        return addresses
    else:
        logger.error(f"读取钱包地址失败")
        return []


def fetch_wallet_advanced_data_direct(wallet_address: str, max_retries: int = 3) -> Optional[Dict]:
    """直接调用API获取单个钱包的高级数据（包含历史交易记录）"""

    for attempt in range(max_retries):
        try:
            url = f"https://hyper-api-service.faster100x.com/api/hyperliquid/hyperx/wallet/advanced/{wallet_address}?use_cache=false&with_trade_details=false"

            # 使用相同的headers，但需要调整referer和origin
            headers = HEADERS.copy()
            headers["origin"] = "https://hyper.faster100x.com"
            headers["referer"] = "https://hyper.faster100x.com/"

            response = session.get(url, headers=headers, timeout=30)

            if response.status_code == 200:
                data = response.json()
                if data.get("success"):
                    return data.get("data")
                else:
                    logger.error(f"钱包 {wallet_address[:10]}... API错误: {data}")
                    if attempt < max_retries - 1:
                        time.sleep(2)
                        continue
                    return None
            else:
                logger.error(f"钱包 {wallet_address[:10]}... 请求失败，状态码: {response.status_code}")
                if attempt < max_retries - 1:
                    time.sleep(2)
                    continue
                return None

        except requests.exceptions.Timeout:
            logger.error(f"钱包 {wallet_address[:10]}... 请求超时")
            if attempt < max_retries - 1:
                time.sleep(2)
                continue
            return None
        except requests.exceptions.ConnectionError:
            logger.error(f"钱包 {wallet_address[:10]}... 连接错误")
            if attempt < max_retries - 1:
                time.sleep(5)
                continue
            return None
        except Exception as e:
            logger.error(f"钱包 {wallet_address[:10]}... 请求异常: {e}")
            if attempt < max_retries - 1:
                time.sleep(2)
                continue
            return None

    return None


def extract_complete_trades(wallet_data: dict) -> list:
    """从钱包数据中提取complete_trades"""
    try:
        wallet_metrics = wallet_data.get("wallet_metrics", {})
        all_metrics = wallet_metrics.get("all", {})
        complete_trades = all_metrics.get("complete_trades", [])
        return complete_trades
    except Exception as e:
        logger.error(f"提取complete_trades失败: {e}")
        return []


def save_wallet_complete_trades(wallet_address: str, complete_trades: list) -> bool:
    """保存钱包的历史交易记录到数据库"""
    if not complete_trades:
        return True

    trades_json = json.dumps(complete_trades).replace("'", "''")

    sql = f"""
    UPDATE hl_wallets 
    SET history_performance = '{trades_json}'::jsonb,
        last_sync_at = NOW()
    WHERE address = '{wallet_address}';
    """

    try:
        conn = psycopg2.connect(DATABASE_URL)
        cursor = conn.cursor()
        cursor.execute(sql)
        conn.commit()
        if cursor.rowcount > 0:
            cursor.close()
            conn.close()
            return True
        cursor.close()
        conn.close()
        return False
    except Exception as e:
        logger.error(f"钱包 {wallet_address[:10]}... 保存失败: {e}")
        return False


def sync_mode_history(addresses: list, delay: float = 2.0):
    """同步模式：钱包历史交易记录"""

    total_addresses = len(addresses)
    success_count = 0
    failed_count = 0

    logger.info("=" * 80)
    logger.info(f"模式：钱包历史交易记录同步")
    logger.info(f"总钱包数: {total_addresses}")
    logger.info(f"请求延迟: {delay} 秒")
    logger.info("=" * 80)

    for i, address in enumerate(addresses, 1):
        logger.info(f"[{i}/{total_addresses}] 处理钱包: {address[:10]}...")

        wallet_data = fetch_wallet_advanced_data_direct(address)

        if wallet_data is None:
            logger.warning(f"钱包 {address[:10]}... 数据获取失败")
            failed_count += 1
            continue

        complete_trades = extract_complete_trades(wallet_data)

        if save_wallet_complete_trades(address, complete_trades):
            success_count += 1
            logger.info(f"✅ 保存成功 ({len(complete_trades)} 条交易记录)")
        else:
            failed_count += 1

        if i < total_addresses:
            time.sleep(delay)

        if i % 50 == 0:
            logger.info(f"进度: {i}/{total_addresses}, 成功: {success_count}, 失败: {failed_count}")

    logger.info("\n" + "=" * 80)
    logger.info(f"✅ 历史交易记录同步完成！")
    logger.info(f"总处理: {total_addresses}, 成功: {success_count}, 失败: {failed_count}")
    logger.info("=" * 80)


def main():
    parser = argparse.ArgumentParser(description="统一钱包同步脚本")
    parser.add_argument(
        "--mode",
        type=str,
        default=None,
        choices=["special", "all", "top", "multi_sort", "history", "test"],
        help="同步模式：special(推荐+KOL), all(全部排行榜), top(前100), multi_sort(多排序), history(历史交易), test(测试API)",
    )
    parser.add_argument("--pages", type=int, default=250, help="页数（all/top模式使用，每页20条，250页=5000钱包）")
    parser.add_argument("--periods", type=str, default="1d,7d,30d,all", help="同步周期，逗号分隔（如：1d,7d,30d,all）")
    parser.add_argument("--delay", type=float, default=5.0, help="请求间隔(秒)")
    parser.add_argument("--test-api", action="store_true", help="仅测试API连接，不执行同步")
    parser.add_argument("--addresses", type=str, default="", help="指定钱包地址，逗号分隔（history模式可用）")
    parser.add_argument(
        "--history-mode",
        type=str,
        default="all",
        choices=["all", "special"],
        help="history模式的钱包范围：all(所有钱包), special(推荐+KOL)",
    )

    args = parser.parse_args()

    # test-api 模式
    if args.test_api or args.mode == "test":
        logger.info("=" * 80)
        logger.info("API连接测试模式")
        logger.info("=" * 80)

        if test_api_connection():
            logger.info("✅ API连接正常")
        else:
            logger.error("❌ API连接失败")
        return

    # 正常同步模式需要指定 --mode
    if not args.mode:
        parser.error("请指定 --mode 参数，或使用 --test-api 测试API连接")

    logger.info(f"原始参数 periods: {args.periods}")

    # 解析周期
    periods = [p.strip() for p in args.periods.split(",")]

    # 自动修正周期格式
    fixed_periods = []
    for p in periods:
        if p in ["1", "7", "30"]:
            p = f"{p}d"
        fixed_periods.append(p)
    periods = fixed_periods

    # top模式固定为1页
    if args.mode == "top":
        args.pages = 1

    # 测试API连接
    if not test_api_connection():
        logger.error("❌ API连接失败，无法继续同步")
        return

    # 根据模式执行同步
    if args.mode == "special":
        sync_mode_special(periods, args.delay)
    elif args.mode == "multi_sort":
        if not periods:
            periods = ["1d", "7d", "30d", "all"]
        sync_mode_multi_sort(periods, args.delay)
    elif args.mode == "history":
        # 历史交易记录同步模式
        if args.addresses:
            # 指定地址
            addresses = [addr.strip() for addr in args.addresses.split(",") if addr.strip()]
        else:
            # 从数据库获取
            addresses = get_all_wallet_addresses(args.history_mode)

        if addresses:
            sync_mode_history(addresses, args.delay)
        else:
            logger.error("没有找到需要同步的钱包地址")
    elif args.mode in ["all", "top"]:
        sync_mode_all(periods, args.pages, args.delay)

    logger.info("\n" + "=" * 80)
    logger.info("✅ 同步完成！")
    logger.info("=" * 80)


if __name__ == "__main__":
    main()
