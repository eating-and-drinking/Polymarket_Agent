#!/usr/bin/env python3
"""
钱包同步脚本 - 直接 API 访问版本

不再依赖 FlareSolverr 或浏览器，直接调用钱包榜单接口，
并将解析后的数据写入 hl_wallets 表。

使用方式：
python sync_wallets_api.py
"""

import gc
import json
import logging
import os
import random
import time
from datetime import datetime
from typing import Any
from urllib.parse import quote_plus

import psycopg2
import requests

# 直接从环境变量构建 DATABASE_URL，避免依赖 pydantic_settings
_pg_user = os.environ.get("POSTGRES_USER", "postgres")
_pg_pass = os.environ.get("POSTGRES_PASSWORD", "postgres")
_pg_host = os.environ.get("POSTGRES_HOST", "postgres")
_pg_port = os.environ.get("POSTGRES_PORT", "5432")
_pg_db = os.environ.get("POSTGRES_DB", "binance_trading")
DATABASE_URL = f"postgresql://{_pg_user}:{quote_plus(_pg_pass)}@{_pg_host}:{_pg_port}/{_pg_db}"

API_URL = "https://data-api.hyperx.trade/wallet_metrics_query"
SPECIAL_WALLET_BATCH_SIZE = 20
LEADERBOARD_PAGE_SIZE = 20
LEADERBOARD_MAX_PAGES = 17
REQUEST_RETRY_TIMES = 3
SYNC_PERIODS = ["1d", "7d", "30d", "all"]
LEADERBOARD_SORT_CONFIGS = [
    {"sort_by": "total_realized_pnl", "sort_desc": True, "name": "总已实现收益"},
    {"sort_by": "win_rate", "sort_desc": True, "name": "胜率"},
    {"sort_by": "total_long_realized_pnl", "sort_desc": True, "name": "多单已实现收益"},
    {"sort_by": "total_short_realized_pnl", "sort_desc": True, "name": "空单已实现收益"},
    {"sort_by": "total_complete_trade_count", "sort_desc": True, "name": "完整交易次数"},
    {"sort_by": "cross_margin_summary_account_value", "sort_desc": True, "name": "账户资产"},
    {"sort_by": "roi", "sort_desc": True, "name": "收益率"},
    {"sort_by": "radar_score_total", "sort_desc": True, "name": "评分"},
]

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
logger = logging.getLogger("wallet_sync")


def _load_api_tokens() -> list[str]:
    """从环境变量读取 Faster100x API token 列表。"""
    raw_tokens = os.environ.get("FASTER100X_API_TOKENS", "").strip()
    if raw_tokens:
        tokens = [token.strip() for token in raw_tokens.split(",") if token.strip()]
        if tokens:
            return tokens
    raise RuntimeError("缺少环境变量 FASTER100X_API_TOKENS，请使用逗号分隔配置多个 token")


_API_TOKENS = _load_api_tokens()
_token_index = 0


def get_api_headers() -> dict[str, str]:
    """获取 API 请求头，并轮换 token。"""
    global _token_index
    token = _API_TOKENS[_token_index % len(_API_TOKENS)]
    _token_index += 1
    return {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/145.0.0.0 Safari/537.36"
        ),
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
        "x-faster100x-api-token": token,
    }


def init_sync_stats() -> dict[str, Any]:
    """初始化同步统计数据。"""
    return {
        "request_count": 0,
        "request_success": 0,
        "retry_count": 0,
        "rate_limit_count": 0,
        "ssl_error_count": 0,
        "request_error_count": 0,
        "skipped_page_count": 0,
        "skipped_pages": [],
    }


def build_sort_label(sort_config: dict[str, Any]) -> str:
    """构建排序显示名称。"""
    return f'{sort_config["name"]}({sort_config["sort_by"]})'


class RateLimitExceededError(RuntimeError):
    def __init__(self, retry_after: int):
        super().__init__(f"429 rate limited, retry_after={retry_after}")
        self.retry_after = retry_after


