-- =====================================================
-- 002_alter_tables.sql
-- 字段变更、枚举扩展、索引优化（幂等，可重复执行）
-- =====================================================


-- =====================================================
-- hl_users 表扩展字段
-- =====================================================
ALTER TABLE hl_users ADD COLUMN IF NOT EXISTS avatar_url VARCHAR(500);
ALTER TABLE hl_users ADD COLUMN IF NOT EXISTS nickname VARCHAR(50);
ALTER TABLE hl_users ADD COLUMN IF NOT EXISTS bio VARCHAR(500);
ALTER TABLE hl_users ADD COLUMN IF NOT EXISTS preferences JSONB;
ALTER TABLE hl_users ADD COLUMN IF NOT EXISTS social_links JSON DEFAULT '{}';
ALTER TABLE hl_users ADD COLUMN IF NOT EXISTS trc20_wallet VARCHAR(50);
ALTER TABLE hl_users ADD COLUMN IF NOT EXISTS wallet_bound_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE hl_users ADD COLUMN IF NOT EXISTS membership_level VARCHAR(20) DEFAULT 'free';
ALTER TABLE hl_users ADD COLUMN IF NOT EXISTS membership_started_at TIMESTAMP WITH TIME ZONE;
CREATE INDEX IF NOT EXISTS idx_hl_users_trc20_wallet ON hl_users(trc20_wallet);


-- =====================================================
-- hl_premium_plans 表扩展字段
-- =====================================================
ALTER TABLE hl_premium_plans ADD COLUMN IF NOT EXISTS level_key VARCHAR(20) UNIQUE;
ALTER TABLE hl_premium_plans ADD COLUMN IF NOT EXISTS max_position_size FLOAT;
ALTER TABLE hl_premium_plans ADD COLUMN IF NOT EXISTS is_default BOOLEAN DEFAULT FALSE;


-- =====================================================
-- trading_accounts 表扩展字段
-- =====================================================
ALTER TABLE trading_accounts ADD COLUMN IF NOT EXISTS bound_user_id INTEGER REFERENCES users(id);
CREATE INDEX IF NOT EXISTS idx_trading_accounts_bound_user_id ON trading_accounts(bound_user_id);


-- =====================================================
-- hl_copy_configs 索引
-- =====================================================
CREATE INDEX IF NOT EXISTS idx_hl_copy_configs_user_id ON hl_copy_configs(user_id);
CREATE INDEX IF NOT EXISTS idx_hl_copy_configs_wallet_id ON hl_copy_configs(wallet_id);


-- =====================================================
-- hl_copy_configs 表：最终字段状态
-- 注：binance_symbol/binance_kol_account_id/gate_symbol/gate_kol_account_id/symbol 已废弃删除
-- =====================================================
ALTER TABLE hl_copy_configs ADD COLUMN IF NOT EXISTS source_platform VARCHAR(20) DEFAULT 'hyperliquid';
ALTER TABLE hl_copy_configs ADD COLUMN IF NOT EXISTS kol_account_id INTEGER;
ALTER TABLE hl_copy_configs ADD COLUMN IF NOT EXISTS kol_id VARCHAR(50);
-- 删除废弃字段
ALTER TABLE hl_copy_configs DROP COLUMN IF EXISTS binance_kol_account_id;
ALTER TABLE hl_copy_configs DROP COLUMN IF EXISTS binance_symbol;
ALTER TABLE hl_copy_configs DROP COLUMN IF EXISTS gate_kol_account_id;
ALTER TABLE hl_copy_configs DROP COLUMN IF EXISTS gate_symbol;
ALTER TABLE hl_copy_configs DROP COLUMN IF EXISTS symbol;


-- =====================================================
-- hl_premium_orders 表扩展字段
-- =====================================================
ALTER TABLE hl_premium_orders ADD COLUMN IF NOT EXISTS address_locked BOOLEAN DEFAULT TRUE;
CREATE INDEX IF NOT EXISTS idx_hl_premium_orders_address_locked ON hl_premium_orders(address_locked);
CREATE INDEX IF NOT EXISTS idx_hl_premium_orders_status_locked ON hl_premium_orders(status, address_locked);


