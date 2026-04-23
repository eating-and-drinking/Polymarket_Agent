#!/usr/bin/env python
"""
Gate KOL 数据爬取定时任务 - APScheduler 独立守护进程

运行方式：
    python scripts/gate_scheduler.py

后台运行：
    nohup python scripts/gate_scheduler.py > /tmp/gate_scheduler.log 2>&1 &

停止：
    pkill -f gate_scheduler.py

功能：
    - 每天凌晨 3:00 自动执行爬虫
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

# 添加 backend 路径
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

from app.core.config import DATABASE_URL

# ========== 配置 ==========
# 生产配置
MAX_RETRIES = 10  # 最大重试次数
RETRY_INTERVAL = 300  # 重试间隔（秒）
SCHEDULE_HOUR = 3  # 每天执行时间（小时）
SCHEDULE_MINUTE = 0  # 每天执行时间（分钟）


# ========== 日志配置 ==========
def setup_logger(name="gate_scheduler"):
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
        chart_items: list = field(default_factory=list)
        coin_performance: List = field(default_factory=list)
        position_history: List = field(default_factory=list)
        order_history: List = field(default_factory=list)
        transfer_history: List = field(default_factory=list)
        copy_traders: List = field(default_factory=list)

    class GateScraper:
        def __init__(self):
            self.base_url = "https://www.gate.com"
            # 使用 APIW 版本的接口
            self.apiw_url = "https://www.gate.com/apiw/v2"
            self.headers = {
                "accept": "application/json, text/plain, */*",
                "accept-language": "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7",
                # "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                # "sec-ch-ua": '"Not_A Brand";v="8", "Chromium";v="131", "Google Chrome";v="131"',
                # "sec-ch-ua-mobile": "?0",
                # "sec-ch-ua-platform": '"Windows"',
                # "sec-fetch-dest": "empty",
                # "sec-fetch-mode": "cors",
                # "sec-fetch-site": "same-origin",
                # "origin": "https://www.gate.com",
                # "referer": "https://www.gate.com/copy-trading",
            }
        async def _request(self, client, url, method="GET", params=None, data=None):
            """发送请求"""
            try:
                logger.debug(f"请求: {method} {url}")
                if method == "GET":
                    r = await client.get(url, headers=self.headers, params=params, timeout=30)
                else:
                    r = await client.post(url, headers=self.headers, json=data, timeout=30)
                r.raise_for_status()
                logger.debug(f"响应状态: {r.status_code}")
                return r.json()
            except httpx.ConnectError as e:
                logger.error(f"连接错误: {url}")
                logger.error(f"  错误类型: {type(e).__name__}")
                logger.error(f"  错误详情: {e}")
                return None
            except Exception as e:
                logger.error(f"请求失败: {url}")
                logger.error(f"  错误类型: {type(e).__name__}")
                logger.error(f"  错误详情: {e}")
                return None

        async def fetch_list(self, page: int = 1, page_size: int = 20) -> List[Dict]:
            """
            获取推荐列表
            接口: https://www.gate.com/apiw/v2/copy/leader/recommend_list
            """
            url = f"{self.apiw_url}/copy/leader/recommend_list"
            params = {
                "page": page,
                "page_size": page_size,
            }

            async with httpx.AsyncClient(trust_env=True) as client:
                result = await self._request(client, url, "GET", params=params)
                if result and result.get("code") == 0:
                    return result.get("data", {}).get("list", [])
            return []

        async def fetch_all_list_data(self) -> Dict[str, Dict]:
            """
            获取所有类型和周期的列表数据
            返回: {leader_id: {roi_data: {}, pnl_data: {}, ...}}
            """
            result_data = {}

            # 定义所有周期和数据类型组合
            # 周期: 7, 30, 90 (天)
            # 类型: profit_return(收益率), profit(收益额), win_rate(胜率), max_drawdown(最大回撤), follow_user_profit(跟单用户收益)
            periods = [7, 30, 90]

            # Gate 的排序类型
            sort_types = [
                ("profit_return", "roi_data"),
                ("profit", "pnl_data"),
                ("win_rate", "win_rate_data"),
                ("max_drawdown", "mdd_data"),
                ("follow_user_profit", "copier_pnl_data"),
            ]

            async with httpx.AsyncClient(trust_env=True) as client:
                for period in periods:
                    for sort_type, _ in sort_types:
                        logger.info(f"获取 {period}天 {sort_type}...")

                        url = f"{self.apiw_url}/copy/leader/recommend_list"
                        params = {
                            "page": 1,
                            "page_size": 10,
                            "day": period,
                            "sort": sort_type,
                        }

                        result = await self._request(client, url, "GET", params=params)
                        if result and result.get("code") == 0:
                            data_list = result.get("data", {}).get("list", [])
                            for t in data_list:
                                leader_id = str(t.get("leader_id"))
                                if not leader_id:
                                    continue

                                if leader_id not in result_data:
                                    # 初始化数据结构
                                    user_info = t.get("user_info", {}) or {}
                                    label_info = t.get("label_info", {}) or {}

                                    # badge_name: 从 label_info.text 获取标签名称列表
                                    text_labels = label_info.get("text", []) or []
                                    badge_name = (
                                        "|".join([l.get("label_name", "") for l in text_labels])
                                        if text_labels
                                        else None
                                    )
                                    # 截断到50字符
                                    if badge_name and len(badge_name) > 50:
                                        badge_name = badge_name[:50]

                                    # portfolio_type: is_private_leader -> "PRIVATE" / "PUBLIC"
                                    is_private = t.get("is_private_leader", False)
                                    portfolio_type = "PRIVATE" if is_private else "PUBLIC"

                                    # badge_copier_count: 从 badge 获取跟单人数
                                    badge_list = label_info.get("badge", []) or []
                                    badge_copier_count = badge_list[0].get("copier_count") if badge_list else None

                                    result_data[leader_id] = {
                                        "leader_id": leader_id,
                                        "user_info": {
                                            "nick": user_info.get("nick"),
                                            "avatar": user_info.get("avatar"),
                                        },
                                        "aum": t.get("aum"),
                                        "curr_follow_num": t.get("curr_follow_num"),
                                        "max_follow_num": t.get("max_follow_num"),
                                        "style": t.get("style"),
                                        "chart_items": t.get("chart_items"),
                                        "badge_name": badge_name,
                                        "portfolio_type": portfolio_type,
                                        "badge_copier_count": badge_copier_count,
                                        "roi_data": {},
                                        "pnl_data": {},
                                        "mdd_data": {},
                                        "copier_pnl_data": {},
                                        "win_rate_data": {},
                                    }

                                # 根据周期和类型保存数据
                                period_key = f"{period}d"
                                if sort_type == "profit_return":
                                    # API returns profit_rate for ROI, convert to percentage (0.0028 -> 0.28)
                                    val = t.get("profit_rate")
                                    if val is not None:
                                        result_data[leader_id]["roi_data"][period_key] = round(float(val) * 100, 4)
                                    else:
                                        result_data[leader_id]["roi_data"][period_key] = None
                                elif sort_type == "profit":
                                    val = t.get("profit")
                                    result_data[leader_id]["pnl_data"][period_key] = (
                                        float(val) if val is not None else None
                                    )
                                elif sort_type == "max_drawdown":
                                    val = t.get("max_drawdown")
                                    result_data[leader_id]["mdd_data"][period_key] = (
                                        float(val) if val is not None else None
                                    )
                                elif sort_type == "follow_user_profit":
                                    # API returns follow_profit
                                    val = t.get("follow_profit")
                                    result_data[leader_id]["copier_pnl_data"][period_key] = (
                                        float(val) if val is not None else None
                                    )
                                elif sort_type == "win_rate":
                                    val = t.get("win_rate")
                                    # 转换为百分比格式 (0.8923 -> 89.23)
                                    if val is not None:
                                        result_data[leader_id]["win_rate_data"][period_key] = float(val) * 100
                                    else:
                                        result_data[leader_id]["win_rate_data"][period_key] = None

                            # 补充 roi 数据（转换为百分比）
                            if not result_data[leader_id]["roi_data"].get(period_key):
                                pr_val = t.get("profit_rate")
                                if pr_val is not None:
                                    result_data[leader_id]["roi_data"][period_key] = round(float(pr_val) * 100, 4)

                            # 补充 win_rate 数据（转换为百分比）
                            if not result_data[leader_id]["win_rate_data"].get(period_key):
                                wr_val = t.get("win_rate")
                                if wr_val is not None:
                                    result_data[leader_id]["win_rate_data"][period_key] = float(wr_val) * 100

            return result_data

        async def fetch_details(self, leader_id: str) -> PortfolioData:
            """
            获取交易员详情
            包括: 详情、盈利图表、持仓构成、跟单者、历史订单、划转记录
            """
            data = PortfolioData(portfolio_id=leader_id)

            async with httpx.AsyncClient(trust_env=True) as client:
                # 1. 详情接口
                # https://www.gate.com/api/copytrade/copy_trading/trader/detail/{leader_id}
                url = f"{self.base_url}/api/copytrade/copy_trading/trader/detail/{leader_id}"
                data.detail = await self._request(client, url, "GET") or {}

                # 2. 盈利图表
                # https://www.gate.com/apiw/v2/copy/leader/profit_chart?leader_id=xxx&data_type=seven/month/threemonth
                # 映射 Gate 的 data_type 到统一的 key
                data_type_map = {"seven": "7d", "month": "30d", "threemonth": "90d"}
                for gate_type in ["seven", "month", "threemonth"]:
                    url = f"{self.apiw_url}/copy/leader/profit_chart"
                    params = {"leader_id": leader_id, "data_type": gate_type}
                    result = await self._request(client, url, "GET", params=params)
                    if result and result.get("code") == 0:
                        chart_data = result.get("data", {})
                        # 使用统一的 key
                        key = data_type_map[gate_type]
                        # pnl_charts 保存盈亏数据 (profit)
                        data.pnl_charts[key] = chart_data
                        # roi_charts 保存收益率数据 (profit_rate)
                        data.roi_charts[key] = chart_data
                        # chart_items 转换为Binance格式
                        if chart_data.get("list"):
                            for item in chart_data["list"]:
                                # profit_rate 是收益率，profit 是盈亏
                                profit_rate = float(item.get("profit_rate", 0) or 0)
                                data.chart_items.append(
                                    {
                                        "value": profit_rate * 100,  # 转为百分比
                                        "dataType": "ROI",
                                        "dateTime": item.get("create_time", 0) * 1000,
                                    }
                                )

                # 3. 持仓构成
                # https://www.gate.com/api/copytrade/copy_trading/trader/position_composition?leader_id=xxx
                url = f"{self.base_url}/api/copytrade/copy_trading/trader/position_composition"
                params = {"leader_id": leader_id}
                result = await self._request(client, url, "GET", params=params)
                if result and result.get("code") == 0:
                    data.coin_performance = result.get("data", [])

                # 4. 跟单者列表
                # https://www.gate.com/api/copytrade/copy_trading/trader/follow_user?leader_id=xxx
                url = f"{self.base_url}/api/copytrade/copy_trading/trader/follow_user"
                params = {"leader_id": leader_id, "page": 1, "page_size": 100}
                result = await self._request(client, url, "GET", params=params)
                # Gate API 返回 code=200，data 是数组
                if result and result.get("code") == 200:
                    data_list = result.get("data", [])
                    data.copy_traders = data_list if isinstance(data_list, list) else []

                # 5. 历史订单
                # https://www.gate.com/apiw/v2/copy/leader/history_order_list?leader_id=xxx
                url = f"{self.apiw_url}/copy/leader/history_order_list"
                params = {"leader_id": leader_id, "page": 1, "page_size": 50}
                result = await self._request(client, url, "GET", params=params)
                if result and result.get("code") == 200:
                    data_list = result.get("data", [])
                    data.order_history = data_list if isinstance(data_list, list) else []

                # 6. 划转记录
                # https://www.gate.com/apiw/v2/copy/leader/transfer_records?leader_id=xxx
                url = f"{self.apiw_url}/copy/leader/transfer_records"
                params = {"leader_id": leader_id, "page": 1, "page_size": 50}
                result = await self._request(client, url, "GET", params=params)
                if result and result.get("code") == 200:
                    data_list = result.get("data", [])
                    data.transfer_history = data_list if isinstance(data_list, list) else []

            return data

    # 数据保存
    def to_float_or_none(val):
        """将值转换为浮点数，空字符串或 None 返回 None"""
        if val is None or val == "":
            return None
        try:
            return float(val)
        except (ValueError, TypeError):
            return None

    def simplify(data):
        """简化数据"""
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
    logger.info("开始执行 Gate 爬虫...")

    conn = psycopg2.connect(DATABASE_URL)
    scraper = GateScraper()

    # 1. 获取所有类型和周期的数据
    logger.info("开始获取所有类型数据...")
    all_traders = await scraper.fetch_all_list_data()
    if not all_traders:
        logger.warning("未获取到交易员数据")
        return False

    logger.info(f"获取到 {len(all_traders)} 个交易员")

    # 2. 标记旧数据为 inactive
    cursor = conn.cursor()
    new_ids = list(all_traders.keys())
    if new_ids:
        # 删除所有旧数据，重新爬取
        cursor.execute("DELETE FROM gate_portfolio_data")
        conn.commit()
        logger.info("已标记非活跃数据")

    # 3. 保存基础信息
    cursor = conn.cursor()

    for leader_id, data in all_traders.items():
        # 查询是否存在
        cursor.execute("SELECT id FROM gate_portfolio_data WHERE portfolio_id = %s", (leader_id,))
        exists = cursor.fetchone()

        # 准备数据
        user_info = data.get("user_info", {}) or {}
        nickname = user_info.get("nick")
        avatar_url = user_info.get("avatar")
        aum = data.get("aum")
        followers = data.get("curr_follow_num")
        max_copy = data.get("max_follow_num")
        badge_name = data.get("badge_name")
        portfolio_type = data.get("portfolio_type")
        badge_copier_count = data.get("badge_copier_count")
        chart_items = json.dumps(data.get("chart_items")) if data.get("chart_items") else None
        roi_data = json.dumps(data.get("roi_data")) if data.get("roi_data") else None
        pnl_data = json.dumps(data.get("pnl_data")) if data.get("pnl_data") else None
        mdd_data = json.dumps(data.get("mdd_data")) if data.get("mdd_data") else None
        copier_pnl_data = json.dumps(data.get("copier_pnl_data")) if data.get("copier_pnl_data") else None
        win_rate_data = json.dumps(data.get("win_rate_data")) if data.get("win_rate_data") else None
        detail_raw = json.dumps(data)

        if exists:
            cursor.execute(
                """
                UPDATE gate_portfolio_data SET
                    nickname=%s, avatar_url=%s, aum=%s,
                    followers=%s, max_copy=%s, badge_name=%s, chart_items=%s,
                    roi_data=%s, pnl_data=%s, mdd_data=%s, copier_pnl_data=%s,
                    win_rate_data=%s, detail_raw=%s, last_scraped_at=NOW(),
                    portfolio_type=%s, badge_copier_count=%s
                WHERE portfolio_id=%s
            """,
                (
                    nickname,
                    avatar_url,
                    aum,
                    followers,
                    max_copy,
                    badge_name,
                    chart_items,
                    roi_data,
                    pnl_data,
                    mdd_data,
                    copier_pnl_data,
                    win_rate_data,
                    detail_raw,
                    portfolio_type,
                    badge_copier_count,
                    leader_id,
                ),
            )
        else:
            cursor.execute(
                """
                INSERT INTO gate_portfolio_data (
                    portfolio_id, nickname, avatar_url, aum,
                    followers, max_copy, badge_name, chart_items,
                    roi_data, pnl_data, mdd_data, copier_pnl_data,
                    win_rate_data, detail_raw, portfolio_type, badge_copier_count,
                    last_scraped_at, is_active
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), TRUE)
            """,
                (
                    leader_id,
                    nickname,
                    avatar_url,
                    aum,
                    followers,
                    max_copy,
                    badge_name,
                    chart_items,
                    roi_data,
                    pnl_data,
                    mdd_data,
                    copier_pnl_data,
                    win_rate_data,
                    detail_raw,
                    portfolio_type,
                    badge_copier_count,
                ),
            )

    conn.commit()
    logger.info(f"基础信息保存完成，共 {len(all_traders)} 条")

    # 3. 获取详情数据
    logger.info("开始获取详情数据...")

    for leader_id in all_traders.keys():
        try:
            details = await scraper.fetch_details(leader_id)

            # 从详情中提取额外字段
            detail = details.detail or {}
            data = detail.get("data", {}) if isinstance(detail.get("data"), dict) else {}

            config = data.get("config", {})
            profit = data.get("profit", {})

            # 解析时间
            start_time = None
            create_time = config.get("create_time")
            if create_time:
                try:
                    start_time = datetime.fromtimestamp(create_time)
                except:
                    pass

            # 提取新字段
            total_copy_count = profit.get("total_follow_num")
            sharp_ratio = profit.get("sharp_ratio")
            trade_num = profit.get("trade_num")
            win_num = profit.get("win_num")
            loss_num = profit.get("loss_num")
            max_drawdown = profit.get("max_drawdown")
            profit_sharing_rate = config.get("follow_fee_rate")
            duration_days = profit.get("duration_day")
            min_follow_amount = to_float_or_none(config.get("min_follow_amount"))
            max_follow_amount = to_float_or_none(config.get("max_follow_amount"))
            status = config.get("status")
            level = config.get("level")
            intro = config.get("abstract")

            # 提取跟单人盈亏 (curr_follow_profit) -> copier_pnl_data
            curr_follow_profit = profit.get("curr_follow_profit")
            copier_pnl_data = (
                {"7d": curr_follow_profit, "30d": curr_follow_profit, "90d": curr_follow_profit}
                if curr_follow_profit
                else {}
            )

            # 提取胜率 (按周期: seven_day_win_rate, month_win_rate, three_month_win_rate)
            win_rate_data = {}
            swr = profit.get("seven_day_win_rate")
            if swr:
                win_rate_data["7d"] = float(swr) * 100
            mwr = profit.get("month_win_rate")
            if mwr:
                win_rate_data["30d"] = float(mwr) * 100
            tswr = profit.get("three_month_win_rate")
            if tswr:
                win_rate_data["90d"] = float(tswr) * 100

            # 使用 30d 的胜率作为总胜率（存入 win_rate_data）
            # win_rate = win_rate_data.get("30d")  # 删除此字段，保持与 Binance 表结构一致

            # 更新数据库中的详情字段
            cursor.execute(
                """
                UPDATE gate_portfolio_data SET
                    roi_charts = %s,
                    pnl_charts = %s,
                    chart_items = %s,
                    coin_performance = %s,
                    order_history = %s,
                    copy_traders = %s,
                    detail_raw = %s,
                    intro = %s,
                    total_copy_count = %s,
                    start_time = %s,
                    sharp_ratio = %s,
                    trade_num = %s,
                    win_num = %s,
                    loss_num = %s,
                    max_drawdown = %s,
                    profit_sharing_rate = %s,
                    duration_days = %s,
                    min_follow_amount = %s,
                    max_follow_amount = %s,
                    status = %s,
                    level = %s,
                    position_history = %s,
                    transfer_history = %s,
                    copier_pnl_data = %s,
                    win_rate_data = %s,
                    last_scraped_at = NOW()
                WHERE portfolio_id = %s
            """,
                (
                    json.dumps(simplify_all(details.roi_charts)) if details.roi_charts else None,
                    json.dumps(simplify_all(details.pnl_charts)) if details.pnl_charts else None,
                    json.dumps(details.chart_items) if details.chart_items else None,
                    json.dumps(details.coin_performance) if details.coin_performance else None,
                    json.dumps(details.order_history) if details.order_history is not None else None,
                    json.dumps(details.copy_traders) if details.copy_traders is not None else None,
                    json.dumps(details.detail) if details.detail else None,
                    intro,
                    total_copy_count,
                    start_time,
                    sharp_ratio,
                    trade_num,
                    win_num,
                    loss_num,
                    max_drawdown,
                    profit_sharing_rate,
                    duration_days,
                    min_follow_amount,
                    max_follow_amount,
                    status,
                    level,
                    json.dumps(details.position_history) if details.position_history is not None else None,
                    json.dumps(details.transfer_history) if details.transfer_history is not None else None,
                    json.dumps(copier_pnl_data),
                    json.dumps(win_rate_data),
                    leader_id,
                ),
            )
            conn.commit()
            logger.info(f"  详情已更新: {leader_id}")
        except Exception as e:
            logger.error(f"  获取详情失败 {leader_id}: {e}")
            # 事务出错后回滚，恢复事务状态
            try:
                conn.rollback()
            except:
                pass

    # 4. 删除数据不完整的记录（7/30/90天数据不全）
    logger.info("开始清理数据不完整的记录...")
    cursor.execute("""
        DELETE FROM gate_portfolio_data
        WHERE is_active = TRUE
        AND (
            roi_data IS NULL
            OR pnl_data IS NULL
            OR (roi_data->>'7d') IS NULL
            OR (roi_data->>'30d') IS NULL
            OR (roi_data->>'90d') IS NULL
            OR (pnl_data->>'7d') IS NULL
            OR (pnl_data->>'30d') IS NULL
            OR (pnl_data->>'90d') IS NULL
        )
    """)
    deleted_count = cursor.rowcount
    conn.commit()
    logger.info(f"已删除数据不完整的记录: {deleted_count} 条")

    logger.info("完成!")

    conn.close()
    return True


# ========== 主程序 ==========
async def main():
    logger = setup_logger()

    logger.info("=" * 60)
    logger.info(f"[{datetime.now()}] Gate KOL 爬虫执行")
    logger.info(f"重试: 最多 {MAX_RETRIES} 次，间隔 {RETRY_INTERVAL}s")
    logger.info("=" * 60)

    # 执行爬虫（带重试）
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            logger.info(f"[尝试 {attempt}/{MAX_RETRIES}] 开始执行...")
            if await run_scraper(logger):
                logger.info("[成功]")
                return
            logger.warning("[未完成] 准备重试...")
            if attempt < MAX_RETRIES:
                await asyncio.sleep(RETRY_INTERVAL)
        except Exception as e:
            logger.error(f"[错误] {e}")
            if attempt < MAX_RETRIES:
                await asyncio.sleep(RETRY_INTERVAL)

    logger.error(f"[失败] 已重试 {MAX_RETRIES} 次，全部失败!")
    sys.exit(1)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n已停止")