def parse_retry_after(value: str | None, default: int = 120) -> int:
    if not value:
        return default
    try:
        retry_after = int(float(value))
        return retry_after if retry_after > 0 else default
    except (TypeError, ValueError):
        return default


def get_rate_limit_wait_seconds(response: requests.Response, default: int = 120) -> int:
    """优先读取 Retry-After，其次回退到限流重置时间。"""
    retry_after = response.headers.get("Retry-After")
    if retry_after:
        return parse_retry_after(retry_after, default=default)
    return parse_retry_after(response.headers.get("x-ratelimit-reset"), default=default)


def maybe_wait_for_rate_limit_reset(response: requests.Response) -> None:
    """根据剩余额度和请求权重预判是否需要主动等待。"""
    remaining_raw = response.headers.get("x-ratelimit-remaining")
    weight_raw = response.headers.get("x-ratelimit-weight")
    if not remaining_raw or not weight_raw:
        return

    try:
        remaining = int(float(remaining_raw))
        weight = int(float(weight_raw))
    except (TypeError, ValueError):
        return

    if remaining >= max(weight, 1):
        return

    wait_seconds = get_rate_limit_wait_seconds(response, default=120)
    logger.warning(
        "检测到当前 token 剩余额度不足（remaining=%s, weight=%s），主动等待 %s 秒后继续后续请求",
        remaining,
        weight,
        wait_seconds,
    )
    time.sleep(wait_seconds)


def request_api(
    api_url: str,
    headers: dict[str, str],
    request_body: dict[str, Any],
    stats: dict[str, Any] | None = None,
    timeout: int = 30,
) -> requests.Response:
    """统一处理 API 请求、429 限流和临时网络异常重试。"""
    last_error: Exception | None = None

    for attempt in range(1, REQUEST_RETRY_TIMES + 1):
        if stats is not None:
            stats["request_count"] += 1

        try:
            response = requests.post(api_url, json=request_body, headers=headers, timeout=timeout)
            if response.status_code == 429:
                if stats is not None:
                    stats["retry_count"] += 1
                    stats["rate_limit_count"] += 1
                retry_after = get_rate_limit_wait_seconds(response, default=120)
                logger.warning("触发 429 限流，等待 %s 秒后重试（第 %s/%s 次）", retry_after, attempt, REQUEST_RETRY_TIMES)
                time.sleep(retry_after)
                last_error = RateLimitExceededError(retry_after)
                continue

            if stats is not None:
                stats["request_success"] += 1
            maybe_wait_for_rate_limit_reset(response)
            return response
        except requests.exceptions.SSLError as e:
            last_error = e
            if stats is not None:
                stats["ssl_error_count"] += 1
                stats["retry_count"] += 1
            if attempt < REQUEST_RETRY_TIMES:
                sleep_seconds = 2 * attempt + random.uniform(0.5, 1.5)
                logger.warning("请求发生 SSL 异常，%.1f 秒后重试（第 %s/%s 次）: %s", sleep_seconds, attempt, REQUEST_RETRY_TIMES, e)
                time.sleep(sleep_seconds)
                continue
            raise
        except requests.exceptions.RequestException as e:
            last_error = e
            if stats is not None:
                stats["request_error_count"] += 1
                stats["retry_count"] += 1
            if attempt < REQUEST_RETRY_TIMES:
                sleep_seconds = 2 * attempt + random.uniform(0.5, 1.5)
                logger.warning("请求发生网络异常，%.1f 秒后重试（第 %s/%s 次）: %s", sleep_seconds, attempt, REQUEST_RETRY_TIMES, e)
                time.sleep(sleep_seconds)
                continue
            raise

    if last_error is not None:
        raise last_error
    raise RuntimeError("请求失败，未获取到有效响应")


def extract_wallet_list(response_data: Any) -> list[dict[str, Any]] | None:
    """从接口响应中提取钱包列表。"""
    if isinstance(response_data, dict) and "results" in response_data:
        results = response_data["results"]
        return results if isinstance(results, list) else None

    if isinstance(response_data, list):
        return response_data

    if isinstance(response_data, dict) and "data" in response_data:
        inner_data = response_data["data"]
        if isinstance(inner_data, list):
            return inner_data
        if isinstance(inner_data, dict) and "results" in inner_data:
            results = inner_data["results"]
            return results if isinstance(results, list) else None

    return None


