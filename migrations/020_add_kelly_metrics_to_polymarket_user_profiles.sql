-- =====================================================
-- 020_add_kelly_metrics_to_polymarket_user_profiles.sql
-- Kelly smart + leaderboard derived metrics persisted onto polymarket_user_profiles
-- =====================================================

ALTER TABLE polymarket_user_profiles
    ADD COLUMN IF NOT EXISTS kelly_smart_score_1d DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS kelly_smart_score_7d DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS kelly_smart_score_30d DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS kelly_total_pnl_1d DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS kelly_total_pnl_7d DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS kelly_total_pnl_30d DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS kelly_win_rate_1d DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS kelly_win_rate_7d DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS kelly_win_rate_30d DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS kelly_avg_trade_volume_1d DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS kelly_avg_trade_volume_7d DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS kelly_avg_trade_volume_30d DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS kelly_markets_traded_1d INTEGER,
    ADD COLUMN IF NOT EXISTS kelly_markets_traded_7d INTEGER,
    ADD COLUMN IF NOT EXISTS kelly_markets_traded_30d INTEGER,
    ADD COLUMN IF NOT EXISTS kelly_total_positions_1d INTEGER,
    ADD COLUMN IF NOT EXISTS kelly_total_positions_7d INTEGER,
    ADD COLUMN IF NOT EXISTS kelly_total_positions_30d INTEGER,
    ADD COLUMN IF NOT EXISTS kelly_active_positions_1d INTEGER,
    ADD COLUMN IF NOT EXISTS kelly_active_positions_7d INTEGER,
    ADD COLUMN IF NOT EXISTS kelly_active_positions_30d INTEGER,
    ADD COLUMN IF NOT EXISTS kelly_volume_1d DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS kelly_volume_7d DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS kelly_volume_30d DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS kelly_rank_1d INTEGER,
    ADD COLUMN IF NOT EXISTS kelly_rank_7d INTEGER,
    ADD COLUMN IF NOT EXISTS kelly_rank_30d INTEGER,
    ADD COLUMN IF NOT EXISTS kelly_top_sectors_1d JSONB,
    ADD COLUMN IF NOT EXISTS kelly_top_sectors_7d JSONB,
    ADD COLUMN IF NOT EXISTS kelly_top_sectors_30d JSONB,
    ADD COLUMN IF NOT EXISTS kelly_roi_30d DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS kelly_pnl_30d DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS kelly_risk_level VARCHAR(16),
    ADD COLUMN IF NOT EXISTS kelly_metrics_updated_at TIMESTAMP WITH TIME ZONE;

COMMENT ON COLUMN polymarket_user_profiles.kelly_smart_score_1d IS 'Kelly 1日聪明分';
COMMENT ON COLUMN polymarket_user_profiles.kelly_smart_score_7d IS 'Kelly 7日聪明分';
COMMENT ON COLUMN polymarket_user_profiles.kelly_smart_score_30d IS 'Kelly 30日聪明分';

COMMENT ON COLUMN polymarket_user_profiles.kelly_total_pnl_1d IS 'Kelly 1日总收益';
COMMENT ON COLUMN polymarket_user_profiles.kelly_total_pnl_7d IS 'Kelly 7日总收益';
COMMENT ON COLUMN polymarket_user_profiles.kelly_total_pnl_30d IS 'Kelly 30日总收益';

COMMENT ON COLUMN polymarket_user_profiles.kelly_win_rate_1d IS 'Kelly 1日胜率';
COMMENT ON COLUMN polymarket_user_profiles.kelly_win_rate_7d IS 'Kelly 7日胜率';
COMMENT ON COLUMN polymarket_user_profiles.kelly_win_rate_30d IS 'Kelly 30日胜率';

COMMENT ON COLUMN polymarket_user_profiles.kelly_avg_trade_volume_1d IS 'Kelly 1日平均成交额';
COMMENT ON COLUMN polymarket_user_profiles.kelly_avg_trade_volume_7d IS 'Kelly 7日平均成交额';
COMMENT ON COLUMN polymarket_user_profiles.kelly_avg_trade_volume_30d IS 'Kelly 30日平均成交额';

COMMENT ON COLUMN polymarket_user_profiles.kelly_markets_traded_1d IS 'Kelly 1日交易市场数';
COMMENT ON COLUMN polymarket_user_profiles.kelly_markets_traded_7d IS 'Kelly 7日交易市场数';
COMMENT ON COLUMN polymarket_user_profiles.kelly_markets_traded_30d IS 'Kelly 30日交易市场数';

COMMENT ON COLUMN polymarket_user_profiles.kelly_total_positions_1d IS 'Kelly 1日历史总持仓事件数';
COMMENT ON COLUMN polymarket_user_profiles.kelly_total_positions_7d IS 'Kelly 7日历史总持仓事件数';
COMMENT ON COLUMN polymarket_user_profiles.kelly_total_positions_30d IS 'Kelly 30日历史总持仓事件数';

COMMENT ON COLUMN polymarket_user_profiles.kelly_active_positions_1d IS 'Kelly 1日当前活跃持仓事件数';
COMMENT ON COLUMN polymarket_user_profiles.kelly_active_positions_7d IS 'Kelly 7日当前活跃持仓事件数';
COMMENT ON COLUMN polymarket_user_profiles.kelly_active_positions_30d IS 'Kelly 30日当前活跃持仓事件数';

COMMENT ON COLUMN polymarket_user_profiles.kelly_volume_1d IS 'Kelly 1日成交量';
COMMENT ON COLUMN polymarket_user_profiles.kelly_volume_7d IS 'Kelly 7日成交量';
COMMENT ON COLUMN polymarket_user_profiles.kelly_volume_30d IS 'Kelly 30日成交量';

COMMENT ON COLUMN polymarket_user_profiles.kelly_rank_1d IS 'Kelly 1日排行榜名次';
COMMENT ON COLUMN polymarket_user_profiles.kelly_rank_7d IS 'Kelly 7日排行榜名次';
COMMENT ON COLUMN polymarket_user_profiles.kelly_rank_30d IS 'Kelly 30日排行榜名次';

COMMENT ON COLUMN polymarket_user_profiles.kelly_top_sectors_1d IS 'Kelly 1日主要赛道列表（JSON）';
COMMENT ON COLUMN polymarket_user_profiles.kelly_top_sectors_7d IS 'Kelly 7日主要赛道列表（JSON）';
COMMENT ON COLUMN polymarket_user_profiles.kelly_top_sectors_30d IS 'Kelly 30日主要赛道列表（JSON）';

COMMENT ON COLUMN polymarket_user_profiles.kelly_roi_30d IS 'Kelly 30日ROI';
COMMENT ON COLUMN polymarket_user_profiles.kelly_pnl_30d IS 'Kelly 30日PnL';
COMMENT ON COLUMN polymarket_user_profiles.kelly_risk_level IS 'Kelly 风险等级';
COMMENT ON COLUMN polymarket_user_profiles.kelly_metrics_updated_at IS 'Kelly 派生指标最近更新时间';

CREATE INDEX IF NOT EXISTS idx_polymarket_user_profiles_kelly_metrics_updated_at
    ON polymarket_user_profiles (kelly_metrics_updated_at DESC);
