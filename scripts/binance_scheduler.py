#!/usr/bin/env python
"""
币安 KOL 数据爬取定时任务 - APScheduler 独立守护进程

运行方式：
    python scripts/binance_scheduler.py

后台运行：
    nohup python scripts/binance_scheduler.py > /tmp/binance_scheduler.log 2>&1 &

停止：
    pkill -f binance_scheduler.py

功能：
    - 每天凌晨 2:00 自动执行爬虫
    - 失败最多重试 10 次（间隔 5 分钟）
    - 全部失败记录日志（可扩展告警）
"""

import asyncio
import json
import logging
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List

import httpx
import psycopg2

# 清除 SOCKS 代理，避免 httpx 需要额外依赖
# 保留 HTTP/HTTPS 代理设置（如果有的话）
for key in ["all_proxy", "ALL_PROXY"]:
    if os.environ.get(key, "").startswith("socks"):
        del os.environ[key]

# 禁用 httpx 的 HTTP 请求日志
httpx_logger = logging.getLogger("httpx")
httpx_logger.setLevel(logging.WARNING)

# 使用 app 的配置
sys.path.insert(0, str(Path(__file__).parent.parent))
from urllib.parse import quote_plus

from app.core.config import settings

DATABASE_URL = (
    f"postgresql://{settings.POSTGRES_USER}:{quote_plus(settings.POSTGRES_PASSWORD)}"
    f"@{settings.POSTGRES_HOST}:{settings.POSTGRES_PORT}/{settings.POSTGRES_DB}"
)

# ========== 配置 ==========
# 生产配置
MAX_RETRIES = 10  # 最大重试次数
RETRY_INTERVAL = 300  # 重试间隔（秒）
SCHEDULE_HOUR = 2  # 每天执行时间（小时）
SCHEDULE_MINUTE = 0  # 每天执行时间（分钟）

# 测试配置（已注释）
# MAX_RETRIES = 3           # 最大重试次数
# RETRY_INTERVAL = 30       # 重试间隔（秒）
# SCHEDULE_MINUTE = "*/5" # 每5分钟执行


# ========== 日志配置 ==========
def setup_logger(name="binance_scheduler"):
    """配置日志"""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[logging.StreamHandler()],
    )
    return logging.getLogger(name)