def get_special_wallet_addresses() -> list[str]:
    """从数据库读取 RECOMMENDED 和 KOL_VC 分类的钱包地址。"""
    try:
        conn = psycopg2.connect(DATABASE_URL)
        cursor = conn.cursor()
        cursor.execute("SELECT address FROM hl_wallets WHERE category IN ('RECOMMENDED', 'KOL_VC')")
        result = cursor.fetchall()
        cursor.close()
        conn.close()

        addresses = [row[0].strip() for row in result if row[0] and row[0].strip()]
        logger.info("从数据库读取到 %s 个特殊钱包地址", len(addresses))
        return addresses
    except Exception as e:
        logger.error("读取特殊钱包地址失败: %s", e)
        return []


def fetch_special_wallets_data(api_url: str, headers: dict[str, str], address_batch: list[str], period: str) -> dict[str, Any] | None:
    """按地址批量获取特殊钱包数据。"""
    try:
        request_body = {
            "page_size": LEADERBOARD_PAGE_SIZE,
            "user_address_list": address_batch,
            "page": 1,
            "period": period,
            "sort_by": "win_rate",
            "sort_desc": True,
        }

        response = request_api(api_url, headers, request_body)
        if response.status_code not in [200, 201]:
            logger.error("获取特殊钱包 %s 数据失败，状态码: %s", period, response.status_code)
            return None

        data = response.json()
        wallet_list = extract_wallet_list(data)
        if wallet_list is None:
            logger.warning("特殊钱包 %s 数据格式异常", period)
            return None

        logger.info("获取特殊钱包 %s 数据成功: %s 个钱包", period, len(wallet_list))
        return {"data": {"results": wallet_list}}
    except json.JSONDecodeError as e:
        logger.error("特殊钱包 %s JSON 解析失败: %s", period, e)
        return None
    except Exception as e:
        logger.error("获取特殊钱包 %s 数据异常: %s", period, e)
        return None


def batch_save_wallets(wallets_data: list[tuple[dict[str, Any], dict[str, Any], dict[str, Any]]], period: str = "all", batch_size: int = 5) -> int:
    """分批 UPSERT 钱包数据到 hl_wallets。"""
    if not wallets_data:
        return 0

    period_to_field = {"1d": "stats_24h", "7d": "stats_7d", "30d": "stats_30d", "all": "stats_all"}
    stats_field = period_to_field.get(period, "stats_all")
    total_saved = 0

    for batch_start in range(0, len(wallets_data), batch_size):
        batch = wallets_data[batch_start : batch_start + batch_size]
        sql_parts: list[str] = []

        for wallet_data, stats, portfolio_data in batch:
            address = wallet_data.get("user_address", "")
            if not address:
                continue

            display_address = f"{address[:6]}...{address[-4:]}"
            stats_json = json.dumps(stats, ensure_ascii=False).replace("'", "''")

            chart_fields_update: list[str] = []
            chart_fields_insert: list[str] = []
            chart_values_insert: list[str] = []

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

            for field_name, field_data in chart_data_mapping.items():
                json_str = json.dumps(field_data, ensure_ascii=False).replace("'", "''")
                json_value = f"'{json_str}'"
                chart_fields_insert.append(field_name)
                chart_values_insert.append(f"{json_value}::jsonb")
                if field_data and len(field_data) > 0:
                    chart_fields_update.append(f"{field_name} = EXCLUDED.{field_name}")

            update_clauses = [
                "display_address = EXCLUDED.display_address",
                f"{stats_field} = EXCLUDED.{stats_field}",
                "vlm_all = EXCLUDED.vlm_all",
                "perp_vlm_all = EXCLUDED.perp_vlm_all",
                "last_sync_at = NOW()",
                "data_source = 'faster100x'",
            ]
            update_clauses.extend(chart_fields_update)

            sql = f"""INSERT INTO hl_wallets (
                address, display_address, category, {stats_field},
                vlm_all, perp_vlm_all,
                {", ".join(chart_fields_insert)},
                is_active, weight, created_at, data_source, last_sync_at
            ) VALUES (
                '{address}', '{display_address}', 'ALL', '{stats_json}'::jsonb,
                {portfolio_data["vlm_all"]}, {portfolio_data["perp_vlm_all"]},
                {", ".join(chart_values_insert)},
                true, 0, NOW(), 'faster100x', NOW()
            )
            ON CONFLICT (address) DO UPDATE SET
                {", ".join(update_clauses)};"""
            sql_parts.append(sql)

        if sql_parts:
            full_sql = "BEGIN;\n" + "\n".join(sql_parts) + "\nCOMMIT;"
            try:
                conn = psycopg2.connect(DATABASE_URL)
                cursor = conn.cursor()
                cursor.execute(full_sql)
                conn.commit()
                cursor.close()
                conn.close()
                total_saved += len(batch)
            except Exception as e:
                logger.error("批量写入失败: %s", e)

    return total_saved


