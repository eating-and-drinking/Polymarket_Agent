-- =====================================================
-- 001_core_tables.sql
-- 核心建表脚本（幂等，可重复执行）
-- =====================================================


-- =====================================================
-- 邮箱验证码表
-- =====================================================
CREATE TABLE IF NOT EXISTS email_verification_codes (
    id SERIAL PRIMARY KEY,
    email VARCHAR(100) NOT NULL,
    code VARCHAR(6) NOT NULL,
    code_type VARCHAR(20) NOT NULL DEFAULT 'register',
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    used_at TIMESTAMP WITH TIME ZONE,
    is_used VARCHAR(10) DEFAULT 'false',
    ip_address VARCHAR(50),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_email_verification_codes_email ON email_verification_codes(email);
CREATE INDEX IF NOT EXISTS idx_email_verification_codes_code_type ON email_verification_codes(code_type);


-- =====================================================
-- 密码重置 Token 表
-- =====================================================
CREATE TABLE IF NOT EXISTS password_reset_tokens (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES hl_users(id) ON DELETE CASCADE,
    token VARCHAR(64) NOT NULL UNIQUE,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    used_at TIMESTAMP WITH TIME ZONE,
    is_used VARCHAR(10) DEFAULT 'false',
    ip_address VARCHAR(50),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_password_reset_tokens_user_id ON password_reset_tokens(user_id);
CREATE INDEX IF NOT EXISTS idx_password_reset_tokens_token ON password_reset_tokens(token);


-- =====================================================
-- 邀请功能：用户扩展信息表
-- =====================================================
CREATE TABLE IF NOT EXISTS hl_user_profiles (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL UNIQUE,
    invite_code VARCHAR(10) UNIQUE,
    balance_usdt DECIMAL(20, 8) DEFAULT 0,
    total_commission DECIMAL(20, 8) DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_user_profile_user_id ON hl_user_profiles(user_id);
CREATE INDEX IF NOT EXISTS idx_user_profile_invite_code ON hl_user_profiles(invite_code);


-- =====================================================
-- 邀请功能：邀请关系表
-- =====================================================
CREATE TABLE IF NOT EXISTS hl_user_invites (
    id SERIAL PRIMARY KEY,
    inviter_id INTEGER NOT NULL,
    invited_id INTEGER NOT NULL,
    invite_code VARCHAR(10) NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX IF NOT EXISTS uix_invite_one_per_user ON hl_user_invites(invited_id);
CREATE INDEX IF NOT EXISTS idx_invite_inviter_id ON hl_user_invites(inviter_id);


-- =====================================================
-- 邀请功能：提成记录表
-- =====================================================
CREATE TABLE IF NOT EXISTS hl_invite_commissions (
    id SERIAL PRIMARY KEY,
    inviter_id INTEGER NOT NULL,
    invited_id INTEGER NOT NULL,
    order_id INTEGER NOT NULL,
    order_amount DECIMAL(20, 8) NOT NULL,
    commission_amount DECIMAL(20, 8) NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_commission_inviter_id ON hl_invite_commissions(inviter_id);
CREATE INDEX IF NOT EXISTS idx_commission_invited_id ON hl_invite_commissions(invited_id);


-- =====================================================
-- 邀请功能：邀请配置表
-- =====================================================
CREATE TABLE IF NOT EXISTS hl_invite_config (
    id SERIAL PRIMARY KEY,
    commission_rate DECIMAL(5, 2) NOT NULL DEFAULT 10.00,
    is_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    min_withdraw_amount DECIMAL(20, 8) NOT NULL DEFAULT 10,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
INSERT INTO hl_invite_config (commission_rate, is_enabled, min_withdraw_amount)
SELECT 10.00, TRUE, 10.00
WHERE NOT EXISTS (SELECT 1 FROM hl_invite_config LIMIT 1);


-- =====================================================
-- KOL 申请审核表
-- =====================================================
CREATE TABLE IF NOT EXISTS kol_applications (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    platform VARCHAR(20) NOT NULL,
    remark TEXT,
    status VARCHAR(20) DEFAULT 'pending',
    reviewed_by INTEGER,
    reviewed_at TIMESTAMP WITH TIME ZONE,
    review_remark TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE
);
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'uix_kol_user_platform') THEN
        ALTER TABLE kol_applications ADD CONSTRAINT uix_kol_user_platform UNIQUE (user_id, platform);
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS idx_kol_applications_user_id ON kol_applications(user_id);
CREATE INDEX IF NOT EXISTS idx_kol_applications_platform ON kol_applications(platform);


-- =====================================================
-- KOL 收藏表
-- =====================================================
CREATE TABLE IF NOT EXISTS kol_favorites (
    id SERIAL PRIMARY KEY,
    hl_user_id INTEGER NOT NULL REFERENCES hl_users(id) ON DELETE CASCADE,
    kol_id VARCHAR(100) NOT NULL,
    kol_platform VARCHAR(20) NOT NULL,
    kol_name VARCHAR(100),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_kol_favorites_hl_user_id ON kol_favorites(hl_user_id);
CREATE INDEX IF NOT EXISTS idx_kol_favorites_kol_id ON kol_favorites(kol_id);
CREATE INDEX IF NOT EXISTS idx_kol_favorites_platform ON kol_favorites(kol_platform);
CREATE UNIQUE INDEX IF NOT EXISTS uix_kol_favorite_user_kol_platform ON kol_favorites(hl_user_id, kol_id, kol_platform);


-- =====================================================
-- 用户自选交易对表（最终版：关联 hl_users）
-- =====================================================
DROP TABLE IF EXISTS user_favorites CASCADE;
CREATE TABLE IF NOT EXISTS user_favorites (
    id SERIAL PRIMARY KEY,
    hl_user_id INTEGER NOT NULL REFERENCES hl_users(id) ON DELETE CASCADE,
    symbol_type VARCHAR(20) NOT NULL,
    symbols TEXT NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE
);
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'uix_user_favorites_hl_user_type') THEN
        ALTER TABLE user_favorites ADD CONSTRAINT uix_user_favorites_hl_user_type UNIQUE (hl_user_id, symbol_type);
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS idx_user_favorites_hl_user_id ON user_favorites(hl_user_id);
CREATE INDEX IF NOT EXISTS idx_user_favorites_symbol_type ON user_favorites(symbol_type);


-- =====================================================
-- 币安 KOL 账户表
-- =====================================================
CREATE TABLE IF NOT EXISTS binance_kol_accounts (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    name VARCHAR(100) NOT NULL,
    api_key VARCHAR(255) NOT NULL,
    api_secret VARCHAR(255),
    is_testnet BOOLEAN DEFAULT FALSE,
    is_active BOOLEAN DEFAULT TRUE,
    monitor_status VARCHAR(20) DEFAULT 'stopped',
    last_event_time TIMESTAMP WITH TIME ZONE,
    error_message TEXT,
    consecutive_errors INTEGER DEFAULT 0,
    max_retry_count INTEGER DEFAULT 10,
    last_error_at TIMESTAMP WITH TIME ZONE,
    last_error_type VARCHAR(50),
    last_error_count INTEGER DEFAULT 0,
    kol_account_id VARCHAR(50),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE
);
ALTER TABLE binance_kol_accounts ADD COLUMN IF NOT EXISTS api_secret VARCHAR(255);
ALTER TABLE binance_kol_accounts ADD COLUMN IF NOT EXISTS kol_account_id VARCHAR(50);
CREATE INDEX IF NOT EXISTS idx_binance_kol_accounts_user_id ON binance_kol_accounts(user_id);
CREATE INDEX IF NOT EXISTS ix_binance_kol_accounts_kol_account_id ON binance_kol_accounts(kol_account_id);


-- =====================================================
-- Gate KOL 账户表
-- =====================================================
CREATE TABLE IF NOT EXISTS gate_kol_accounts (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    name VARCHAR(100) NOT NULL,
    api_key VARCHAR(255) NOT NULL,
    api_secret VARCHAR(255) NOT NULL,
    is_testnet BOOLEAN DEFAULT FALSE,
    is_active BOOLEAN DEFAULT TRUE,
    monitor_status VARCHAR(20) DEFAULT 'stopped',
    last_event_time TIMESTAMP WITH TIME ZONE,
    error_message TEXT,
    consecutive_errors INTEGER DEFAULT 0,
    max_retry_count INTEGER DEFAULT 10,
    last_error_at TIMESTAMP WITH TIME ZONE,
    last_error_type VARCHAR(50),
    last_error_count INTEGER DEFAULT 0,
    kol_account_id VARCHAR(50),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE
);
CREATE INDEX IF NOT EXISTS idx_gate_kol_accounts_user_id ON gate_kol_accounts(user_id);
CREATE INDEX IF NOT EXISTS ix_gate_kol_accounts_kol_account_id ON gate_kol_accounts(kol_account_id);


-- =====================================================
-- 统一 KOL 小号账户表
-- =====================================================
CREATE TABLE IF NOT EXISTS kol_accounts (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL DEFAULT 0 REFERENCES users(id),
    platform VARCHAR(20) NOT NULL,
    name VARCHAR(100) NOT NULL,
    api_key VARCHAR(255) NOT NULL,
    api_secret VARCHAR(255) NOT NULL,
    is_testnet BOOLEAN DEFAULT FALSE,
    is_active BOOLEAN DEFAULT TRUE,
    monitor_status VARCHAR(20) DEFAULT 'stopped',
    bind_portfolio_id VARCHAR(50),
    platform_config JSONB DEFAULT '{}',
    last_event_time TIMESTAMP WITH TIME ZONE,
    error_message TEXT,
    consecutive_errors INTEGER DEFAULT 0,
    max_retry_count INTEGER DEFAULT 10,
    last_error_at TIMESTAMP WITH TIME ZONE,
    last_error_type VARCHAR(50),
    last_error_count INTEGER DEFAULT 0,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE,
    CONSTRAINT uk_platform_user_name UNIQUE (platform, user_id, name)
);
CREATE INDEX IF NOT EXISTS idx_kol_accounts_platform ON kol_accounts(platform);
CREATE INDEX IF NOT EXISTS idx_kol_accounts_bind_portfolio ON kol_accounts(bind_portfolio_id);
CREATE INDEX IF NOT EXISTS idx_kol_accounts_is_active ON kol_accounts(is_active);
CREATE INDEX IF NOT EXISTS idx_kol_accounts_user_id ON kol_accounts(user_id);


-- =====================================================
-- 账户风控配置表
-- =====================================================
CREATE TABLE IF NOT EXISTS account_risk_configs (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES hl_users(id),
    sub_account_id INTEGER,
    initial_balance FLOAT,
    total_take_profit FLOAT,
    total_stop_loss FLOAT,
    stop_follow_on_sl BOOLEAN DEFAULT TRUE,
    is_risk_paused BOOLEAN DEFAULT FALSE,
    last_triggered_at TIMESTAMP WITH TIME ZONE,
    allowed_tokens JSON DEFAULT '[]',
    blocked_tokens JSON DEFAULT '[]',
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE
);
CREATE INDEX IF NOT EXISTS idx_risk_config_user_id ON account_risk_configs(user_id);


-- =====================================================
-- 风控触发历史表
-- =====================================================
CREATE TABLE IF NOT EXISTS risk_trigger_history (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES hl_users(id),
    trigger_type VARCHAR(20) NOT NULL,
    pnl_percent FLOAT,
    balance_before FLOAT,
    balance_after FLOAT,
    triggered_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    positions_closed JSONB
);
CREATE INDEX IF NOT EXISTS idx_risk_trigger_user_id ON risk_trigger_history(user_id);
CREATE INDEX IF NOT EXISTS idx_risk_trigger_triggered_at ON risk_trigger_history(triggered_at);


-- =====================================================
-- 币安 Portfolio 数据表
-- =====================================================
DROP TABLE IF EXISTS binance_portfolio_data CASCADE;
CREATE TABLE binance_portfolio_data (
    id SERIAL PRIMARY KEY,
    portfolio_id VARCHAR(100) NOT NULL UNIQUE,
    nickname VARCHAR(100),
    avatar_url VARCHAR(500),
    intro TEXT,
    aum DOUBLE PRECISION,
    followers INTEGER,
    max_copy INTEGER,
    api_key_tag VARCHAR(50),
    badge_name VARCHAR(50),
    badge_copier_count INTEGER,
    portfolio_type VARCHAR(20),
    chart_items JSONB,
    roi_data JSONB,
    pnl_data JSONB,
    mdd_data JSONB,
    copier_pnl_data JSONB,
    win_rate_data JSONB,
    detail_raw JSONB,
    roi_charts JSONB,
    pnl_charts JSONB,
    coin_performance JSONB,
    performance JSONB,
    position_history JSONB,
    order_history JSONB,
    transfer_history JSONB,
    copy_traders JSONB,
    total_copy_count INTEGER,
    start_time TIMESTAMP WITH TIME ZONE,
    sharp_ratio DOUBLE PRECISION,
    margin_balance DOUBLE PRECISION,
    profit_sharing_rate DOUBLE PRECISION,
    rebate_fee DOUBLE PRECISION,
    favorite_count INTEGER,
    close_lead_count INTEGER,
    min_follow_amount DOUBLE PRECISION,
    is_active BOOLEAN DEFAULT TRUE,
    last_scraped_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE
);
CREATE INDEX IF NOT EXISTS idx_binance_portfolio_id ON binance_portfolio_data(portfolio_id);
CREATE INDEX IF NOT EXISTS idx_binance_kols_active ON binance_portfolio_data(is_active);


-- =====================================================
-- Coinift 操作日志表
-- =====================================================
CREATE TABLE IF NOT EXISTS coinift_operation_logs (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL DEFAULT 0,
    operation_type VARCHAR(50) NOT NULL,
    coin_symbol VARCHAR(20) NOT NULL,
    request_params JSONB,
    result_status VARCHAR(20) NOT NULL,
    result_message TEXT,
    result_data JSONB,
    ip_address VARCHAR(50),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_coinift_logs_user_id ON coinift_operation_logs(user_id);
CREATE INDEX IF NOT EXISTS idx_coinift_logs_operation_type ON coinift_operation_logs(operation_type);
CREATE INDEX IF NOT EXISTS idx_coinift_logs_user_type ON coinift_operation_logs(user_id, operation_type);
CREATE INDEX IF NOT EXISTS idx_coinift_logs_created ON coinift_operation_logs(created_at DESC);


-- =====================================================
-- 会员功能权限表
-- =====================================================
CREATE TABLE IF NOT EXISTS hl_membership_features (
    id SERIAL PRIMARY KEY,
    level_key VARCHAR(20) NOT NULL,
    feature_key VARCHAR(50) NOT NULL,
    has_access BOOLEAN DEFAULT TRUE,
    time_limit_days INTEGER,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(level_key, feature_key)
);


-- =====================================================
-- Gate Portfolio 数据表
-- =====================================================
CREATE TABLE IF NOT EXISTS gate_portfolio_data (
    id SERIAL PRIMARY KEY,
    portfolio_id VARCHAR(100) NOT NULL UNIQUE,
    nickname VARCHAR(100),
    avatar_url VARCHAR(500),
    intro TEXT,
    aum DOUBLE PRECISION,
    followers INTEGER,
    max_copy INTEGER,
    api_key_tag VARCHAR(50),
    badge_name VARCHAR(50),
    badge_copier_count INTEGER,
    portfolio_type VARCHAR(20),
    chart_items JSONB,
    roi_data JSONB,
    pnl_data JSONB,
    mdd_data JSONB,
    copier_pnl_data JSONB,
    win_rate_data JSONB,
    detail_raw JSONB,
    roi_charts JSONB,
    pnl_charts JSONB,
    coin_performance JSONB,
    performance JSONB,
    position_history JSONB,
    order_history JSONB,
    transfer_history JSONB,
    copy_traders JSONB,
    total_copy_count INTEGER,
    start_time TIMESTAMP WITH TIME ZONE,
    sharp_ratio DOUBLE PRECISION,
    trade_num INTEGER,
    win_num INTEGER,
    loss_num INTEGER,
    max_drawdown DOUBLE PRECISION,
    profit_sharing_rate DOUBLE PRECISION,
    duration_days INTEGER,
    min_follow_amount DOUBLE PRECISION,
    max_follow_amount DOUBLE PRECISION,
    status VARCHAR(20),
    level INTEGER,
    is_active BOOLEAN DEFAULT TRUE,
    last_scraped_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE
);
CREATE INDEX IF NOT EXISTS idx_gate_portfolio_id ON gate_portfolio_data(portfolio_id);
CREATE INDEX IF NOT EXISTS idx_gate_kols_active ON gate_portfolio_data(is_active);