-- =====================================================
-- hl_wallets 表扩展字段
-- =====================================================
ALTER TABLE hl_wallets ADD COLUMN IF NOT EXISTS last_action_coin VARCHAR(50) DEFAULT '';


-- =====================================================
-- account_risk_configs 表扩展字段（若表已存在但缺少字段）
-- =====================================================
ALTER TABLE account_risk_configs ADD COLUMN IF NOT EXISTS allowed_tokens JSON DEFAULT '[]';
ALTER TABLE account_risk_configs ADD COLUMN IF NOT EXISTS blocked_tokens JSON DEFAULT '[]';


-- =====================================================
-- binance_portfolio_data 表扩展字段（若表已存在但缺少字段）
-- =====================================================
ALTER TABLE binance_portfolio_data ADD COLUMN IF NOT EXISTS total_copy_count INTEGER;
ALTER TABLE binance_portfolio_data ADD COLUMN IF NOT EXISTS start_time TIMESTAMP WITH TIME ZONE;
ALTER TABLE binance_portfolio_data ADD COLUMN IF NOT EXISTS sharp_ratio DOUBLE PRECISION;
ALTER TABLE binance_portfolio_data ADD COLUMN IF NOT EXISTS margin_balance DOUBLE PRECISION;
ALTER TABLE binance_portfolio_data ADD COLUMN IF NOT EXISTS profit_sharing_rate DOUBLE PRECISION;
ALTER TABLE binance_portfolio_data ADD COLUMN IF NOT EXISTS rebate_fee DOUBLE PRECISION;
ALTER TABLE binance_portfolio_data ADD COLUMN IF NOT EXISTS favorite_count INTEGER;
ALTER TABLE binance_portfolio_data ADD COLUMN IF NOT EXISTS close_lead_count INTEGER;
ALTER TABLE binance_portfolio_data ADD COLUMN IF NOT EXISTS min_follow_amount DOUBLE PRECISION;


-- =====================================================
-- gate_portfolio_data 表扩展字段
-- =====================================================
ALTER TABLE gate_portfolio_data ADD COLUMN IF NOT EXISTS total_copy_count INTEGER;
ALTER TABLE gate_portfolio_data ADD COLUMN IF NOT EXISTS start_time TIMESTAMP WITH TIME ZONE;
ALTER TABLE gate_portfolio_data ADD COLUMN IF NOT EXISTS sharp_ratio DOUBLE PRECISION;
ALTER TABLE gate_portfolio_data ADD COLUMN IF NOT EXISTS trade_num INTEGER;
ALTER TABLE gate_portfolio_data ADD COLUMN IF NOT EXISTS win_num INTEGER;
ALTER TABLE gate_portfolio_data ADD COLUMN IF NOT EXISTS loss_num INTEGER;
ALTER TABLE gate_portfolio_data ADD COLUMN IF NOT EXISTS max_drawdown DOUBLE PRECISION;
ALTER TABLE gate_portfolio_data ADD COLUMN IF NOT EXISTS profit_sharing_rate DOUBLE PRECISION;
ALTER TABLE gate_portfolio_data ADD COLUMN IF NOT EXISTS duration_days INTEGER;
ALTER TABLE gate_portfolio_data ADD COLUMN IF NOT EXISTS min_follow_amount DOUBLE PRECISION;
ALTER TABLE gate_portfolio_data ADD COLUMN IF NOT EXISTS max_follow_amount DOUBLE PRECISION;
ALTER TABLE gate_portfolio_data ADD COLUMN IF NOT EXISTS status VARCHAR(20);
ALTER TABLE gate_portfolio_data ADD COLUMN IF NOT EXISTS level INTEGER;


-- =====================================================
-- kol_favorites 表：kol_id 字段类型修正为 varchar
-- =====================================================
ALTER TABLE kol_favorites ALTER COLUMN kol_id TYPE VARCHAR(100);


