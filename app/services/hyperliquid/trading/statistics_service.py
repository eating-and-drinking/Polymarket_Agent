"""统计服务模块负责跟单配置的统计数据聚合和查询"""
from typing import Dict, Optional, List, Union
from datetime import datetime, timezone, timedelta
from sqlalchemy.orm import Session
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func

try:
    from app.utils.logger import setup_logger
    logger = setup_logger(__name__)
except ImportError:
    import logging
    logger = logging.getLogger(__name__)

from app.models.hyperliquid_models import HLCopyConfig, HLCopyPosition


class StatisticsService:
    """统计服务"""

    @staticmethod
    async def update_config_stats(
        config: HLCopyConfig,
        position: HLCopyPosition,
        db: Union[Session, AsyncSession]
    ) -> None:
        """仓位关闭后更新配置统计"""
        if position.status != 'closed':
            logger.warning(f"仓位 {position.id} 未关闭，跳过统计更新")
            return

        realized_pnl = float(position.realized_pnl or 0)
        total_fee = float(position.total_fee or 0)

        # 净盈亏 = 已实现盈亏 - 手续费
        net_pnl = realized_pnl - total_fee

        # 更新总交易数（仓位数）
        config.total_copied_trades = (config.total_copied_trades or 0) + 1

        # 更新胜负统计（使用净盈亏）
        if net_pnl > 0:
            config.winning_trades = (config.winning_trades or 0) + 1
            # 更新最大盈利
            if net_pnl > (config.max_profit or 0):
                config.max_profit = net_pnl
        elif net_pnl < 0:
            config.losing_trades = (config.losing_trades or 0) + 1
            # 更新最大亏损（存储为负数）
            if net_pnl < (config.max_loss or 0):
                config.max_loss = net_pnl

        # 更新总盈亏（使用净盈亏）
        config.total_pnl = (config.total_pnl or 0) + net_pnl

        if isinstance(db, AsyncSession):
            await db.flush()
        else:
            db.flush()

        logger.info(
            f"配置 {config.id} 统计更新: "
            f"winning={config.winning_trades}, losing={config.losing_trades}, "
            f"total_pnl={config.total_pnl:.2f}, net_pnl={net_pnl:.2f}"
        )

    @staticmethod
    async def update_trade_stats(
        config: HLCopyConfig,
        success: bool,
        db: Union[Session, AsyncSession]
    ) -> None:
        """交易执行后更新统计"""
        if success:
            config.successful_trades = (config.successful_trades or 0) + 1
        else:
            config.failed_trades = (config.failed_trades or 0) + 1

        if isinstance(db, AsyncSession):
            await db.flush()
        else:
            db.flush()

    @staticmethod
    def get_stats_by_period(
        config_id: int,
        period: str,
        db: Session
    ) -> Dict:
        """获取指定时间段的统计数据 - 使用数据库聚合"""
        # 计算时间范围
        now = datetime.now(timezone.utc)
        start_time = None

        if period == '24h':
            start_time = now - timedelta(hours=24)
        elif period == '7d':
            start_time = now - timedelta(days=7)
        elif period == '30d':
            start_time = now - timedelta(days=30)

        # 构建查询
        query = db.query(
            HLCopyPosition.realized_pnl,
            HLCopyPosition.total_fee,
            HLCopyPosition.total_volume
        ).filter(
            HLCopyPosition.config_id == config_id,
            HLCopyPosition.status == 'closed'
        )

        if start_time:
            query = query.filter(HLCopyPosition.closed_at >= start_time)

        positions = query.all()

        # 计算统计数据
        total_pnl = 0.0
        total_volume = 0.0
        winning_trades = 0
        losing_trades = 0
        max_profit = 0.0
        max_loss = 0.0

        for pos in positions:
            realized_pnl = float(pos.realized_pnl or 0)
            total_fee = float(pos.total_fee or 0)
            volume = float(pos.total_volume or 0)

            # 净盈亏 = 已实现盈亏 - 手续费
            net_pnl = realized_pnl - total_fee

            total_pnl += net_pnl
            total_volume += volume

            if net_pnl > 0:
                winning_trades += 1
                if net_pnl > max_profit:
                    max_profit = net_pnl
            elif net_pnl < 0:
                losing_trades += 1
                if net_pnl < max_loss:
                    max_loss = net_pnl

        total_trades = winning_trades + losing_trades
        win_rate = StatisticsService.calculate_win_rate(winning_trades, losing_trades)
        avg_pnl = total_pnl / total_trades if total_trades > 0 else 0.0

        return {
            'total_pnl': round(total_pnl, 2),
            'win_rate': round(win_rate, 2),
            'total_trades': total_trades,
            'winning_trades': winning_trades,
            'losing_trades': losing_trades,
            'avg_pnl': round(avg_pnl, 2),
            'max_profit': round(max_profit, 2),
            'max_loss': round(max_loss, 2),
            'total_volume': round(total_volume, 2),
            'period': period
        }

    @staticmethod
    def calculate_win_rate(winning: int, losing: int) -> float:
        """计算胜率 """
        total = winning + losing
        if total <= 0:
            return 0.0

        return (winning / total) * 100

    @staticmethod
    def get_all_period_stats(
        config_id: int,
        db: Session
    ) -> Dict[str, Dict]:
        """获取所有时间周期的统计数据"""
        periods = ['24h', '7d', '30d', 'all']
        result = {}

        for period in periods:
            result[period] = StatisticsService.get_stats_by_period(config_id, period, db)

        return result

    @staticmethod
    def recalculate_config_stats(
        config: HLCopyConfig,
        db: Session
    ) -> None:
        """从仓位记录重新计算配置统计"""
        positions = db.query(HLCopyPosition).filter(
            HLCopyPosition.config_id == config.id,
            HLCopyPosition.status == 'closed'
        ).all()

        # 重置统计
        total_trades = 0
        winning_trades = 0
        losing_trades = 0
        total_pnl = 0.0
        max_profit = 0.0
        max_loss = 0.0

        for pos in positions:
            realized_pnl = float(pos.realized_pnl or 0)
            total_fee = float(pos.total_fee or 0)

            # 净盈亏 = 已实现盈亏 - 手续费
            net_pnl = realized_pnl - total_fee

            total_trades += 1
            total_pnl += net_pnl

            if net_pnl > 0:
                winning_trades += 1
                if net_pnl > max_profit:
                    max_profit = net_pnl
            elif net_pnl < 0:
                losing_trades += 1
                if net_pnl < max_loss:
                    max_loss = net_pnl

        # 更新配置
        config.total_copied_trades = total_trades
        config.winning_trades = winning_trades
        config.losing_trades = losing_trades
        config.total_pnl = total_pnl
        config.max_profit = max_profit
        config.max_loss = max_loss

        db.flush()

        logger.info(
            f"配置 {config.id} 统计重新计算完成: "
            f"total={total_trades}, winning={winning_trades}, losing={losing_trades}, "
            f"total_pnl={total_pnl:.2f}"
        )