def parse_portfolio_data(portfolio: list[Any], wallet_data: dict[str, Any] | None = None) -> dict[str, Any]:
    """解析 hyper_portfolio 数据并提取账户曲线。"""
    _ = wallet_data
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

        account_history = period_data.get("accountValueHistory") or []
        account_points = []
        for point in account_history:
            if isinstance(point, list) and len(point) >= 2:
                try:
                    account_points.append([int(point[0]), float(point[1])])
                except Exception:
                    continue
        result[f"{prefix}account_value_history_{suffix}"] = account_points

        pnl_history = period_data.get("pnlHistory") or []
        pnl_points = []
        for point in pnl_history:
            if isinstance(point, list) and len(point) >= 2:
                try:
                    pnl_points.append([int(point[0]), float(point[1])])
                except Exception:
                    continue
        result[f"{prefix}pnl_history_{suffix}"] = pnl_points

        if period_name == "allTime":
            try:
                result["vlm_all"] = float(period_data.get("vlm", "0") or 0)
            except Exception:
                pass
        elif period_name == "perpAllTime":
            try:
                result["perp_vlm_all"] = float(period_data.get("vlm", "0") or 0)
            except Exception:
                pass

    return result


def process_api_response_data(api_data: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any], dict[str, Any]]]:
    """将 API 响应转换成 batch_save_wallets 所需格式。"""
    if not isinstance(api_data, dict) or "data" not in api_data:
        return []

    data_obj = api_data.get("data", {})
    if not isinstance(data_obj, dict) or "results" not in data_obj:
        return []

    processed_data = []
    wallets = data_obj.get("results", [])

    for wallet in wallets:
        try:
            if not isinstance(wallet, dict):
                logger.warning("钱包数据不是字典格式: %s", type(wallet))
                continue

            wallet_data = {"user_address": wallet.get("user_address", "")}
            portfolio_raw = wallet.pop("hyper_portfolio", [])
            portfolio_data = parse_portfolio_data(portfolio_raw, wallet_data)
            stats = wallet
            processed_data.append((wallet_data, stats, portfolio_data))
        except Exception as e:
            logger.error("处理单个钱包数据失败: 地址=%s, 错误=%s", wallet.get("user_address", "Unknown"), e)
            continue

    wallets.clear()
    return processed_data