# ========== 爬虫任务 ==========
async def run_scraper(logger):
    """
    执行爬虫主逻辑
    返回: True=成功, False=失败
    """

    @dataclass
    class PortfolioData:
        portfolio_id: str = ""
        detail: Dict = field(default_factory=dict)
        roi_charts: Dict = field(default_factory=dict)
        pnl_charts: Dict = field(default_factory=dict)
        coin_performance: Dict = field(default_factory=dict)
        performance_7D: Dict = field(default_factory=dict)
        performance_30D: Dict = field(default_factory=dict)
        performance_90D: Dict = field(default_factory=dict)
        performance_180D: Dict = field(default_factory=dict)
        position_history: List = field(default_factory=list)
        order_history: List = field(default_factory=list)
        transfer_history: List = field(default_factory=list)
        copy_traders: List = field(default_factory=list)

    class BinanceScraper:
        def __init__(self):
            self.base_url = "https://www.binance.com/bapi/futures/v1"
            self.time_ranges = ["7D", "30D", "90D", "180D"]
            self.headers = {
                "accept": "application/json",
                "accept-language": "zh-CN",
                "clienttype": "web",
                "user-agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
            }

        async def _request(self, client, url, method="GET", payload=None, max_retries=3):
            """发送请求，带重试机制"""
            for attempt in range(1, max_retries + 1):
                try:
                    logger.debug(f"请求: {method} {url} [尝试 {attempt}/{max_retries}]")
                    if method == "GET":
                        r = await client.get(url, headers=self.headers, timeout=30)
                    else:
                        r = await client.post(url, headers=self.headers, json=payload, timeout=30)
                    r.raise_for_status()
                    logger.debug(f"响应状态: {r.status_code}")
                    return r.json()
                except httpx.ConnectError as e:
                    logger.warning(f"连接错误: {url} [尝试 {attempt}/{max_retries}]")
                    if attempt == max_retries:
                        logger.error(f"  最终失败: {type(e).__name__}")
                        return None
                except Exception as e:
                    logger.warning(f"请求失败: {url} [尝试 {attempt}/{max_retries}]")
                    if attempt == max_retries:
                        logger.error(f"  最终失败: {type(e).__name__}")
                        return None
                # 重试前等待
                if attempt < max_retries:
                    await asyncio.sleep(1)
            return None

        async def fetch_list_by_type(self, pages: List[int], time_range: str, data_type: str) -> Dict[str, Dict]:
            """
            按类型和周期获取列表数据
            返回: {portfolio_id: {roi: x, pnl: x, mdd: x, copierPnl: x}}
            """
            result_data = {}
            async with httpx.AsyncClient(trust_env=True) as client:
                for page in pages:
                    url = f"{self.base_url}/friendly/future/copy-trade/home-page/query-list"
                    payload = {
                        "pageNumber": page,
                        "pageSize": 18,
                        "timeRange": time_range,
                        "dataType": data_type,
                        "favoriteOnly": False,
                        "hideFull": False,
                        "nickname": "",
                        "order": "DESC",
                        "userAsset": 0,
                        "portfolioType": "ALL",
                        "useAiRecommended": True,
                    }
                    result = await self._request(client, url, "POST", payload)
                    if result and "data" in result:
                        data_obj = result["data"]
                        if isinstance(data_obj, dict) and "list" in data_obj:
                            for t in data_obj["list"]:
                                pid = str(t.get("leadPortfolioId") or t.get("portfolioId"))
                                if pid:
                                    if pid not in result_data:
                                        result_data[pid] = {}
                                    # 根据类型保存对应字段
                                    if data_type == "ROI":
                                        result_data[pid]["roi"] = float(t.get("roi", 0) or 0)
                                    elif data_type == "PNL":
                                        result_data[pid]["pnl"] = float(t.get("pnl", 0) or 0)
                                    elif data_type == "MDD":
                                        result_data[pid]["mdd"] = float(t.get("mdd", 0) or 0)
                                    elif data_type == "COPIER_PNL":
                                        result_data[pid]["copierPnl"] = float(t.get("copierPnl", 0) or 0)
                                    elif data_type == "WIN_RATE":
                                        result_data[pid]["winRate"] = float(t.get("winRate", 0) or 0)
                                    # 始终保存通用字段
                                    result_data[pid]["nickname"] = t.get("nickname")
                                    result_data[pid]["avatarUrl"] = t.get("avatarUrl")
                                    result_data[pid]["currentCopyCount"] = t.get("currentCopyCount")
                                    result_data[pid]["maxCopyCount"] = t.get("maxCopyCount")
                                    result_data[pid]["aum"] = float(t.get("aum", 0) or 0)
                                    result_data[pid]["apiKeyTag"] = t.get("apiKeyTag")
                                    result_data[pid]["badgeName"] = t.get("badgeName")
                                    result_data[pid]["badgeCopierCount"] = t.get("badgeCopierCount")
                                    result_data[pid]["portfolioType"] = t.get("portfolioType")
                                    result_data[pid]["chartItems"] = t.get("chartItems")
            return result_data

        async def fetch_all_types(self, pages: List[int]) -> Dict[str, Dict]:
            """
            获取所有类型和周期的数据
            返回: {portfolio_id: {roi_data: {}, pnl_data: {}, ...}}
            """
            periods = ["30D"]  # 列表接口只需要 30D 周期
            data_types = ["ROI", "PNL", "MDD", "COPIER_PNL", "WIN_RATE"]

            # 收集所有数据
            all_data = {}  # {portfolio_id: {roi_data: {}, pnl_data: {}, mdd_data: {}, copier_pnl_data: {}, win_rate_data: {}}}

            # 先用 ROI 获取唯一 KOL ID 列表（只用一种类型获取，减少重复）
            logger.info(f"获取 {periods[0]} {data_types[0]} (用于获取KOL列表)...")
            type_data = await self.fetch_list_by_type(pages, periods[0], "ROI")

            # 收集所有 KOL ID（从第一种类型获取就够了）
            period_key_0 = periods[0].lower().replace("d", "d")  # e.g., "7d"
            for pid, values in type_data.items():
                if pid not in all_data:
                    all_data[pid] = {
                        "roi_data": {},
                        "pnl_data": {},
                        "mdd_data": {},
                        "copier_pnl_data": {},
                        "win_rate_data": {},
                        "nickname": values.get("nickname"),
                        "avatarUrl": values.get("avatarUrl"),
                        "currentCopyCount": values.get("currentCopyCount"),
                        "maxCopyCount": values.get("maxCopyCount"),
                        "aum": values.get("aum"),
                        "apiKeyTag": values.get("apiKeyTag"),
                        "badgeName": values.get("badgeName"),
                        "badgeCopierCount": values.get("badgeCopierCount"),
                        "portfolioType": values.get("portfolioType"),
                        "chartItems": values.get("chartItems"),
                    }
                    # 保存 ROI 数据（使用实际的 period key）
                    all_data[pid]["roi_data"][period_key_0] = values.get("roi")

            logger.info(f"获取到 {len(all_data)} 个唯一交易员")

            # 然后获取其他类型的数据（包含 ROI）
            for time_range in periods:
                period_key = time_range.lower().replace("d", "d")
                for data_type in data_types:  # 获取所有类型
                    # 跳过已处理的第一个类型（已经在前面获取过了）
                    if time_range == periods[0] and data_type == data_types[0]:
                        continue

                    logger.info(f"获取 {time_range} {data_type}...")
                    type_data = await self.fetch_list_by_type(pages, time_range, data_type)

                    for pid, values in type_data.items():
                        if pid not in all_data:
                            continue  # 忽略不在列表中的

                        if data_type == "ROI":
                            all_data[pid]["roi_data"][period_key] = values.get("roi")
                        elif data_type == "PNL":
                            all_data[pid]["pnl_data"][period_key] = values.get("pnl")
                        elif data_type == "MDD":
                            all_data[pid]["mdd_data"][period_key] = values.get("mdd")
                        elif data_type == "COPIER_PNL":
                            all_data[pid]["copier_pnl_data"][period_key] = values.get("copierPnl")
                        elif data_type == "WIN_RATE":
                            all_data[pid]["win_rate_data"][period_key] = values.get("winRate")

            return all_data

        async def fetch_details(self, portfolio_id: str) -> PortfolioData:
            data = PortfolioData(portfolio_id=portfolio_id)
            async with httpx.AsyncClient(trust_env=True) as client:
                # 详情
                url = f"{self.base_url}/friendly/future/copy-trade/lead-portfolio/detail?portfolioId={portfolio_id}"
                data.detail = await self._request(client, url, "GET")  # type: ignore

                # 曲线数据
                for tr in self.time_ranges:
                    url = f"{self.base_url}/public/future/copy-trade/lead-portfolio/chart-data?dataType=ROI&portfolioId={portfolio_id}&timeRange={tr}"
                    data.roi_charts[tr] = await self._request(client, url, "GET")
                    url = f"{self.base_url}/public/future/copy-trade/lead-portfolio/chart-data?dataType=PNL&portfolioId={portfolio_id}&timeRange={tr}"
                    data.pnl_charts[tr] = await self._request(client, url, "GET")
                    url = f"{self.base_url}/public/future/copy-trade/lead-portfolio/performance/coin?portfolioId={portfolio_id}&timeRange={tr}"
                    data.coin_performance[tr] = await self._request(client, url, "GET")

                # 表现数据
                for tr in self.time_ranges:
                    url = f"{self.base_url}/public/future/copy-trade/lead-portfolio/performance?portfolioId={portfolio_id}&timeRange={tr}"
                    perf = await self._request(client, url, "GET")
                    if tr == "7D":
                        data.performance_7D = perf  # type: ignore
                    elif tr == "30D":
                        data.performance_30D = perf  # type: ignore
                    elif tr == "90D":
                        data.performance_90D = perf  # type: ignore
                    elif tr == "180D":
                        data.performance_180D = perf  # type: ignore

                # 历史数据
                for name, endpoint, payload in [
                    (
                        "position",
                        "/friendly/future/copy-trade/lead-portfolio/position-history",
                        {"pageNumber": 1, "pageSize": 200, "portfolioId": portfolio_id, "sort": "OPENING"},
                    ),
                    (
                        "order",
                        "/friendly/future/copy-trade/lead-portfolio/order-history",
                        {
                            "portfolioId": portfolio_id,
                            "startTime": int(datetime.now().timestamp() * 1000) - 30 * 24 * 60 * 60 * 1000,
                            "endTime": int(datetime.now().timestamp() * 1000),
                            "pageSize": 100,
                        },
                    ),
                    (
                        "transfer",
                        "/friendly/future/copy-trade/lead-portfolio/transfer-history",
                        {"pageNumber": 1, "pageSize": 50, "portfolioId": portfolio_id},
                    ),
                    (
                        "copier",
                        "/friendly/future/copy-trade/lead-portfolio/copy-traders",
                        {"pageNumber": 1, "pageSize": 100, "portfolioId": portfolio_id},
                    ),
                ]:
                    url = self.base_url + endpoint
                    result = await self._request(client, url, "POST", payload)
                    # 容错处理：接口可能返回 404 或其他错误
                    if result and isinstance(result, dict) and "data" in result:
                        setattr(data, f"{name}_history", result["data"].get("list", []))
                    else:
                        # 接口失败时设为空列表
                        setattr(data, f"{name}_history", [])
                        if name == "copier":
                            logger.info(f"copy_traders 接口失败: {result}")
            return data

    # 数据保存
    def simplify(data):
        if isinstance(data, dict):
            if "code" in data and "message" in data:
                data = data.get("data", data)
            if "list" in data:
                return data.get("list", [])
            if "data" in data:
                d = data.get("data")
                if isinstance(d, dict) and "list" in d:
                    return d.get("list", [])
                return d
        return data

    def simplify_all(charts):
        return {k: simplify(v) for k, v in charts.items() if simplify(v)}

    # 执行爬虫
    logger.info("开始执行爬虫...")

    conn = psycopg2.connect(DATABASE_URL)
    scraper = BinanceScraper()

    # 1. 获取所有类型和周期的数据
    logger.info("开始获取所有类型数据...")
    all_traders = await scraper.fetch_all_types([1, 2, 3, 4, 5])  # 测试用1页
    if not all_traders:
        logger.warning("未获取到交易员数据")
        return False

    logger.info(f"获取到 {len(all_traders)} 个交易员")

    # 2. 删除旧数据（不在新列表中的数据）
    cursor = conn.cursor()
    new_ids = list(all_traders.keys())
    if new_ids:
        # 删除所有旧数据，重新爬取
        cursor.execute("DELETE FROM binance_portfolio_data")
        deleted = cursor.rowcount
        conn.commit()
        logger.info(f"已删除 {deleted} 条旧数据")

    # 3. 保存基础信息
    cursor = conn.cursor()
    for pid, data in all_traders.items():
        cursor.execute("SELECT id FROM binance_portfolio_data WHERE portfolio_id = %s", (pid,))
        if cursor.fetchone():
            cursor.execute(
                """
                UPDATE binance_portfolio_data SET
                    nickname=%s, avatar_url=%s, aum=%s,
                    followers=%s, max_copy=%s, api_key_tag=%s, badge_name=%s,
                    badge_copier_count=%s, portfolio_type=%s, chart_items=%s,
                    roi_data=%s, pnl_data=%s, mdd_data=%s, copier_pnl_data=%s,
                    win_rate_data=%s, last_scraped_at=NOW()
                WHERE portfolio_id=%s
            """,
                (
                    data.get("nickname"),
                    data.get("avatarUrl"),
                    data.get("aum"),
                    data.get("currentCopyCount"),
                    data.get("maxCopyCount"),
                    data.get("apiKeyTag"),
                    data.get("badgeName"),
                    data.get("badgeCopierCount"),
                    data.get("portfolioType"),
                    json.dumps(data.get("chartItems")),
                    json.dumps(data.get("roi_data")),
                    json.dumps(data.get("pnl_data")),
                    json.dumps(data.get("mdd_data")),
                    json.dumps(data.get("copier_pnl_data")),
                    json.dumps(data.get("win_rate_data")),
                    pid,
                ),
            )
        else:
            cursor.execute(
                """
                INSERT INTO binance_portfolio_data (
                    portfolio_id, nickname, avatar_url, aum,
                    followers, max_copy, api_key_tag, badge_name,
                    badge_copier_count, portfolio_type, chart_items,
                    roi_data, pnl_data, mdd_data, copier_pnl_data,
                    win_rate_data, last_scraped_at, is_active
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), TRUE)
            """,
                (
                    pid,
                    data.get("nickname"),
                    data.get("avatarUrl"),
                    data.get("aum"),
                    data.get("currentCopyCount"),
                    data.get("maxCopyCount"),
                    data.get("apiKeyTag"),
                    data.get("badgeName"),
                    data.get("badgeCopierCount"),
                    data.get("portfolioType"),
                    json.dumps(data.get("chartItems")),
                    json.dumps(data.get("roi_data")),
                    json.dumps(data.get("pnl_data")),
                    json.dumps(data.get("mdd_data")),
                    json.dumps(data.get("copier_pnl_data")),
                    json.dumps(data.get("win_rate_data")),
                ),
            )

    conn.commit()
    logger.info(f"基础信息保存完成，共 {len(all_traders)} 条")

    # 3. 获取详情并保存额外字段
    logger.info("开始获取详情页数据...")

    for i, pid in enumerate(list(all_traders.keys())):  # 处理所有交易员详情
        if (i + 1) % 50 == 0:
            logger.info(f"详情进度: {i + 1}/{len(all_traders)}")

        # 每个详情获取失败重试 3 次
        detail_data = None
        for attempt in range(1, 4):
            try:
                detail_data = await scraper.fetch_details(pid)
                if detail_data and detail_data.detail and "data" in detail_data.detail:
                    break  # 成功获取，跳出重试
                if attempt < 3:
                    logger.warning(f"[{pid}] 详情数据为空，尝试 {attempt}/3...")
                    await asyncio.sleep(1)
            except Exception as e:
                if attempt < 3:
                    logger.warning(f"[{pid}] 详情获取失败: {e}，尝试 {attempt}/3...")
                    await asyncio.sleep(1)
                else:
                    logger.error(f"[{pid}] 详情获取最终失败: {e}")

        if not detail_data or not detail_data.detail or "data" not in detail_data.detail:
            logger.warning(f"[{pid}] 详情获取失败，已跳过")
            continue

        try:
            detail = detail_data.detail

            if not detail or "data" not in detail:
                continue

            data = detail.get("data", {})

            # 提取额外字段
            total_copy_count = data.get("totalCopyCount")
            start_time = data.get("startTime")
            sharp_ratio = data.get("sharpRatio")
            margin_balance = data.get("marginBalance")
            profit_sharing_rate = data.get("profitSharingRate")
            rebate_fee = data.get("rebateFee")
            favorite_count = data.get("favoriteCount")
            close_lead_count = data.get("closeLeadCount")
            intro = data.get("description")  # 简介字段
            min_follow_amount = data.get("fixedAmountMinCopyUsd")  # 最小跟单金额

            # 解析开始时间
            start_time_dt = None
            if start_time:
                try:
                    start_time_dt = datetime.fromtimestamp(start_time / 1000)
                except:
                    pass

            # 提取图表数据 - 需要简化嵌套结构 {"7D": {"code": "000000", "data": [...]}} -> {"7D": [...]}
            roi_charts = simplify_all(detail_data.roi_charts) if detail_data.roi_charts else {}
            pnl_charts = simplify_all(detail_data.pnl_charts) if detail_data.pnl_charts else {}
            coin_performance = simplify_all(detail_data.coin_performance) if detail_data.coin_performance else {}

            # 从 roi_charts 中获取 30D 数据覆盖 chart_items
            chart_items = pnl_charts.get("30D")  # API 返回的是 PNL 曲线

            # 构建 performance 数据 - 需要简化嵌套结构
            time_ranges = ["7D", "30D", "90D", "180D"]
            performance = {}
            # 从 performance 接口提取 roi/pnl/mdd/copierPnl/winRate 数据
            roi_data_from_perf = {}
            pnl_data_from_perf = {}
            mdd_data_from_perf = {}
            copier_pnl_data_from_perf = {}
            win_rate_data_from_perf = {}

            for tr in time_ranges:
                perf_data = None
                if tr == "7D":
                    perf_data = detail_data.performance_7D
                elif tr == "30D":
                    perf_data = detail_data.performance_30D
                elif tr == "90D":
                    perf_data = detail_data.performance_90D
                elif tr == "180D":
                    perf_data = detail_data.performance_180D
                # 简化嵌套结构 {"code": "000000", "data": {...}} -> {...}
                if perf_data and isinstance(perf_data, dict):
                    perf = perf_data.get("data", perf_data)
                    performance[tr] = perf
                    # 提取各字段保存到对应周期
                    period_key = tr.lower()  # "7d", "30d", "90d", "180d"
                    roi_data_from_perf[period_key] = perf.get("roi")
                    pnl_data_from_perf[period_key] = perf.get("pnl")
                    mdd_data_from_perf[period_key] = perf.get("mdd")
                    copier_pnl_data_from_perf[period_key] = perf.get("copierPnl")
                    win_rate_data_from_perf[period_key] = perf.get("winRate")
                else:
                    performance[tr] = perf_data

            # 提取历史数据
            position_history = detail_data.position_history
            order_history = detail_data.order_history
            transfer_history = detail_data.transfer_history
            copy_traders = detail_data.copier_history  # 修复: copier_history 不是 copy_traders

            logger.info(
                f"[{pid}] 准备保存数据: position={len(position_history) if position_history else 0}, order={len(order_history) if order_history else 0}, copy={len(copy_traders) if copy_traders else 0}"
            )

            # 保存到数据库
            cursor.execute(
                """
                UPDATE binance_portfolio_data SET
                    total_copy_count=%s, start_time=%s, sharp_ratio=%s,
                    margin_balance=%s, profit_sharing_rate=%s, rebate_fee=%s,
                    favorite_count=%s, close_lead_count=%s, intro=%s,
                    min_follow_amount=%s, detail_raw=%s, last_scraped_at=NOW(),
                    roi_data=%s, pnl_data=%s, mdd_data=%s, copier_pnl_data=%s, win_rate_data=%s,
                    chart_items=%s, roi_charts=%s, pnl_charts=%s, coin_performance=%s,
                    performance=%s, position_history=%s, order_history=%s,
                    transfer_history=%s, copy_traders=%s
                WHERE portfolio_id=%s
            """,
                (
                    total_copy_count,
                    start_time_dt,
                    sharp_ratio,
                    margin_balance,
                    profit_sharing_rate,
                    rebate_fee,
                    favorite_count,
                    close_lead_count,
                    intro,
                    min_follow_amount,
                    json.dumps(data),
                    json.dumps(roi_data_from_perf) if roi_data_from_perf else None,
                    json.dumps(pnl_data_from_perf) if pnl_data_from_perf else None,
                    json.dumps(mdd_data_from_perf) if mdd_data_from_perf else None,
                    json.dumps(copier_pnl_data_from_perf) if copier_pnl_data_from_perf else None,
                    json.dumps(win_rate_data_from_perf) if win_rate_data_from_perf else None,
                    json.dumps(chart_items) if chart_items is not None else None,
                    json.dumps(roi_charts) if roi_charts is not None else None,
                    json.dumps(pnl_charts) if pnl_charts is not None else None,
                    json.dumps(coin_performance) if coin_performance is not None else None,
                    json.dumps(performance) if performance is not None else None,
                    json.dumps(position_history) if position_history is not None else None,
                    json.dumps(order_history) if order_history is not None else None,
                    json.dumps(transfer_history) if transfer_history is not None else None,
                    json.dumps(copy_traders) if copy_traders is not None else None,
                    pid,
                ),
            )
            conn.commit()

        except Exception as e:
            import traceback

            logger.warning(f"获取详情失败 {pid}: {e}")
            logger.warning(f"详细堆栈: {traceback.format_exc()}")
            logger.warning(f"copy_traders 值: {copy_traders}")
            logger.warning(f"position_history 值: {position_history}")
            continue

    # 删除无效数据：roi_charts 的 30D 数据为空（说明详情获取失败）
    logger.info("开始清理无效数据...")
    cursor.execute("""
        DELETE FROM binance_portfolio_data
        WHERE is_active = TRUE
        AND (
            roi_charts IS NULL
            OR roi_charts = '{}'::jsonb
            OR roi_charts->'30D' IS NULL
            OR roi_charts->'30D' = '[]'::jsonb
            OR roi_charts->'30D' = '{}'::jsonb
        )
    """)
    deleted_count = cursor.rowcount
    conn.commit()
    logger.info(f"已删除无效数据: {deleted_count} 条")

    logger.info("完成!")

    conn.close()
    return True


# ========== 主程序 ==========
async def main():
    logger = setup_logger()

    logger.info("=" * 60)
    logger.info(f"[{datetime.now()}] 币安 KOL 爬虫守护进程启动")
    logger.info(f"定时: 每天 {SCHEDULE_HOUR:02d}:{SCHEDULE_MINUTE:02d}")
    logger.info(f"重试: 最多 {MAX_RETRIES} 次，间隔 {RETRY_INTERVAL}s")
    logger.info("=" * 60)

    # 立即执行（带重试）
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            logger.info(f"[尝试 {attempt}/{MAX_RETRIES}] 开始执行...")
            if await run_scraper(logger):
                logger.info("[成功]")
                break
            logger.warning("[未完成] 准备重试...")
            if attempt < MAX_RETRIES:
                await asyncio.sleep(RETRY_INTERVAL)
        except Exception as e:
            logger.error(f"[错误] {e}")
            if attempt < MAX_RETRIES:
                await asyncio.sleep(RETRY_INTERVAL)

    logger.info("[完成]")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n已停止")
