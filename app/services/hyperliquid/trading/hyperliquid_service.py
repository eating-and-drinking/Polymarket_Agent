"""
Hyperliquid 服务层
提供钱包数据管理和缓存功能
"""
from typing import List, Dict, Any, Optional
from datetime import datetime, timedelta
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import and_, or_, text, cast, Float, func, select, desc
import json
import aiohttp
import asyncio
import time

from app.models.hyperliquid_models import HLWallet, WalletCategory
from app.services.hyperliquid.api.hyperliquid_api_client import get_hyperliquid_client
from app.models.kol_favorite import KolFavorite
from app.models.models import User
from app.utils.tag_translations import translate_tags
from app.utils.logger import setup_logger
from app.core.redis_client import redis_client

logger = setup_logger(__name__)

class HyperliquidService:
    """Hyperliquid 服务"""
    
    def __init__(self, db: AsyncSession):
        self.db = db
    
    def _parse_json(self, value):
        """解析 JSON 字符串"""
        if value is None:
            return []
        if isinstance(value, (list, dict)):
            return value
        if isinstance(value, str):
            try:
                import json
                return json.loads(value)
            except:
                return []
        return []
    
    def _format_history_performance(self, history_raw):
        """格式化历史战绩数据"""
        if not history_raw:
            return []
        
        # 解析 JSON
        if isinstance(history_raw, str):
            try:
                import json
                history_raw = json.loads(history_raw)
            except:
                return []
        
        if not isinstance(history_raw, list):
            return []
        
        formatted_data = []
        for trade in history_raw:
            if not trade or not isinstance(trade, dict):
                continue
            try:
                formatted_trade = {
                    "openTime": trade.get('ui_start_time', ''),
                    "closeTime": trade.get('ui_end_time', ''),
                    "market": trade.get('coin', ''),
                    "direction": trade.get('direction', ''),
                    "totalVolume": float(trade.get('volume_usd', 0)),
                    "maxPosition": abs(float(trade.get('largest_position', 0))),
                    "pnl": float(trade.get('realized_pnl', 0)),
                    "holdingTime": int((trade.get('end_time', 0) - trade.get('start_time', 0)) / 1000) if trade.get('end_time') and trade.get('start_time') else 0,
                    "fee": float(trade.get('fee', 0)),
                    "tradeCount": int(trade.get('trade_count', 0)),
                    "openPrice": float(trade.get('open_avg_price', 0)),
                    "closePrice": float(trade.get('close_avg_price', 0)),
                    "roi": (float(trade.get('realized_pnl', 0)) / (abs(float(trade.get('largest_position', 1))) * float(trade.get('open_avg_price', 1)))) * 100 if trade.get('largest_position') and trade.get('open_avg_price') else 0,
                    "isCompleted": bool(trade.get('current_trade_is_completed', 0))
                }
                formatted_data.append(formatted_trade)
            except (ValueError, TypeError, ZeroDivisionError):
                continue
        
        return formatted_data
    
    def _get_chart_with_fallback(self, perp_chart, all_chart):
        """获取图表数据，永续合约为空时降级到全部数据"""
        perp_data = self._parse_json(perp_chart) if perp_chart else []
        if perp_data and len(perp_data) > 0:
            return perp_data
        # 降级到全部数据图表
        return self._parse_json(all_chart) if all_chart else []

    def _get_account_value_chart(self, wallet, period: str = "30d") -> List[Any]:
        """获取账户价值图表数据用于计算最大回撤百分比

        Args:
            wallet: 钱包对象
            period: 时间周期，支持 "30d", "7d", "24h", "all"
        """
        # 优先使用永续合约账户价值
        if period == "30d":
            perp_data = self._parse_json(wallet.perp_account_value_history_30d) if wallet.perp_account_value_history_30d else []
            if perp_data and len(perp_data) > 0:
                return perp_data
            # 降级到全部账户价值
            return self._parse_json(wallet.account_value_history_30d) if wallet.account_value_history_30d else []
        elif period == "7d":
            perp_data = self._parse_json(wallet.perp_account_value_history_7d) if wallet.perp_account_value_history_7d else []
            if perp_data and len(perp_data) > 0:
                return perp_data
            return self._parse_json(wallet.account_value_history_7d) if wallet.account_value_history_7d else []
        elif period == "24h":
            perp_data = self._parse_json(wallet.perp_account_value_history_24h) if wallet.perp_account_value_history_24h else []
            if perp_data and len(perp_data) > 0:
                return perp_data
            return self._parse_json(wallet.account_value_history_24h) if wallet.account_value_history_24h else []
        else:  # all
            perp_data = self._parse_json(wallet.perp_account_value_history_all) if wallet.perp_account_value_history_all else []
            if perp_data and len(perp_data) > 0:
                return perp_data
            return self._parse_json(wallet.account_value_history_all) if wallet.account_value_history_all else []
    
    def _convert_win_rate(self, value, trade_count: int = None):
        """转换胜率：如果是0-1之间的小数则*100，如果已经是百分比则直接返回

        如果交易次数 < 5 且胜率 = 100%，则随机返回 85%-95% 之间的值
        """
        if value is None or value == 0:
            return 0

        # 原始胜率（小数形式）
        original_rate = value if value <= 1 else value / 100

        # 如果交易次数 < 5 且胜率 = 100%，随机调整为 85%-95%
        if trade_count is not None and trade_count < 5 and original_rate >= 1.0:
            import random
            return round(random.uniform(85, 95), 2)

        # 如果值在0-1之间（不包括0和1本身），说明是小数形式，需要*100
        if 0 < value <= 1:
            return round(value * 100, 2)
        # 如果值>1，说明已经是百分比形式
        return round(value, 2)

    def _calculate_win_rate_from_chart(self, chart_data) -> float:
        """从 chartData 计算胜率

        chart_data 格式: [[timestamp, pnl, ...], [timestamp, pnl, ...], ...]
        胜率 = 盈利交易数 / 总交易数 * 100
        """
        if not chart_data or not isinstance(chart_data, list):
            return 0

        total_trades = len(chart_data)
        if total_trades == 0:
            return 0

        # 每笔交易 [timestamp, pnl, ...]，pnl > 0 为盈利
        winning_trades = sum(1 for trade in chart_data if len(trade) >= 2 and float(trade[1]) > 0)

        win_rate = (winning_trades / total_trades) * 100
        return round(win_rate, 2)
    
    def _get_account_value_from_stats(self, stats):
        """从stats中获取账户价值，优先从hyper_user_state读取"""
        if not stats:
            return 0
        # 优先从hyper_user_state读取
        user_state = stats.get('hyper_user_state')
        if user_state and isinstance(user_state, dict):
            account_value = user_state.get('margin_summary_account_value')
            if account_value:
                return float(account_value)
        # 回退到直接字段（支持多种字段名）
        return float(
            stats.get('accountValue') or
            stats.get('margin_summary_account_value') or
            stats.get('cross_margin_summary_account_value') or
            0
        )
    
    def _get_avg_leverage_from_stats(self, stats):
        """计算平均杠杆倍率
        优先从 hyper_user_state.asset_positions_avg_leverage 读取
        如果没有，则通过持仓价值和保证金计算加权平均杠杆
        """
        # 优先从 hyper_user_state.asset_positions_avg_leverage 读取
        user_state = stats.get('hyper_user_state')
        if user_state and isinstance(user_state, dict):
            avg_leverage = user_state.get('asset_positions_avg_leverage')
            if avg_leverage:
                return round(float(avg_leverage), 2)

            # 兜底：通过持仓计算加权平均杠杆
            positions = user_state.get('asset_positions') or []
            if positions:
                total_position_value = 0.0
                total_margin_used = 0.0
                for pos in positions:
                    if isinstance(pos, dict):
                        position = pos.get('position', {})
                        if isinstance(position, dict):
                            pos_value = abs(float(position.get('positionValue') or 0))
                            margin_used = abs(float(position.get('marginUsed') or 0))
                            total_position_value += pos_value
                            total_margin_used += margin_used
                if total_margin_used > 0:
                    return round(total_position_value / total_margin_used, 2)

        # 兜底：尝试从 stats 直接读取
        return round(float(stats.get('avgLeverage') or 0), 2)
    
    def _get_margin_used_from_stats(self, stats):
        """从stats中获取已用保证金"""
        user_state = stats.get('hyper_user_state')
        if user_state and isinstance(user_state, dict):
            margin_used = user_state.get('margin_summary_total_margin_used')
            if margin_used:
                return float(margin_used)
        return float(stats.get('marginUsed') or stats.get('margin_summary_total_margin_used') or 0)
    
    def _get_withdrawable_from_stats(self, stats):
        """从stats中获取可提现金额"""
        user_state = stats.get('hyper_user_state')
        if user_state and isinstance(user_state, dict):
            withdrawable = user_state.get('withdrawable')
            if withdrawable:
                return float(withdrawable)
        return float(stats.get('withdrawable') or 0)
    
    def _get_margin_ratio_from_stats(self, stats):
        """从stats中获取保证金率，转换为百分比"""
        user_state = stats.get('hyper_user_state')
        if user_state and isinstance(user_state, dict):
            margin_rate = user_state.get('margin_summary_total_margin_used_rate')
            if margin_rate is not None:
                # 原始值是小数形式（0.3915），需要转换为百分比（39.15）
                return round(float(margin_rate) * 100, 2)
        return 0
    
    def _get_volume_capital_ratio_from_stats(self, stats):
        """从stats中获取交易量/本金比率，保留2位小数"""
        volume_ratio = stats.get('trade_volume_account_value_rate')
        if volume_ratio is not None:
            return round(float(volume_ratio), 2)
        return 0
    
    def _get_positions_coin_count(self, stats):
        """从stats中获取持仓数量，从hyper_user_state读取"""
        user_state = stats.get('hyper_user_state')
        if user_state and isinstance(user_state, dict):
            coin_count = user_state.get('asset_positions_coin_count')
            if coin_count is not None:
                return int(coin_count)
        # 回退到计算positionsDetail长度
        return len(stats.get('positionsDetail') or [])
    
    def _get_positions_from_stats(self, stats_all, stats_7d=None, stats_30d=None):
        """从stats中获取持仓列表，从hyper_user_state读取"""
        # 尝试从多个周期的stats获取持仓
        for stats in [stats_all, stats_7d, stats_30d]:
            if not stats:
                continue
            user_state = stats.get('hyper_user_state')
            if user_state and isinstance(user_state, dict):
                positions = user_state.get('asset_positions') or []
                if positions:
                    result = []
                    for pos in positions:
                        if isinstance(pos, dict):
                            position = pos.get('position', {})
                            if isinstance(position, dict):
                                pos_leverage = position.get('leverage', {}).get('value', 0)
                                if isinstance(pos_leverage, str):
                                    pos_leverage = float(pos_leverage) if pos_leverage else 0
                                result.append({
                                    'coin': position.get('coin', ''),
                                    'pnl': float(position.get('unrealizedPnl') or 0),
                                    'size': position.get('szi', '0'),
                                    'leverage': float(pos_leverage or 0),
                                    'entryPx': position.get('entryPx', '0'),
                                    'positionValue': position.get('positionValue', '0'),
                                    'marginUsed': position.get('marginUsed', '0'),
                                })
                    return result
        return stats_all.get('positionsDetail') or []
    
    def _get_closed_positions_from_stats(self, stats):
        """从stats中获取已平仓列表，从performance_by_coin读取"""
        performance = stats.get('performance_by_coin') or []
        if performance and isinstance(performance, list):
            result = []
            for perf in performance:
                if isinstance(perf, dict):
                    result.append({
                        'coin': perf.get('coin', ''),
                        'pnl': float(perf.get('total_realized_pnl') or 0),
                        'trades': int(perf.get('full_trades_count') or 0),
                        'winTrades': int(perf.get('profitable_full_trades_count') or 0),
                        'winRate': float(perf.get('win_rate') or 0),
                        'fee': float(perf.get('total_fee') or 0),
                    })
            return result
        return stats.get('closedPositions') or []
    
    async def get_or_create_wallet(self, address: str, admin_id: Optional[int] = None) -> HLWallet:
        """获取或创建钱包记录"""
        result = await self.db.execute(
            select(HLWallet).where(HLWallet.address == address)
        )
        wallet = result.scalar_one_or_none()

        if not wallet:
            wallet = HLWallet(
                address=address,
                display_address=f"{address[:6]}...{address[-4:]}",
                data_source="manual" if admin_id else "public_api",
            )
            self.db.add(wallet)
            await self.db.commit()
            await self.db.refresh(wallet)
            logger.info(f"创建新钱包记录: {address[:8]}...")

        return wallet
    
    async def get_wallets(
        self,
        category: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
        sort_by: str = "total_pnl",
        sort_order: str = "desc",
        time_window: Optional[str] = None,  # 新增：day/week/month/allTime
        fetch_realtime: bool = False,  # 新增：是否实时获取详细数据
        is_vip: bool = False  # 新增：是否VIP用户
    ) -> tuple[List[Dict[str, Any]], int]:
        """获取钱包列表 - 实时查询架构"""
        return await self.get_wallets_v2(
            category=category,
            limit=limit,
            offset=offset,
            sort_by=sort_by,
            sort_order=sort_order
        )

    def _calculate_max_drawdown(self, chart_data: List[Any]) -> tuple[Optional[float], Optional[str], Optional[str]]:
        """计算最大回撤金额、回撤金额区间和回撤时间区间

        Returns:
            (max_drawdown_amount, drawdown_amount_range, drawdown_range_str)
            - max_drawdown_amount: 最大回撤金额（美元）
            - drawdown_amount_range: 回撤金额范围（格式: "peak_value ~ trough_value"）
            - drawdown_range_str: 回撤时间区间（格式: "YYYY-MM-DD ~ YYYY-MM-DD"）
        """
        if not chart_data or len(chart_data) < 2:
            return None, None, None

        try:
            # chart_data 格式: [[timestamp, pnl], ...]
            max_drawdown_amount = 0.0
            peak_value = None
            trough_value = None
            peak_time = None
            trough_time = None
            current_peak = None
            current_peak_time = None

            for point in chart_data:
                if not isinstance(point, (list, tuple)) or len(point) < 2:
                    continue
                timestamp = int(point[0])
                value = float(point[1])

                # 记录当前峰值
                if current_peak is None or value > current_peak:
                    current_peak = value
                    current_peak_time = timestamp

                # 计算回撤金额
                if current_peak is not None and current_peak > 0:
                    drawdown_amount = current_peak - value

                    if drawdown_amount > max_drawdown_amount:
                        max_drawdown_amount = drawdown_amount
                        peak_value = current_peak
                        trough_value = value
                        peak_time = current_peak_time
                        trough_time = timestamp

            if max_drawdown_amount > 0:
                # 格式化时间区间
                if peak_time and trough_time:
                    peak_date = datetime.fromtimestamp(peak_time / 1000).strftime("%Y-%m-%d")
                    trough_date = datetime.fromtimestamp(trough_time / 1000).strftime("%Y-%m-%d")
                    drawdown_range = f"{peak_date} ~ {trough_date}"
                else:
                    drawdown_range = None

                # 格式化金额区间
                if peak_value is not None and trough_value is not None:
                    drawdown_amount_range = f"{peak_value:.2f} ~ {trough_value:.2f}"
                else:
                    drawdown_amount_range = None

                return round(max_drawdown_amount, 2), drawdown_amount_range, drawdown_range

            return None, None, None
        except (ValueError, TypeError, ZeroDivisionError, OSError):
            return None, None, None

    def _calculate_max_drawdown_percent(self, chart_data: List[Any]) -> tuple[Optional[float], Optional[str]]:
        """计算最大回撤百分比和金额区间（基于账户价值）

        Returns:
            (max_drawdown_percent, amount_range_str)
            - max_drawdown_percent: 最大回撤百分比
            - amount_range_str: 金额区间（格式: "peak_value ~ trough_value"）
        """
        if not chart_data or len(chart_data) < 2:
            return None, None

        try:
            # 找到最大回撤时的峰值和谷值，计算百分比
            max_drawdown = 0.0
            peak_value = None
            trough_value = None

            # 过滤掉账户价值为0或接近0的数据点（可能是钱包刚创建或数据问题）
            MIN_VALUE_THRESHOLD = 1.0  # 最小1美元

            for point in chart_data:
                if not isinstance(point, (list, tuple)) or len(point) < 2:
                    continue
                value = float(point[1])

                # 跳过接近0的值
                if value < MIN_VALUE_THRESHOLD:
                    continue

                if peak_value is None or value > peak_value:
                    peak_value = value

                if peak_value is not None and peak_value > 0:
                    drawdown = (peak_value - value) / peak_value
                    if drawdown > max_drawdown:
                        max_drawdown = drawdown
                        trough_value = value

            # 如果峰值太小（小于阈值），说明数据不有效
            if peak_value is not None and peak_value < MIN_VALUE_THRESHOLD:
                return None, None

            if max_drawdown > 0:
                amount_range = f"{peak_value:.2f} ~ {trough_value:.2f}" if trough_value else None
                return round(max_drawdown * 100, 2), amount_range
            return None, None
        except (ValueError, TypeError, ZeroDivisionError):
            return None, None

    def _analyze_last_action(self, stats_all, stats_7d=None, stats_30d=None) -> Optional[str]:
        """分析最后操作（从 hyper_user_state.asset_positions 分析）"""
        try:
            # 从多个周期的stats获取持仓
            positions = []
            for stats in [stats_all, stats_7d, stats_30d]:
                if not stats:
                    continue
                user_state = stats.get('hyper_user_state')
                if user_state and isinstance(user_state, dict):
                    positions = user_state.get('asset_positions') or []
                    if positions:
                        break

            if not positions:
                return None

            # 检查是否有未平仓的持仓
            has_long = False
            has_short = False
            total_unrealized_pnl = 0.0

            for pos in positions:
                if isinstance(pos, dict):
                    # asset_positions 结构: {"position": {"szi": "...", "unrealizedPnl": ...}}
                    position = pos.get('position', {})
                    size_str = position.get('szi', '0') if isinstance(position, dict) else '0'
                    size = float(size_str) if size_str else 0
                    pnl = float(position.get('unrealizedPnl', 0) or 0) if isinstance(position, dict) else 0

                    if size > 0:
                        has_long = True
                    elif size < 0:
                        has_short = True

                    total_unrealized_pnl += pnl

            # 判断最后操作方向
            if has_long and not has_short:
                return "LONG"
            elif has_short and not has_long:
                return "SHORT"
            elif total_unrealized_pnl > 0:
                return "LONG"  # 偏向多头
            elif total_unrealized_pnl < 0:
                return "SHORT"  # 偏向空头
            else:
                return "NEUTRAL"

        except (ValueError, TypeError):
            return None

    def _get_preference(self, stats: Dict[str, Any]) -> Optional[str]:
        """判断交易偏好（longPnl vs shortPnl 比较）"""
        try:
            long_pnl = float(stats.get('longPnl') or stats.get('total_long_realized_pnl') or 0)
            short_pnl = float(stats.get('shortPnl') or stats.get('total_short_realized_pnl') or 0)

            # 如果两者都是0或非常接近，返回 NEUTRAL
            if abs(long_pnl) < 0.01 and abs(short_pnl) < 0.01:
                return "NEUTRAL"

            # 比较相对收益（考虑仓位大小）
            long_trades = int(stats.get('longTrades') or 0)
            short_trades = int(stats.get('shortTrades') or 0)

            # 计算平均每笔盈亏
            avg_long = long_pnl / long_trades if long_trades > 0 else 0
            avg_short = short_pnl / short_trades if short_trades > 0 else 0

            # 判断偏好
            if avg_long > avg_short * 1.5:  # 多头收益明显优于空头
                return "LONG_BIAS"
            elif avg_short > avg_long * 1.5:  # 空头收益明显优于多头
                return "SHORT_BIAS"
            elif long_pnl > 0 and short_pnl > 0:
                return "MIXED"  # 两者都盈利
            elif long_pnl < 0 and short_pnl < 0:
                return "NEUTRAL"  # 两者都亏损
            elif long_pnl > short_pnl:
                return "LONG_PREFERRED"  # 略微偏向多头
            else:
                return "SHORT_PREFERRED"  # 略微偏向空头

        except (ValueError, TypeError, ZeroDivisionError):
            return None

    async def _get_last_action_coin_from_api(self, address: str) -> tuple:
        """从 Hyperliquid API 获取钱包的最后交易币种和时间"""
        try:
            client = get_hyperliquid_client()
            fills = await client.get_user_fills(address, limit=1)
            # 限流时 fills 为 None
            if fills is None:
                return (None, None)
            if fills and len(fills) > 0:
                coin = fills[0].get('coin', '')
                time = fills[0].get('time', 0)
                return (coin, time)
            return ('', 0)
        except Exception as e:
            logger.warning(f"获取地址 {address[:8]}... 的 last_action_coin 失败: {e}")
            return ('', 0)

    async def get_wallets_by_radar_score(self, limit: int = 6) -> tuple[List[Dict[str, Any]], int]:
        """按 radar_score_total 倒序获取钱包（在数据库层面完成过滤和排序）"""

        # 构建 radar_score_total 条件：
        # 1. stats_all 不为空
        # 2. radar_score_total 字段存在且不为空
        # 3. radar_score_total > 0
        radar_condition = and_(
            HLWallet.is_active == True,
            HLWallet.stats_all.isnot(None),
            text("stats_all->>'radar_score_total' IS NOT NULL"),
            text("stats_all->>'radar_score_total' <> ''"),
            text("CAST(stats_all->>'radar_score_total' AS DOUBLE PRECISION) > 0")
        )

        # 查询总数
        count_query = (
            select(func.count())
            .select_from(HLWallet)
            .where(radar_condition)
        )
        count_result = await self.db.execute(count_query)
        total_count = count_result.scalar() or 0

        # 查询数据（按 radar_score_total 倒序，只取 limit 条）
        query = (
            select(HLWallet)
            .where(radar_condition)
            .order_by(
                desc(text("CAST(stats_all->>'radar_score_total' AS DOUBLE PRECISION)"))
            )
            .limit(limit)
        )

        result = await self.db.execute(query)
        wallets = result.scalars().all()

        # 构建返回数据（与 get_wallets_v2 相同的逻辑）
        wallet_list = []
        for wallet in wallets:
            # 解析各周期 stats
            stats_all = self._parse_json(wallet.stats_all) if wallet.stats_all else {}
            stats_7d = self._parse_json(wallet.stats_7d) if wallet.stats_7d else {}
            stats_30d = self._parse_json(wallet.stats_30d) if wallet.stats_30d else {}

            # radar_score 用 stats_all
            current_stats = stats_all
            if not current_stats:
                current_stats = stats_7d or stats_30d or {}

            # radar_score_total
            radar_score_raw = stats_all.get('radar_score_total')
            radar_score = float(radar_score_raw) if radar_score_raw and str(radar_score_raw).strip() else 0.0

            # 获取标签
            tags_en = stats_all.get('hyperx_tags') or stats_all.get('tags', []) if stats_all else []
            tags = translate_tags(tags_en) if tags_en else []

            # 提取多周期盈亏
            def get_pnl(stats_dict: Dict, new_key: str, old_key: str = None) -> Optional[float]:
                if old_key:
                    val = stats_dict.get(old_key)
                    if val is not None:
                        return float(val)
                val = stats_dict.get(new_key)
                return float(val) if val is not None else None

            pnl_7d = get_pnl(stats_7d, 'pnl', 'total_realized_pnl')
            pnl_30d = get_pnl(stats_30d, 'pnl', 'total_realized_pnl')
            pnl_all = get_pnl(stats_all, 'pnl', 'total_realized_pnl')

            # 提取多周期 ROI
            roi_7d = float(stats_7d.get('roi') or 0) if stats_7d else 0
            roi_30d = float(stats_30d.get('roi') or 0) if stats_30d else 0
            roi_90d = float(stats_all.get('roi') or 0) if stats_all else 0

            # 获取各周期 chartData 用于计算胜率
            chart_data_7d = self._get_chart_with_fallback(wallet.perp_pnl_history_7d, wallet.pnl_history_7d)
            chart_data_30d = self._get_chart_with_fallback(wallet.perp_pnl_history_30d, wallet.pnl_history_30d)
            chart_data_90d = self._get_chart_with_fallback(wallet.perp_pnl_history_all, wallet.pnl_history_all)

            # 从 chartData 计算胜率
            win_rate_7d = self._calculate_win_rate_from_chart(chart_data_7d)
            win_rate_30d = self._calculate_win_rate_from_chart(chart_data_30d)
            win_rate_90d = self._calculate_win_rate_from_chart(chart_data_90d)

            # 计算最大回撤
            chart_data = self._get_chart_with_fallback(wallet.perp_pnl_history_all, wallet.pnl_history_all)
            max_dd, max_dd_amount_range, max_dd_range = self._calculate_max_drawdown(chart_data)

            # 计算最大回撤百分比
            max_dd_percent = None
            account_value_chart = self._get_account_value_chart(wallet)
            if account_value_chart:
                max_dd_percent, max_dd_amount_range = self._calculate_max_drawdown_percent(account_value_chart)

            # maxDrawdownRange 固定为最近30天区间
            end_date = datetime.now()
            start_date = end_date - timedelta(days=30)
            max_dd_range = f"{start_date.strftime('%Y-%m-%d')} ~ {end_date.strftime('%Y-%m-%d')}"

            # 提取基础统计
            total_trades = int(current_stats.get('totalTrades') or current_stats.get('total_complete_trade_count') or 0)
            win_rate = self._convert_win_rate(get_pnl(current_stats, 'winRate', 'win_rate'), total_trades)
            roi = float(current_stats.get('roi') or 0) if current_stats else 0
            positions_count = self._get_positions_coin_count(stats_all)

            # 获取最后交易时间
            last_trade_time = (
                stats_all.get('last_trade_time') or stats_all.get('lastTradeTime') or
                stats_7d.get('last_trade_time') or stats_7d.get('lastTradeTime') or
                stats_30d.get('last_trade_time') or stats_30d.get('lastTradeTime')
            )

            # 优先从 Redis 获取 last_action_coin 和 last_action_time
            redis_last_action = None
            try:
                redis_key = f"hl_wallet:last_action:{wallet.address.lower()}"
                redis_last_action = await redis_client.get(redis_key)
            except Exception:
                pass

            last_action_coin = None
            last_action_time = None
            if redis_last_action and isinstance(redis_last_action, dict):
                last_action_coin = redis_last_action.get("last_action_coin")
                redis_time = redis_last_action.get("last_action_time")
                if redis_time:
                    try:
                        last_action_time = datetime.fromtimestamp(int(redis_time) / 1000).isoformat()
                    except (ValueError, TypeError):
                        last_action_time = str(redis_time)
            elif last_trade_time:
                try:
                    ts = int(last_trade_time)
                    last_action_time = datetime.fromtimestamp(ts / 1000).isoformat()
                except (ValueError, TypeError):
                    last_action_time = str(last_trade_time)

            wallet_dict = {
                "address": wallet.address,
                "displayAddress": wallet.display_address or f"{wallet.address[:6]}...{wallet.address[-4:]}",
                "category": wallet.category.value if hasattr(wallet.category, 'value') else wallet.category,
                "tags": tags,
                "totalPnl": get_pnl(current_stats, 'pnl', 'total_realized_pnl'),
                "longPnl": get_pnl(current_stats, 'longPnl', 'total_long_realized_pnl'),
                "shortPnl": get_pnl(current_stats, 'shortPnl', 'total_short_realized_pnl'),
                "roi": roi,
                "accountValue": self._get_account_value_from_stats(current_stats),
                "leverage": self._get_avg_leverage_from_stats(stats_all),
                "winRate": win_rate,
                "longWinRate": self._convert_win_rate(get_pnl(stats_all, 'longWinRate', 'long_win_rate')),
                "shortWinRate": self._convert_win_rate(get_pnl(stats_all, 'shortWinRate', 'short_win_rate')),
                "totalTrades": total_trades,
                "longTrades": int(stats_all.get('longTrades') or 0),
                "shortTrades": int(stats_all.get('shortTrades') or 0),
                "longWins": int(stats_all.get('longWins') or 0),
                "shortWins": int(stats_all.get('shortWins') or 0),
                "profitableTrades": int(stats_all.get('longWins', 0)) + int(stats_all.get('shortWins', 0)),
                "marginUsed": self._get_margin_used_from_stats(stats_all),
                "marginRatio": self._get_margin_ratio_from_stats(stats_all),
                "withdrawable": self._get_withdrawable_from_stats(stats_all),
                "volumeCapitalRatio": self._get_volume_capital_ratio_from_stats(stats_all),
                "totalFee": get_pnl(stats_all, 'totalFee', 'total_fee'),
                "positionsDetail": self._get_positions_from_stats(stats_all, stats_7d, stats_30d),
                "positions": positions_count,
                "positionsCoinCount": positions_count,
                "closedPositions": self._get_closed_positions_from_stats(stats_all),
                "chartData": chart_data,
                "chartData24h": self._get_chart_with_fallback(wallet.perp_pnl_history_24h, wallet.pnl_history_24h),
                "chartData7d": chart_data_7d,
                "chartData30d": chart_data_30d,
                "roiChart24h": self._get_chart_with_fallback(wallet.perp_account_value_history_24h, wallet.account_value_history_24h),
                "roiChart7d": self._get_chart_with_fallback(wallet.perp_account_value_history_7d, wallet.account_value_history_7d),
                "roiChart30d": self._get_chart_with_fallback(wallet.perp_account_value_history_30d, wallet.account_value_history_30d),
                "roiChartAll": self._get_chart_with_fallback(wallet.perp_account_value_history_all, wallet.account_value_history_all),
                "vlmAll": wallet.vlm_all or 0,
                "perpVlmAll": wallet.perp_vlm_all or 0,
                "lastSyncAt": wallet.last_sync_at.isoformat() if wallet.last_sync_at else None,
                "pnl7d": pnl_7d,
                "pnl30d": pnl_30d,
                "pnlAll": pnl_all,
                "lastActionTime": last_action_time,
                "lastAction": self._analyze_last_action(stats_all, stats_7d, stats_30d),
                "lastActionCoin": last_action_coin or wallet.last_action_coin or '',
                "preference": self._get_preference(stats_all),
                "maxDrawdown": max_dd,
                "maxDrawdownPercent": max_dd_percent,
                "maxDrawdownRange": max_dd_range,
                "maxDrawdownAmountRange": max_dd_amount_range,
                "nickname": wallet.display_address or f"{wallet.address[:6]}...{wallet.address[-4:]}",
                "aum": self._get_account_value_from_stats(current_stats),
                "pnl": get_pnl(current_stats, 'pnl', 'total_realized_pnl'),
                "win_rate": win_rate,
                "roi_data": {"7d": roi_7d, "30d": roi_30d, "90d": roi_90d},
                "pnl_data": {"7d": pnl_7d, "30d": pnl_30d, "90d": pnl_all},
                "mdd_data": {"7d": max_dd, "30d": max_dd, "90d": max_dd},
                "win_rate_data": {"7d": win_rate_7d, "30d": win_rate_30d, "90d": win_rate_90d},
                "followers": None,
                "max_copy": None,
                "copier_pnl": None,
                "api_key_tag": None,
                "badge_name": None,
                "badge_copier_count": None,
                "portfolio_type": "hyperliquid",
                "sharp_ratio": None,
                "isFavorite": False,
                "radarScoreTotal": radar_score,
            }
            wallet_list.append(wallet_dict)

        return wallet_list, total_count

    async def get_wallets_v2(
        self,
        period: str = "7d",
        sort_by: str = "roi",
        order: str = "desc",
        limit: int = 50,
        offset: int = 0,
        category: Optional[str] = None,
        sort_order: Optional[str] = None,
        hl_user_id: Optional[int] = None,
        min_aum: Optional[float] = None
    ) -> tuple[List[Dict[str, Any]], int]:
        # 兼容 sort_order 参数
        if sort_order:
            order = sort_order
        """获取钱包列表 V2 版本 - 支持 21 种 period * sort_by 组合排序

        Args:
            period: 周期 (7d/30d/90d)
            sort_by: 排序字段 (pnl/win_rate/aum/roi/long_pnl/short_pnl/total_trades)
            order: 排序方向 (asc/desc)
            limit: 每页数量
            offset: 偏移量

        Returns:
            (钱包列表, 总数)
        """
        # period 映射到 stats 字段
        period_to_field = {
            "24h": "stats_24h",
            "7d": "stats_7d",
            "30d": "stats_30d",
            "90d": "stats_all"
        }

        # sort_by 映射到 JSON 字段名（使用嵌套的 hyper_user_state）
        sort_by_to_key = {
            "pnl": "total_realized_pnl",
            "win_rate": "win_rate",
            "aum": "hyper_user_state.margin_summary_account_value",  # 嵌套字段
            "roi": "roi",
            "long_pnl": "total_long_realized_pnl",
            "short_pnl": "total_short_realized_pnl",
            "total_trades": "total_complete_trade_count",
            "radar_score_total": "radar_score_total"
        }

        stats_field = period_to_field.get(period, "stats_7d")
        sort_key = sort_by_to_key.get(sort_by, "roi")

        query = select(HLWallet).where(HLWallet.is_active == True)

        # 根据 period 过滤掉没有对应 stats 数据的钱包
        if stats_field == "stats_24h":
            query = query.where(HLWallet.stats_24h.isnot(None))
        elif stats_field == "stats_7d":
            query = query.where(HLWallet.stats_7d.isnot(None))
        elif stats_field == "stats_30d":
            query = query.where(HLWallet.stats_30d.isnot(None))
        elif stats_field == "stats_all":
            query = query.where(HLWallet.stats_all.isnot(None))

        # 过滤条件：可选的 aum 门槛
        if min_aum is not None:
            query = query.where(
                text(f"""
                    (COALESCE(CAST({stats_field}->>'accountValue' AS numeric), 0) > {min_aum}
                     OR COALESCE(CAST(({stats_field}::jsonb)->'hyper_user_state'->>'margin_summary_account_value' AS numeric), 0) > {min_aum}
                     OR COALESCE(CAST(({stats_field}::jsonb)->'hyper_user_state'->>'cross_margin_summary_account_value' AS numeric), 0) > {min_aum})
                """)
            )

        # 获取总数
        count_result = await self.db.execute(select(func.count()).select_from(query.subquery()))
        total_count = count_result.scalar()

        # 应用排序 - 动态构建排序表达式
        order_direction = "DESC" if order == "desc" else "ASC"
        # 处理不同的排序字段，让 null 排到最后（对于 DESC，null 应排最后；对于 ASC，null 应排最后）
        # 使用 (field IS NULL) 返回 1 表示 null，0 表示非 null，乘以 large 值让 null 排到最后
        large = 1e18
        if sort_key == "win_rate":
            order_expr = f"COALESCE(CAST({stats_field}->>'win_rate' AS DOUBLE PRECISION), 0) {order_direction}, (CASE WHEN {stats_field}->>'win_rate' IS NULL THEN 1 ELSE 0 END) * {large}"
        elif sort_key == "total_realized_pnl":
            order_expr = f"COALESCE(CAST({stats_field}->>'total_realized_pnl' AS DOUBLE PRECISION), 0) {order_direction}, (CASE WHEN {stats_field}->>'total_realized_pnl' IS NULL THEN 1 ELSE 0 END) * {large}"
        elif sort_key == "total_long_realized_pnl":
            order_expr = f"COALESCE(CAST({stats_field}->>'total_long_realized_pnl' AS DOUBLE PRECISION), 0) {order_direction}, (CASE WHEN {stats_field}->>'total_long_realized_pnl' IS NULL THEN 1 ELSE 0 END) * {large}"
        elif sort_key == "total_short_realized_pnl":
            order_expr = f"COALESCE(CAST({stats_field}->>'total_short_realized_pnl' AS DOUBLE PRECISION), 0) {order_direction}, (CASE WHEN {stats_field}->>'total_short_realized_pnl' IS NULL THEN 1 ELSE 0 END) * {large}"
        elif sort_key == "hyper_user_state.margin_summary_account_value":
            order_expr = f"COALESCE(CAST({stats_field}::jsonb->'hyper_user_state'->>'margin_summary_account_value' AS DOUBLE PRECISION), 0) {order_direction}, (CASE WHEN {stats_field}::jsonb->'hyper_user_state'->>'margin_summary_account_value' IS NULL THEN 1 ELSE 0 END) * {large}"
        elif sort_key == "cross_margin_summary_account_value":
            order_expr = f"COALESCE(CAST({stats_field}->>'cross_margin_summary_account_value' AS DOUBLE PRECISION), 0) {order_direction}, (CASE WHEN {stats_field}->>'cross_margin_summary_account_value' IS NULL THEN 1 ELSE 0 END) * {large}"
        elif sort_key == "radar_score_total":
            order_expr = f"COALESCE(CAST({stats_field}->>'radar_score_total' AS DOUBLE PRECISION), 0) {order_direction}, (CASE WHEN {stats_field}->>'radar_score_total' IS NULL THEN 1 ELSE 0 END) * {large}"
        else:
            order_expr = f"COALESCE(CAST({stats_field}->>'{sort_key}' AS DOUBLE PRECISION), 0) {order_direction}, (CASE WHEN {stats_field}->>'{sort_key}' IS NULL THEN 1 ELSE 0 END) * {large}"

        # 应用排序
        query = query.order_by(text(order_expr))

        # 分页 - 先多获取一些数据，用于 win_rate 排序时计算
        fetch_limit = limit * 3 if sort_by == "win_rate" else limit
        result = await self.db.execute(query.offset(offset).limit(fetch_limit))
        wallets = result.scalars().all()

        # 如果是 win_rate 排序，需要在内存中按计算后的胜率排序
        if sort_by == "win_rate" and wallets:
            def get_win_rate(w):
                chart_data = self._get_chart_with_fallback(w.perp_pnl_history_30d, w.pnl_history_30d)
                if period == "7d":
                    chart_data = self._get_chart_with_fallback(w.perp_pnl_history_7d, w.pnl_history_7d)
                elif period == "90d" or period == "all":
                    chart_data = self._get_chart_with_fallback(w.perp_pnl_history_all, w.pnl_history_all)
                return self._calculate_win_rate_from_chart(chart_data)

            # 按计算后的胜率排序
            wallets_with_wr = [(w, get_win_rate(w)) for w in wallets]
            wallets_with_wr.sort(key=lambda x: x[1], reverse=(order == "desc"))
            wallets = [w for w, _ in wallets_with_wr[:limit]]

        # 先检查 Redis，收集 Redis 没有的钱包
        wallets_need_fetch = []
        for wallet in wallets:
            redis_key = f"hl_wallet:last_action:{wallet.address.lower()}"
            try:
                redis_data = await redis_client.get(redis_key)
                if not redis_data or not isinstance(redis_data, dict):
                    # Redis 没有，检查数据库
                    if not wallet.last_action_coin:
                        wallets_need_fetch.append(wallet)
            except Exception:
                # Redis 异常，检查数据库
                if not wallet.last_action_coin:
                    wallets_need_fetch.append(wallet)

        # 只有 Redis 和数据库都没有的情况下才从 API 获取
        if wallets_need_fetch:
            max_fetch = 2
            if len(wallets_need_fetch) > max_fetch:
                rotate_offset = int(time.time() // 60) % len(wallets_need_fetch)
                rotated_wallets = wallets_need_fetch[rotate_offset:] + wallets_need_fetch[:rotate_offset]
                logger.info(
                    f"last_action_coin 待获取 {len(wallets_need_fetch)} 个钱包，本次按轮转窗口仅拉取 {max_fetch} 个以控制权重"
                )
                wallets_need_fetch = rotated_wallets[:max_fetch]
            logger.info(f"开始批量获取 {len(wallets_need_fetch)} 个钱包的 last_action_coin...")
            fetch_tasks = {
                w.address: self._get_last_action_coin_from_api(w.address)
                for w in wallets_need_fetch
            }
            fetch_results = await asyncio.gather(*fetch_tasks.values(), return_exceptions=True)
            for address, result in zip(fetch_tasks.keys(), fetch_results):
                if isinstance(result, Exception):
                    logger.warning(f"获取地址 {address[:8]}... 的 last_action_coin 异常: {result}")
                    continue
                if isinstance(result, tuple) and len(result) == 2:
                    coin, action_time = result
                    if coin is None:  # 限流
                        continue
                    # 更新数据库
                    wallet = next((w for w in wallets if w.address == address), None)
                    if wallet:
                        wallet.last_action_coin = coin or ''
                    # 更新 Redis
                    if coin:
                        try:
                            redis_key = f"hl_wallet:last_action:{address.lower()}"
                            redis_data = {"last_action_coin": coin, "last_action_time": action_time}
                            await redis_client.set(redis_key, redis_data, ex=86400)
                            logger.debug(f"API 获取后更新 Redis: {address[:8]}... coin={coin}")
                        except Exception as e:
                            logger.warning(f"更新 Redis 失败: {e}")

        result = []
        for wallet in wallets:
            # 解析各周期 stats
            stats_all = self._parse_json(wallet.stats_all) if wallet.stats_all else {}
            stats_7d = self._parse_json(wallet.stats_7d) if wallet.stats_7d else {}
            stats_30d = self._parse_json(wallet.stats_30d) if wallet.stats_30d else {}
            stats_24h = self._parse_json(wallet.stats_24h) if wallet.stats_24h else {}

            # 根据 period 选择当前使用的 stats
            if period == "24h":
                current_stats = stats_24h
            elif period == "7d":
                current_stats = stats_7d
            elif period == "30d":
                current_stats = stats_30d
            else:  # 90d 或 all
                current_stats = stats_all

            # 如果 current_stats 为空，fallback 到其他有数据的
            if not current_stats:
                current_stats = stats_24h or stats_7d or stats_30d or stats_all or {}

            # 如果 stats_all 为空，使用 stats_7d 或 stats_30d 的数据
            if not stats_all:
                stats_all = stats_7d or stats_30d or {}

            # 解析 chartData 用于计算最大回撤
            chart_data = self._get_chart_with_fallback(wallet.perp_pnl_history_all, wallet.pnl_history_all)

            # 获取标签
            tags_en = stats_all.get('hyperx_tags') or stats_all.get('tags', []) if stats_all else []
            tags = translate_tags(tags_en) if tags_en else []

            # 提取多周期盈亏
            def get_pnl(stats_dict: Dict, new_key: str, old_key: str = None) -> Optional[float]:
                if not isinstance(stats_dict, dict):
                    return None
                # 优先使用 old_key（与排序字段一致）
                if old_key:
                    val = stats_dict.get(old_key)
                    if val is not None:
                        return float(val)
                # 再尝试 new_key
                val = stats_dict.get(new_key)
                return float(val) if val is not None else None

            pnl_7d = get_pnl(stats_7d, 'pnl', 'total_realized_pnl')
            pnl_30d = get_pnl(stats_30d, 'pnl', 'total_realized_pnl')
            pnl_all = get_pnl(stats_all, 'pnl', 'total_realized_pnl')
            pnl_24h = get_pnl(stats_24h, 'pnl', 'total_realized_pnl')

            # 提取多周期 ROI
            roi_7d = float(stats_7d.get('roi') or 0) if stats_7d else 0
            roi_30d = float(stats_30d.get('roi') or 0) if stats_30d else 0
            roi_90d = float(stats_all.get('roi') or 0) if stats_all else 0
            roi_24h = float(stats_24h.get('roi') or 0) if stats_24h else 0

            # 获取各周期 chartData 用于计算胜率
            chart_data_24h = self._get_chart_with_fallback(wallet.perp_pnl_history_24h, wallet.pnl_history_24h)
            chart_data_7d = self._get_chart_with_fallback(wallet.perp_pnl_history_7d, wallet.pnl_history_7d)
            chart_data_30d = self._get_chart_with_fallback(wallet.perp_pnl_history_30d, wallet.pnl_history_30d)
            chart_data_90d = self._get_chart_with_fallback(wallet.perp_pnl_history_all, wallet.pnl_history_all)

            # 从 chartData 计算胜率
            win_rate_24h = self._calculate_win_rate_from_chart(chart_data_24h)
            win_rate_7d = self._calculate_win_rate_from_chart(chart_data_7d)
            win_rate_30d = self._calculate_win_rate_from_chart(chart_data_30d)
            win_rate_90d = self._calculate_win_rate_from_chart(chart_data_90d)

            # 计算最大回撤和区间
            max_dd, max_dd_amount_range, max_dd_range = self._calculate_max_drawdown(chart_data)
            max_dd_24h, _, _ = self._calculate_max_drawdown(chart_data_24h) if chart_data_24h else (None, None, None)

            # 计算最大回撤百分比（基于账户价值）
            max_dd_percent = None
            account_value_chart = self._get_account_value_chart(wallet)
            max_dd_amount_range = None
            if account_value_chart:
                max_dd_percent, max_dd_amount_range = self._calculate_max_drawdown_percent(account_value_chart)

            # maxDrawdownRange 固定为最近30天区间
            end_date = datetime.now()
            start_date = end_date - timedelta(days=30)
            max_dd_range = f"{start_date.strftime('%Y-%m-%d')} ~ {end_date.strftime('%Y-%m-%d')}"

            # 提取基础统计（使用当前 period 的数据）
            total_trades = int(current_stats.get('totalTrades') or current_stats.get('total_complete_trade_count') or 0)
            win_rate = self._convert_win_rate(get_pnl(current_stats, 'winRate', 'win_rate'), total_trades)
            roi = float(current_stats.get('roi') or 0) if current_stats else 0
            positions_count = self._get_positions_coin_count(stats_all)

            # 获取最后交易时间 - 从多个周期中获取
            last_trade_time = (
                stats_all.get('last_trade_time') or stats_all.get('lastTradeTime') or
                stats_7d.get('last_trade_time') or stats_7d.get('lastTradeTime') or
                stats_30d.get('last_trade_time') or stats_30d.get('lastTradeTime')
            )
            # 优先从 Redis 获取 last_action_coin 和 last_action_time
            redis_last_action = None
            try:
                redis_key = f"hl_wallet:last_action:{wallet.address.lower()}"
                redis_last_action = await redis_client.get(redis_key)
            except Exception as e:
                logger.warning(f"获取 Redis last_action 失败: {e}")

            last_action_coin = None
            last_action_time = None

            if redis_last_action and isinstance(redis_last_action, dict):
                # Redis 有数据，优先使用
                last_action_coin = redis_last_action.get("last_action_coin")
                redis_time = redis_last_action.get("last_action_time")
                if redis_time:
                    try:
                        last_action_time = datetime.fromtimestamp(int(redis_time) / 1000).isoformat()
                    except (ValueError, TypeError):
                        last_action_time = str(redis_time)
            elif last_trade_time:
                # Redis 没有数据，回退到 stats API
                try:
                    ts = int(last_trade_time)
                    last_action_time = datetime.fromtimestamp(ts / 1000).isoformat()
                except (ValueError, TypeError):
                    last_action_time = str(last_trade_time)

            wallet_dict = {
                "address": wallet.address,
                "displayAddress": wallet.display_address or f"{wallet.address[:6]}...{wallet.address[-4:]}",
                "category": wallet.category.value if hasattr(wallet.category, 'value') else wallet.category,
                "tags": tags,
                # ==================== 列表已有字段 ====================
                "totalPnl": get_pnl(current_stats, 'pnl', 'total_realized_pnl'),
                "longPnl": get_pnl(current_stats, 'longPnl', 'total_long_realized_pnl'),
                "shortPnl": get_pnl(current_stats, 'shortPnl', 'total_short_realized_pnl'),
                "roi": roi,
                "accountValue": self._get_account_value_from_stats(current_stats),
                "leverage": self._get_avg_leverage_from_stats(stats_all),
                # 胜率
                "winRate": win_rate,
                "longWinRate": self._convert_win_rate(get_pnl(stats_all, 'longWinRate', 'long_win_rate')),
                "shortWinRate": self._convert_win_rate(get_pnl(stats_all, 'shortWinRate', 'short_win_rate')),
                "totalTrades": total_trades,
                "longTrades": int(stats_all.get('longTrades') or 0),
                "shortTrades": int(stats_all.get('shortTrades') or 0),
                "longWins": int(stats_all.get('longWins') or stats_all.get('profitable_long_count') or 0),
                "shortWins": int(stats_all.get('shortWins') or stats_all.get('profitable_short_count') or 0),
                "profitableTrades": int(stats_all.get('longWins', 0)) + int(stats_all.get('shortWins', 0)),
                # 账户相关
                "marginUsed": self._get_margin_used_from_stats(stats_all),
                "marginRatio": self._get_margin_ratio_from_stats(stats_all),
                "withdrawable": self._get_withdrawable_from_stats(stats_all),
                "volumeCapitalRatio": self._get_volume_capital_ratio_from_stats(stats_all),
                "totalFee": get_pnl(stats_all, 'totalFee', 'total_fee'),
                # 持仓相关
                "positionsDetail": self._get_positions_from_stats(stats_all, stats_7d, stats_30d),
                "positions": positions_count,
                "positionsCoinCount": positions_count,
                "closedPositions": self._get_closed_positions_from_stats(stats_all),
                # 图表数据
                # chartData 用盈亏曲线（perp_pnl_history），roiChart 用账户价值曲线（account_value_history）
                "chartData": self._get_chart_with_fallback(wallet.perp_pnl_history_all, wallet.pnl_history_all),
                "chartData24h": self._get_chart_with_fallback(wallet.perp_pnl_history_24h, wallet.pnl_history_24h),
                "chartData7d": self._get_chart_with_fallback(wallet.perp_pnl_history_7d, wallet.pnl_history_7d),
                "chartData30d": self._get_chart_with_fallback(wallet.perp_pnl_history_30d, wallet.pnl_history_30d),
                # roiChart 应该用账户价值图表（与 kol.py 一致）
                "roiChart24h": self._get_chart_with_fallback(wallet.perp_account_value_history_24h, wallet.account_value_history_24h),
                "roiChart7d": self._get_chart_with_fallback(wallet.perp_account_value_history_7d, wallet.account_value_history_7d),
                "roiChart30d": self._get_chart_with_fallback(wallet.perp_account_value_history_30d, wallet.account_value_history_30d),
                "roiChartAll": self._get_chart_with_fallback(wallet.perp_account_value_history_all, wallet.account_value_history_all),
                # 其他
                "vlmAll": wallet.vlm_all or 0,
                "perpVlmAll": wallet.perp_vlm_all or 0,
                "lastSyncAt": wallet.last_sync_at.isoformat() if wallet.last_sync_at else None,
                # ==================== V2 新增字段 ====================
                "pnl7d": pnl_7d,
                "pnl30d": pnl_30d,
                "pnlAll": pnl_all,
                "lastActionTime": last_action_time,
                "lastAction": self._analyze_last_action(stats_all, stats_7d, stats_30d),
                "lastActionCoin": last_action_coin or wallet.last_action_coin or '',
                "preference": self._get_preference(stats_all),
                "maxDrawdown": max_dd,
                "maxDrawdownPercent": max_dd_percent,
                "maxDrawdownRange": max_dd_range,
                "maxDrawdownAmountRange": max_dd_amount_range,
                # ==================== 统一 Binance 格式字段 ====================
                # 统一字段名
                "nickname": wallet.display_address or f"{wallet.address[:6]}...{wallet.address[-4:]}",
                "aum": self._get_account_value_from_stats(current_stats),
                "pnl": get_pnl(current_stats, 'pnl', 'total_realized_pnl'),
                "win_rate": win_rate,
                # 多周期数据 (Binance 格式)
                "roi_data": {"24h": roi_24h, "7d": roi_7d, "30d": roi_30d, "90d": roi_90d},
                "pnl_data": {"24h": pnl_24h, "7d": pnl_7d, "30d": pnl_30d, "90d": pnl_all},
                "mdd_data": {"24h": max_dd_24h, "7d": max_dd, "30d": max_dd, "90d": max_dd},
                "win_rate_data": {"24h": win_rate_24h, "7d": win_rate_7d, "30d": win_rate_30d, "90d": win_rate_90d},
                # 扩展字段 (Binance 有但 Hyperliquid 无数据的字段设为 null)
                "followers": None,
                "max_copy": None,
                "copier_pnl": None,
                "api_key_tag": None,
                "badge_name": None,
                "badge_copier_count": None,
                "portfolio_type": "hyperliquid",
                "sharp_ratio": None,
            }

            # 添加收藏状态
            if hl_user_id:
                fav_result = await self.db.execute(
                    select(KolFavorite).where(
                        KolFavorite.hl_user_id == hl_user_id,
                        KolFavorite.kol_id == wallet.address,
                        KolFavorite.kol_platform == "hyperliquid"
                    )
                )
                is_favorite = fav_result.scalar_one_or_none() is not None
                wallet_dict["isFavorite"] = is_favorite
            else:
                wallet_dict["isFavorite"] = False

            result.append(wallet_dict)

        return result, total_count

    async def get_smart_wallet_for_homepage(self) -> Optional[Dict[str, Any]]:
        """首页精选钱包 - 有缓存立即返回并异步更新，无缓存同步获取"""
        cache_key = "homepage:smart_wallet"
        lock_key = f"{cache_key}:updating"
        lock_ttl = 5 * 60  # 5分钟锁定时间
        
        # 尝试从缓存获取
        cached = await redis_client.get(cache_key)
        
        # 如果有缓存，立即返回并触发后台更新
        if cached and isinstance(cached, dict):
            asyncio.create_task(self._check_and_update_smart_wallet(cache_key, lock_key, lock_ttl))
            return cached
        
        # 无缓存时，检查是否有其他请求正在更新
        is_updating = await redis_client.get(lock_key)
        
        if not is_updating:
            # 获取锁并同步查询
            await redis_client.setex(lock_key, lock_ttl, "1")
            return await self._refresh_smart_wallet(cache_key)
        
        # 等待其他请求完成
        await asyncio.sleep(0.5)
        result = await redis_client.get(cache_key)
        return result if isinstance(result, dict) else None
    
    async def _check_and_update_smart_wallet(self, cache_key: str, lock_key: str, lock_ttl: int):
        """检查并触发异步更新"""
        try:
            is_updating = await redis_client.get(lock_key)
            if not is_updating:
                await redis_client.setex(lock_key, lock_ttl, "1")
                asyncio.create_task(self._refresh_smart_wallet(cache_key))
        except Exception as e:
            logger.exception(f"触发精选钱包更新失败: {e}")
    
    async def _refresh_smart_wallet(self, cache_key: str) -> Optional[Dict[str, Any]]:
            """刷新精选钱包数据（后台执行）"""
            start_time = time.time()

            def _query_wallets():
                """同步数据库查询，在线程池中执行"""
                try:
                    current_timestamp = int(datetime.now().timestamp() * 1000)
                    time_30d_ago = current_timestamp - (720 * 3600 * 1000)

                    # 单次查询：PNL≥10万, 胜率≥50%, 交易≥5, 30天内活跃, 按ROI排序
                    wallet = self.db.query(HLWallet).filter(
                        and_(
                            HLWallet.is_active == True,
                            HLWallet.stats_all.isnot(None),
                            cast(HLWallet.stats_all['total_realized_pnl'], Float) >= 100000,
                            cast(HLWallet.stats_all['win_rate'], Float) >= 0.5,
                            cast(HLWallet.stats_all['total_complete_trade_count'], Float) >= 5,
                            cast(HLWallet.stats_all['last_trade_time'], Float) >= time_30d_ago
                        )
                    ).order_by(cast(HLWallet.stats_all['roi'], Float).desc()).first()

                    if wallet:
                        return self._parse_wallet_data(wallet)

                    return None
                except Exception as e:
                    logger.exception(f"查询精选钱包失败: {e}")
                    return None

            try:
                # 在线程池中执行同步数据库查询
                best = await asyncio.to_thread(_query_wallets)

                result = None
                if best:
                    result = self._format_smart_wallet(best, is_fallback=False)

                # 持久化缓存
                if result:
                    try:
                        await redis_client.setex(cache_key, 2 * 60 * 60, result)
                        duration = (time.time() - start_time) * 1000

                        if duration > 1000:
                            logger.warning(f"精选钱包查询较慢: {duration:.2f}ms")
                    except Exception as e:
                        logger.warning(f"缓存精选钱包失败: {e}")
                else:
                    logger.warning("未找到符合条件的精选钱包")

                return result
            except Exception as e:
                logger.exception(f"刷新精选钱包异常: {e}")
                return None


    
    def _parse_wallet_data(self, wallet: HLWallet) -> Optional[Dict[str, Any]]:
        """解析钱包数据为标准格式"""
        try:
            # 安全地解析 stats_all，如果为空则尝试降级
            stats = None
            
            # 尝试 stats_all
            if wallet.stats_all:
                stats = json.loads(wallet.stats_all) if isinstance(wallet.stats_all, str) else wallet.stats_all
            
            # 降级到 stats_30d
            if not stats or not any(stats.values() if isinstance(stats, dict) else []):
                if wallet.stats_30d:
                    stats = json.loads(wallet.stats_30d) if isinstance(wallet.stats_30d, str) else wallet.stats_30d
            
            # 降级到 stats_7d
            if not stats or not any(stats.values() if isinstance(stats, dict) else []):
                if wallet.stats_7d:
                    stats = json.loads(wallet.stats_7d) if isinstance(wallet.stats_7d, str) else wallet.stats_7d
            
            # 降级到 stats_24h
            if not stats or not any(stats.values() if isinstance(stats, dict) else []):
                if wallet.stats_24h:
                    stats = json.loads(wallet.stats_24h) if isinstance(wallet.stats_24h, str) else wallet.stats_24h
            
            # 如果所有 stats 都为空，返回 None
            if not stats or not isinstance(stats, dict):
                logger.warning(f"钱包 {wallet.address} 没有可用的统计数据")
                return None
            
            return {
                'wallet': wallet,
                'stats': stats,
                'roi': float(stats.get('roi', 0) or 0),
                'win_rate': float(stats.get('winRate', 0) or stats.get('win_rate', 0) or 0),
                'total_trades': int(stats.get('totalTrades', 0) or stats.get('total_complete_trade_count', 0) or 0),
                'last_trade': int(stats.get('lastTradeTime', 0) or stats.get('last_trade_time', 0) or 0)
            }
        except Exception as e:
            logger.exception(f"解析钱包数据失败: {e}")
            return None

    def _format_smart_wallet(self, wallet_data: Dict, is_fallback: bool = False) -> Dict[str, Any]:
        """格式化精选钱包返回数据"""
        wallet = wallet_data['wallet']
        stats = wallet_data.get('stats') or {}
        
        # 获取数据，提供默认值
        roi = wallet_data.get('roi', 0) or 0
        win_rate = wallet_data.get('win_rate', 0) or 0
        total_pnl = float(stats.get('pnl', 0) or stats.get('total_realized_pnl', 0) or 0)
        
        return {
            "address": wallet.address,
            "displayAddress": wallet.display_address or f"{wallet.address[:6]}...{wallet.address[-4:]}",
            "roi": round(roi * 100, 2),
            "totalPnl": round(total_pnl, 2),
            "winRate": round(win_rate * 100, 2) if win_rate <= 1 else round(win_rate, 2)  # 转换为百分比
        }

    async def get_featured_wallet(self, wallet_address: str) -> Optional[Dict[str, Any]]:
        """获取指定地址的精选钱包数据"""

        cache_key = f"wallet:featured:{wallet_address.lower()}"
        cache_ttl = 5 * 60  # 5分钟缓存
        
        try:
            # 尝试从 Redis 读取
            cached_data = await redis_client.get(cache_key)
            if cached_data and isinstance(cached_data, dict):
                logger.debug(f"从 Redis 读取精选钱包数据: {wallet_address}")
                return cached_data
            
            # 从数据库查询钱包
            result = await self.db.execute(
                select(HLWallet).where(HLWallet.address == wallet_address.lower())
            )
            wallet = result.scalar_one_or_none()

            if not wallet:
                logger.warning(f"未找到钱包地址: {wallet_address}")
                return None

            wallet_data = self._parse_wallet_data(wallet)
            if not wallet_data:
                return None

            # 格式化返回数据
            featured_wallet = self._format_smart_wallet(wallet_data, is_fallback=False)
            
            # 写入 Redis 缓存
            await redis_client.setex(cache_key, cache_ttl, featured_wallet)            
            return featured_wallet

        except Exception as e:
            logger.exception(f"获取精选钱包失败: {e}")
            return None

    async def get_featured_wallet_address(self) -> str:
        """获取精选钱包地址"""

        redis_key = "config:featured_wallet_address"
        default_address = "0x8bae3527e5a33fa0cf184f37bc112d071463ab6d"
        
        try:
            # 尝试从 Redis 读取
            cached_address = await redis_client.get(redis_key)
            if cached_address and isinstance(cached_address, str):
                logger.debug(f"从 Redis 读取精选钱包地址: {cached_address}")
                return cached_address
            
            # Redis 未命中，从数据库读取
            from app.models.models import SystemConfig
            result = await self.db.execute(
                select(SystemConfig).where(SystemConfig.config_key == "featured_wallet_address")
            )
            config = result.scalar_one_or_none()

            wallet_address = config.config_value if config else default_address
            
            # 写入 Redis 缓存（永久缓存）
            await redis_client.set(redis_key, wallet_address)
            logger.info(f"从数据库读取精选钱包地址并缓存到 Redis: {wallet_address}")
            
            return wallet_address
            
        except Exception as e:
            logger.exception(f"获取精选钱包地址失败: {e}")
            # 发生异常时返回默认地址
            return default_address

    async def set_featured_wallet_address(self, wallet_address: str) -> None:
        """设置精选钱包地址"""

        redis_key = "config:featured_wallet_address"
        
        try:
            # 获取旧的钱包地址
            old_address = await self.get_featured_wallet_address()
            
            # 更新数据库
            from app.models.models import SystemConfig
            result = await self.db.execute(
                select(SystemConfig).where(SystemConfig.config_key == "featured_wallet_address")
            )
            config = result.scalar_one_or_none()

            if config:
                config.config_value = wallet_address
            else:
                config = SystemConfig(
                    config_key="featured_wallet_address",
                    config_value=wallet_address
                )
                self.db.add(config)

            await self.db.commit()
            
            await redis_client.set(redis_key, wallet_address)
            
            if old_address and old_address != wallet_address:
                old_cache_key = f"wallet:featured:{old_address.lower()}"
                await redis_client.delete(old_cache_key)
            
        except Exception as e:
            self.db.rollback()
            logger.exception(f"设置精选钱包地址失败: {e}")
            raise



    async def get_wallet_detail_v2(self, address: str) -> Optional[Dict[str, Any]]:
        """获取钱包详情 V2 版本 - RESTful 风格接口使用"""
        # 使用大小写不敏感查询
        result = await self.db.execute(
            select(HLWallet).where(func.lower(HLWallet.address) == address.lower())
        )
        wallet = result.scalar_one_or_none()

        if not wallet:
            return None

        # 解析各周期 stats - 如果 stats_all 为空，从 stats_7d 获取
        stats_24h = self._parse_json(wallet.stats_24h) if wallet.stats_24h else {}
        stats_7d = self._parse_json(wallet.stats_7d) if wallet.stats_7d else {}
        stats_30d = self._parse_json(wallet.stats_30d) if wallet.stats_30d else {}
        stats_all = self._parse_json(wallet.stats_all) if wallet.stats_all else {}

        # 如果 stats_all 为空，使用 stats_7d 或 stats_30d 的数据
        if not stats_all:
            stats_all = stats_7d or stats_30d or {}

        # 解析 chartData 用于计算最大回撤
        chart_data = self._get_chart_with_fallback(wallet.perp_pnl_history_all, wallet.pnl_history_all)

        # 获取标签
        tags_en = stats_all.get('hyperx_tags') or stats_all.get('tags', []) if stats_all else []
        tags = translate_tags(tags_en) if tags_en else []

        # 提取多周期盈亏
        def get_pnl(stats_dict: Dict, new_key: str, old_key: str = None) -> Optional[float]:
            if not isinstance(stats_dict, dict):
                return None
            val = stats_dict.get(new_key)
            if val is None and old_key:
                val = stats_dict.get(old_key)
            return float(val) if val is not None else None

        pnl_7d = get_pnl(stats_7d, 'pnl', 'total_realized_pnl')
        pnl_30d = get_pnl(stats_30d, 'pnl', 'total_realized_pnl')
        pnl_all = get_pnl(stats_all, 'pnl', 'total_realized_pnl')
        pnl_24h = get_pnl(stats_24h, 'pnl', 'total_realized_pnl')

        # 提取多周期 ROI
        roi_7d = float(stats_7d.get('roi') or 0) if stats_7d else 0
        roi_30d = float(stats_30d.get('roi') or 0) if stats_30d else 0
        roi_90d = float(stats_all.get('roi') or 0) if stats_all else 0
        roi_24h = float(stats_24h.get('roi') or 0) if stats_24h else 0

        # 获取各周期 chartData 用于计算胜率
        chart_data_7d = self._get_chart_with_fallback(wallet.perp_pnl_history_7d, wallet.pnl_history_7d)
        chart_data_30d = self._get_chart_with_fallback(wallet.perp_pnl_history_30d, wallet.pnl_history_30d)
        chart_data_90d = self._get_chart_with_fallback(wallet.perp_pnl_history_all, wallet.pnl_history_all)
        chart_data_24h = self._get_chart_with_fallback(wallet.perp_pnl_history_24h, wallet.pnl_history_24h)

        # 从 chartData 计算胜率
        win_rate_7d = self._calculate_win_rate_from_chart(chart_data_7d)
        win_rate_30d = self._calculate_win_rate_from_chart(chart_data_30d)
        win_rate_90d = self._calculate_win_rate_from_chart(chart_data_90d)
        win_rate_24h = self._calculate_win_rate_from_chart(chart_data_24h)

        # 计算 24h 最大回撤
        max_dd_24h, _, _ = self._calculate_max_drawdown(chart_data_24h) if chart_data_24h else (None, None, None)

        # 计算最大回撤和区间
        max_dd, max_dd_amount_range_pnl, max_dd_range = self._calculate_max_drawdown(chart_data)

        # 计算最大回撤百分比（基于账户价值）
        max_dd_percent = None
        max_dd_amount_range = None
        account_value_chart = self._get_account_value_chart(wallet)
        if account_value_chart:
            max_dd_percent, max_dd_amount_range = self._calculate_max_drawdown_percent(account_value_chart)

        # maxDrawdownRange 固定为最近30天区间
        end_date = datetime.now()
        start_date = end_date - timedelta(days=30)
        max_dd_range = f"{start_date.strftime('%Y-%m-%d')} ~ {end_date.strftime('%Y-%m-%d')}"

        # 提取基础统计
        total_trades = int(stats_all.get('totalTrades') or stats_all.get('total_complete_trade_count') or 0)
        win_rate = self._convert_win_rate(get_pnl(stats_all, 'winRate', 'win_rate'), total_trades)
        roi = float(stats_all.get('roi') or 0) if stats_all else 0
        positions_count = self._get_positions_coin_count(stats_all)

        # 获取最后交易时间 - 从多个周期中获取
        last_trade_time = (
            stats_all.get('last_trade_time') or stats_all.get('lastTradeTime') or
            stats_7d.get('last_trade_time') or stats_7d.get('lastTradeTime') or
            stats_30d.get('last_trade_time') or stats_30d.get('lastTradeTime')
        )
        # 优先从 Redis 获取 last_action_coin 和 last_action_time
        redis_last_action = None
        try:
            redis_key = f"hl_wallet:last_action:{wallet.address.lower()}"
            redis_last_action = await redis_client.get(redis_key)
        except Exception as e:
            logger.warning(f"获取 Redis last_action 失败: {e}")

        last_action_coin_detail = None
        last_action_time = None

        if redis_last_action and isinstance(redis_last_action, dict):
            # Redis 有数据，优先使用
            last_action_coin_detail = redis_last_action.get("last_action_coin")
            redis_time = redis_last_action.get("last_action_time")
            if redis_time:
                try:
                    last_action_time = datetime.fromtimestamp(int(redis_time) / 1000).isoformat()
                except (ValueError, TypeError):
                    last_action_time = str(redis_time)
        elif last_trade_time:
            # Redis 没有数据，回退到 stats API
            try:
                ts = int(last_trade_time)
                last_action_time = datetime.fromtimestamp(ts / 1000).isoformat()
            except (ValueError, TypeError):
                last_action_time = str(last_trade_time)

        return {
            "address": wallet.address,
            "displayAddress": wallet.display_address or f"{wallet.address[:6]}...{wallet.address[-4:]}",
            "category": wallet.category.value if hasattr(wallet.category, 'value') else wallet.category,
            "tags": tags,
            # ==================== 列表已有字段 ====================
            "totalPnl": get_pnl(stats_all, 'pnl', 'total_realized_pnl'),
            "longPnl": get_pnl(stats_all, 'longPnl', 'total_long_realized_pnl'),
            "shortPnl": get_pnl(stats_all, 'shortPnl', 'total_short_realized_pnl'),
            "roi": roi,
            "accountValue": self._get_account_value_from_stats(stats_all),
            "leverage": self._get_avg_leverage_from_stats(stats_all),
            "historicalAvgLeverage": self._get_avg_leverage_from_stats(stats_all),
            # 胜率
            "winRate": win_rate,
            "longWinRate": self._convert_win_rate(get_pnl(stats_all, 'longWinRate', 'long_win_rate')),
            "shortWinRate": self._convert_win_rate(get_pnl(stats_all, 'shortWinRate', 'short_win_rate')),
            "totalTrades": total_trades,
            "longTrades": int(stats_all.get('longTrades') or 0),
            "shortTrades": int(stats_all.get('shortTrades') or 0),
            "longWins": int(stats_all.get('longWins') or stats_all.get('profitable_long_count') or 0),
            "shortWins": int(stats_all.get('shortWins') or stats_all.get('profitable_short_count') or 0),
            "profitableTrades": int(stats_all.get('longWins', 0)) + int(stats_all.get('shortWins', 0)),
            # 账户相关
            "marginUsed": self._get_margin_used_from_stats(stats_all),
            "marginRatio": self._get_margin_ratio_from_stats(stats_all),
            "withdrawable": self._get_withdrawable_from_stats(stats_all),
            "volumeCapitalRatio": self._get_volume_capital_ratio_from_stats(stats_all),
            "totalFee": get_pnl(stats_all, 'totalFee', 'total_fee'),
            # 持仓相关
            "positionsDetail": self._get_positions_from_stats(stats_all, stats_7d, stats_30d),
            "positions": positions_count,
            "positionsCoinCount": positions_count,
            "closedPositions": self._get_closed_positions_from_stats(stats_all),
            # 图表数据 - chartData 用盈亏曲线，roiChart 用账户价值曲线
            "chartData": self._get_chart_with_fallback(wallet.perp_pnl_history_all, wallet.pnl_history_all),
            "chartData24h": self._get_chart_with_fallback(wallet.perp_pnl_history_24h, wallet.pnl_history_24h),
            "chartData7d": self._get_chart_with_fallback(wallet.perp_pnl_history_7d, wallet.pnl_history_7d),
            "chartData30d": self._get_chart_with_fallback(wallet.perp_pnl_history_30d, wallet.pnl_history_30d),
            # roiChart 应该用账户价值图表（与 kol.py 一致）
            "roiChart24h": self._get_chart_with_fallback(wallet.perp_account_value_history_24h, wallet.account_value_history_24h),
            "roiChart7d": self._get_chart_with_fallback(wallet.perp_account_value_history_7d, wallet.account_value_history_7d),
            "roiChart30d": self._get_chart_with_fallback(wallet.perp_account_value_history_30d, wallet.account_value_history_30d),
            "roiChartAll": self._get_chart_with_fallback(wallet.perp_account_value_history_all, wallet.account_value_history_all),
            # ==================== 补齐 POST 接口的所有图表字段 ====================
            "pnlHistoryAll": self._parse_json(wallet.pnl_history_all) or [],
            "pnlHistory24h": self._parse_json(wallet.pnl_history_24h) or [],
            "pnlHistory7d": self._parse_json(wallet.pnl_history_7d) or [],
            "pnlHistory30d": self._parse_json(wallet.pnl_history_30d) or [],
            "perpPnlHistoryAll": self._parse_json(wallet.perp_pnl_history_all) or [],
            "perpPnlHistory24h": self._parse_json(wallet.perp_pnl_history_24h) or [],
            "perpPnlHistory7d": self._parse_json(wallet.perp_pnl_history_7d) or [],
            "perpPnlHistory30d": self._parse_json(wallet.perp_pnl_history_30d) or [],
            "accountValueHistoryAll": self._parse_json(wallet.account_value_history_all) or [],
            "accountValueHistory24h": self._parse_json(wallet.account_value_history_24h) or [],
            "accountValueHistory7d": self._parse_json(wallet.account_value_history_7d) or [],
            "accountValueHistory30d": self._parse_json(wallet.account_value_history_30d) or [],
            "perpAccountValueHistoryAll": self._parse_json(wallet.perp_account_value_history_all) or [],
            "perpAccountValueHistory24h": self._parse_json(wallet.perp_account_value_history_24h) or [],
            "perpAccountValueHistory7d": self._parse_json(wallet.perp_account_value_history_7d) or [],
            "perpAccountValueHistory30d": self._parse_json(wallet.perp_account_value_history_30d) or [],
            "historyPerformance": self._format_history_performance(wallet.history_performance),
            # 其他
            "vlmAll": wallet.vlm_all or 0,
            "perpVlmAll": wallet.perp_vlm_all or 0,
            "lastSyncAt": wallet.last_sync_at.isoformat() if wallet.last_sync_at else None,
            # ==================== V2 新增字段 ====================
            "pnl7d": pnl_7d,
            "pnl30d": pnl_30d,
            "pnlAll": pnl_all,
            "lastActionTime": last_action_time,
            "lastAction": self._analyze_last_action(stats_all, stats_7d, stats_30d),
            "lastActionCoin": last_action_coin_detail or wallet.last_action_coin or '',
            "preference": self._get_preference(stats_all),
            "maxDrawdown": max_dd,
            "maxDrawdownPercent": max_dd_percent,
            "maxDrawdownRange": max_dd_range,
            "maxDrawdownAmountRange": max_dd_amount_range,
            # ==================== 统一 Binance 格式字段 ====================
            "nickname": wallet.display_address or f"{wallet.address[:6]}...{wallet.address[-4:]}",
            "aum": self._get_account_value_from_stats(stats_all),
            "pnl": get_pnl(stats_all, 'pnl', 'total_realized_pnl'),
            "win_rate": win_rate,
            # 多周期数据
            "roi_data": {"24h": roi_24h, "7d": roi_7d, "30d": roi_30d, "90d": roi_90d},
            "pnl_data": {"24h": pnl_24h, "7d": pnl_7d, "30d": pnl_30d, "90d": pnl_all},
            "mdd_data": {"24h": max_dd_24h, "7d": max_dd, "30d": max_dd, "90d": max_dd},
            "win_rate_data": {"24h": win_rate_24h, "7d": win_rate_7d, "30d": win_rate_30d, "90d": win_rate_90d},
            # 扩展字段
            "followers": None,
            "max_copy": None,
            "copier_pnl": None,
            "api_key_tag": None,
            "badge_name": None,
            "badge_copier_count": None,
            "portfolio_type": "hyperliquid",
            "sharp_ratio": None,
        }