-- =====================================================
-- verifycodetype 枚举：不存在则创建，存在则补充缺失值
-- =====================================================
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'verifycodetype') THEN
        CREATE TYPE verifycodetype AS ENUM ('REGISTER', 'RESET_PASSWORD', 'CHANGE_EMAIL', 'CHANGE_PASSWORD', 'BIND_API_KEY', 'BIND_WALLET');
    ELSE
        IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'REGISTER' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'verifycodetype')) THEN
            ALTER TYPE verifycodetype ADD VALUE 'REGISTER';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'RESET_PASSWORD' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'verifycodetype')) THEN
            ALTER TYPE verifycodetype ADD VALUE 'RESET_PASSWORD';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'CHANGE_EMAIL' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'verifycodetype')) THEN
            ALTER TYPE verifycodetype ADD VALUE 'CHANGE_EMAIL';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'CHANGE_PASSWORD' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'verifycodetype')) THEN
            ALTER TYPE verifycodetype ADD VALUE 'CHANGE_PASSWORD';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'BIND_API_KEY' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'verifycodetype')) THEN
            ALTER TYPE verifycodetype ADD VALUE 'BIND_API_KEY';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'BIND_WALLET' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'verifycodetype')) THEN
            ALTER TYPE verifycodetype ADD VALUE 'BIND_WALLET';
        END IF;
    END IF;
END $$;


-- =====================================================
-- hl_wallets 查询性能索引
-- =====================================================
CREATE INDEX IF NOT EXISTS ix_hl_wallets_is_active ON hl_wallets(is_active);
CREATE INDEX IF NOT EXISTS idx_hl_wallets_is_active ON hl_wallets(is_active);

CREATE INDEX IF NOT EXISTS ix_hl_wallets_stats_30d_aum
    ON hl_wallets (((stats_30d::jsonb -> 'hyper_user_state' ->> 'margin_summary_account_value')::numeric));
CREATE INDEX IF NOT EXISTS ix_hl_wallets_stats_30d_cross_aum
    ON hl_wallets (((stats_30d::jsonb -> 'hyper_user_state' ->> 'cross_margin_summary_account_value')::numeric));
CREATE INDEX IF NOT EXISTS ix_hl_wallets_stats_30d_pnl
    ON hl_wallets (((stats_30d::jsonb ->> 'total_realized_pnl')::numeric));
CREATE INDEX IF NOT EXISTS ix_hl_wallets_stats_30d_roi
    ON hl_wallets (((stats_30d::jsonb ->> 'roi')::numeric));

CREATE INDEX IF NOT EXISTS ix_hl_wallets_stats_7d_aum
    ON hl_wallets (((stats_7d::jsonb -> 'hyper_user_state' ->> 'margin_summary_account_value')::numeric));
CREATE INDEX IF NOT EXISTS ix_hl_wallets_stats_7d_pnl
    ON hl_wallets (((stats_7d::jsonb ->> 'total_realized_pnl')::numeric));
CREATE INDEX IF NOT EXISTS ix_hl_wallets_stats_7d_roi
    ON hl_wallets (((stats_7d::jsonb ->> 'roi')::numeric));

CREATE INDEX IF NOT EXISTS ix_hl_wallets_stats_all_aum
    ON hl_wallets (((stats_all::jsonb -> 'hyper_user_state' ->> 'margin_summary_account_value')::numeric));
CREATE INDEX IF NOT EXISTS ix_hl_wallets_stats_all_pnl
    ON hl_wallets (((stats_all::jsonb ->> 'total_realized_pnl')::numeric));
CREATE INDEX IF NOT EXISTS ix_hl_wallets_stats_all_roi
    ON hl_wallets (((stats_all::jsonb ->> 'roi')::numeric));

CREATE INDEX IF NOT EXISTS idx_hl_wallets_active_roi_desc
    ON hl_wallets(is_active, ((stats_all->>'roi')::float) DESC)
    WHERE stats_all IS NOT NULL;

ANALYZE hl_wallets;

-- =====================================================
-- hl_wallets 历史战绩专用同步时间字段
-- 与 last_sync_at（列表爬虫更新）分离，避免时间语义混淆
-- =====================================================
ALTER TABLE hl_wallets ADD COLUMN IF NOT EXISTS history_synced_at TIMESTAMPTZ;