def extract_wallet_data(target_url: str, periods: list[str] | None = None) -> dict[str, Any]:
    """同步特殊钱包和排行榜钱包数据。"""
    _ = target_url
    periods = periods or SYNC_PERIODS
    logger.info("🚀 开始通过 API 同步钱包数据")

    stats = init_sync_stats()
    headers = get_api_headers()
    total_saved = 0

    logger.info("🌟 === 开始同步特殊钱包数据 ===")
    special_addresses = get_special_wallet_addresses()

    if special_addresses:
        batches = [
            special_addresses[i : i + SPECIAL_WALLET_BATCH_SIZE]
            for i in range(0, len(special_addresses), SPECIAL_WALLET_BATCH_SIZE)
        ]
        logger.info("📦 共 %s 个特殊钱包，拆分为 %s 批处理", len(special_addresses), len(batches))

        special_saved = 0
        for period in periods:
            logger.info("🗂️ === 开始处理特殊钱包 %s 周期数据 ===", period)
            for batch_idx, address_batch in enumerate(batches, 1):
                try:
                    logger.info(
                        "🔄 处理特殊钱包 %s 周期第 %s/%s 批（%s 个地址）",
                        period,
                        batch_idx,
                        len(batches),
                        len(address_batch),
                    )
                    data = fetch_special_wallets_data(API_URL, headers, address_batch, period)
                    if data:
                        processed_data = process_api_response_data(data)
                        if processed_data:
                            saved = batch_save_wallets(processed_data, period)
                            special_saved += saved
                            logger.info("✅ 特殊钱包 %s 第 %s 批保存完成: %s 个钱包", period, batch_idx, saved)
                        else:
                            logger.warning("特殊钱包 %s 第 %s 批处理后数据为空", period, batch_idx)
                    else:
                        logger.warning("特殊钱包 %s 第 %s 批获取失败", period, batch_idx)

                    time.sleep(random.uniform(2, 3))
                except Exception as e:
                    logger.error("特殊钱包 %s 第 %s 批处理异常: %s", period, batch_idx, e)

            logger.info("🎯 特殊钱包 %s 周期处理完成", period)
            time.sleep(random.uniform(3, 5))
            gc.collect()

        logger.info("🎉 特殊钱包同步完成，共保存 %s 个钱包", special_saved)
        total_saved += special_saved
    else:
        logger.warning("未找到特殊钱包地址，跳过特殊钱包同步")

    logger.info("📊 === 开始同步普通钱包排行榜数据 ===")
    for period in periods:
        logger.info("🗂️ === 开始同步 %s 周期排行榜数据 ===", period)
        period_saved = 0

        for sort_idx, sort_config in enumerate(LEADERBOARD_SORT_CONFIGS, 1):
            sort_label = build_sort_label(sort_config)
            sort_headers = get_api_headers()
            logger.info("🔍 处理 %s 周期 - %s（%s/%s）", period, sort_label, sort_idx, len(LEADERBOARD_SORT_CONFIGS))

            for page in range(1, LEADERBOARD_MAX_PAGES + 1):
                try:
                    logger.info("📄 获取 %s %s 第 %s 页", period, sort_label, page)
                    request_body = {
                        "page": page,
                        "page_size": LEADERBOARD_PAGE_SIZE,
                        "period": period,
                        "sort_by": sort_config["sort_by"],
                        "sort_desc": sort_config["sort_desc"],
                    }

                    response = request_api(API_URL, sort_headers, request_body, stats=stats)
                    if response.status_code not in [200, 201]:
                        logger.error("获取 %s %s 第 %s 页失败，状态码: %s", period, sort_label, page, response.status_code)
                        if response.status_code == 404:
                            logger.info("%s %s 已无更多数据", period, sort_label)
                        break

                    data = response.json()
                    wallet_list = extract_wallet_list(data)
                    if wallet_list is None:
                        logger.warning("%s %s 第 %s 页数据格式异常", period, sort_label, page)
                        break

                    wallet_count = len(wallet_list)
                    logger.info("获取 %s %s 第 %s 页成功: %s 个钱包", period, sort_label, page, wallet_count)

                    standard_data = {"data": {"results": wallet_list}}
                    processed_data = process_api_response_data(standard_data)
                    if processed_data:
                        saved = batch_save_wallets(processed_data, period)
                        period_saved += saved
                        logger.info("✅ %s %s 第 %s 页保存完成: %s 个钱包", period, sort_label, page, saved)

                    if wallet_count == 0:
                        logger.info("%s %s 第 %s 页为空，停止该排序后续分页", period, sort_label, page)
                        break

                    time.sleep(random.uniform(1, 2))
                except json.JSONDecodeError as e:
                    logger.warning("%s %s 第 %s 页 JSON 解析失败: %s", period, sort_label, page, e)
                    break
                except requests.exceptions.SSLError as e:
                    stats["skipped_page_count"] += 1
                    stats["skipped_pages"].append(
                        {"period": period, "sort_by": sort_config["sort_by"], "page": page, "error_type": "ssl", "error": str(e)}
                    )
                    logger.error("获取 %s %s 第 %s 页发生 SSL 异常，跳过当前页继续后续分页: %s", period, sort_label, page, e)
                    continue
                except requests.exceptions.RequestException as e:
                    stats["skipped_page_count"] += 1
                    stats["skipped_pages"].append(
                        {"period": period, "sort_by": sort_config["sort_by"], "page": page, "error_type": "request", "error": str(e)}
                    )
                    logger.error("获取 %s %s 第 %s 页发生网络异常，跳过当前页继续后续分页: %s", period, sort_label, page, e)
                    continue
                except RateLimitExceededError as e:
                    stats["skipped_page_count"] += 1
                    stats["skipped_pages"].append(
                        {
                            "period": period,
                            "sort_by": sort_config["sort_by"],
                            "page": page,
                            "error_type": "rate_limit",
                            "retry_after": e.retry_after,
                            "error": str(e),
                        }
                    )
                    logger.error(
                        "获取 %s %s 第 %s 页多次触发 429 限流，已等待 %s 秒仍失败，跳过当前页继续后续分页",
                        period,
                        sort_label,
                        page,
                        e.retry_after,
                    )
                    continue
                except Exception as e:
                    logger.error("获取 %s %s 第 %s 页异常: %s", period, sort_label, page, e)
                    break

            logger.info("🎯 %s %s 排序处理完成", period, sort_label)
            time.sleep(random.uniform(2, 3))

        logger.info("🎉 %s 周期排行榜同步完成，共保存 %s 个钱包", period, period_saved)
        total_saved += period_saved
        time.sleep(random.uniform(3, 5))
        gc.collect()

    logger.info("🏁 全部钱包同步完成，共保存 %s 个钱包", total_saved)
    logger.info(
        "📈 请求统计: 总请求=%s, 成功请求=%s, 重试次数=%s, 限流次数=%s, SSL异常=%s, 网络异常=%s, 跳过页数=%s",
        stats["request_count"],
        stats["request_success"],
        stats["retry_count"],
        stats["rate_limit_count"],
        stats["ssl_error_count"],
        stats["request_error_count"],
        stats["skipped_page_count"],
    )
    if stats["skipped_pages"]:
        preview_items = stats["skipped_pages"][:10]
        preview_text = "；".join(
            f'{item["period"]}/{item["sort_by"]}/page={item["page"]}/{item["error_type"]}'
            for item in preview_items
        )
        logger.warning("⚠️ 本次跳过页明细（最多展示10条）: %s", preview_text)
    gc.collect()
    return {"total_saved_wallets": total_saved, "timestamp": datetime.now().isoformat(), "stats": stats}


def main() -> int:
    """脚本主入口。"""
    logger.info("🚀 === 开始同步钱包数据 ===")
    target_url = "https://hyper.faster100x.com/wallet-discover"

    try:
        data = extract_wallet_data(target_url, SYNC_PERIODS)
        logger.info("本次共保存 %s 个钱包到数据库", data["total_saved_wallets"])
        stats = data.get("stats", {})
        if stats:
            logger.info(
                "本次请求统计: 总请求=%s, 成功请求=%s, 重试次数=%s, 限流次数=%s, 跳过页数=%s",
                stats.get("request_count", 0),
                stats.get("request_success", 0),
                stats.get("retry_count", 0),
                stats.get("rate_limit_count", 0),
                stats.get("skipped_page_count", 0),
            )
        logger.info("🏁 === 同步执行完成 ===")
        gc.collect()
        return 0
    except Exception as e:
        logger.error("❌ 钱包同步失败: %s", e)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
