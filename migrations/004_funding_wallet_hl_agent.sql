-- =====================================================
-- 004_funding_wallet_hl_agent.sql
-- 资金钱包 / Session Signer / Hyperliquid Agent 激活链路
-- =====================================================

-- =====================================================
-- hl_users 扩展字段
-- =====================================================
ALTER TABLE hl_users ADD COLUMN IF NOT EXISTS privy_did VARCHAR(255);
ALTER TABLE hl_users ADD COLUMN IF NOT EXISTS auth_provider VARCHAR(20) DEFAULT 'privy';
ALTER TABLE hl_users ADD COLUMN IF NOT EXISTS last_privy_login_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE hl_users ADD COLUMN IF NOT EXISTS privy_user_payload JSONB;

CREATE UNIQUE INDEX IF NOT EXISTS uix_hl_users_privy_did
    ON hl_users(privy_did)
    WHERE privy_did IS NOT NULL;

-- =====================================================
-- 用户资金钱包表
-- =====================================================
CREATE TABLE IF NOT EXISTS hl_user_wallets (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES hl_users(id) ON DELETE CASCADE,
    wallet_address VARCHAR(100) NOT NULL,
    privy_wallet_id VARCHAR(100),
    chain_type VARCHAR(30) NOT NULL DEFAULT 'arbitrum',
    eth_balance DECIMAL(30, 18) DEFAULT 0,
    usdc_balance DECIMAL(20, 8) DEFAULT 0,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    agent_address VARCHAR(100),
    agent_private_key_encrypted TEXT,
    agent_valid_until TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE
);

-- 清理旧字段和索引（如果存在）
DROP INDEX IF EXISTS idx_hl_user_wallets_user_type;
DROP INDEX IF EXISTS idx_hl_user_wallets_user_main;
DROP INDEX IF EXISTS uix_hl_user_wallets_user_main;
DROP INDEX IF EXISTS uix_hl_user_wallets_user_default;
DROP INDEX IF EXISTS idx_hl_user_wallets_user_default;
DROP INDEX IF EXISTS idx_hl_user_wallets_balance;

ALTER TABLE hl_user_wallets DROP COLUMN IF EXISTS wallet_type;
ALTER TABLE hl_user_wallets DROP COLUMN IF EXISTS is_main;
ALTER TABLE hl_user_wallets DROP COLUMN IF EXISTS is_default;
ALTER TABLE hl_user_wallets DROP COLUMN IF EXISTS balance;

-- 新增余额字段（如果不存在）
ALTER TABLE hl_user_wallets ADD COLUMN IF NOT EXISTS eth_balance DECIMAL(30, 18) DEFAULT 0;
ALTER TABLE hl_user_wallets ADD COLUMN IF NOT EXISTS usdc_balance DECIMAL(20, 8) DEFAULT 0;
ALTER TABLE hl_user_wallets ADD COLUMN IF NOT EXISTS agent_valid_until TIMESTAMP WITH TIME ZONE;

CREATE UNIQUE INDEX IF NOT EXISTS uix_hl_user_wallets_wallet_address
    ON hl_user_wallets(wallet_address);

CREATE UNIQUE INDEX IF NOT EXISTS uix_hl_user_wallets_privy_wallet_id
    ON hl_user_wallets(privy_wallet_id)
    WHERE privy_wallet_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uix_hl_user_wallets_user_wallet
    ON hl_user_wallets(user_id, wallet_address);

CREATE INDEX IF NOT EXISTS idx_hl_user_wallets_eth_balance
    ON hl_user_wallets(eth_balance);

CREATE INDEX IF NOT EXISTS idx_hl_user_wallets_usdc_balance
    ON hl_user_wallets(usdc_balance);

CREATE INDEX IF NOT EXISTS idx_hl_user_wallets_agent_valid_until
    ON hl_user_wallets(agent_valid_until);

-- =====================================================
-- 钱包授权状态表
-- =====================================================
CREATE TABLE IF NOT EXISTS hl_wallet_auth_status (
    id SERIAL PRIMARY KEY,
    wallet_id INTEGER NOT NULL REFERENCES hl_user_wallets(id) ON DELETE CASCADE,
    wallet_address VARCHAR(100) NOT NULL,
    session_signer_authorized BOOLEAN NOT NULL DEFAULT FALSE,
    deposit_done BOOLEAN NOT NULL DEFAULT FALSE,
    referral_done BOOLEAN NOT NULL DEFAULT FALSE,
    agent_done BOOLEAN NOT NULL DEFAULT FALSE,
    builder_fee_done BOOLEAN NOT NULL DEFAULT FALSE,
    all_authorized BOOLEAN NOT NULL DEFAULT FALSE,
    activation_status VARCHAR(20) NOT NULL DEFAULT 'idle',
    error_step VARCHAR(50),
    error_message TEXT,
    last_job_id INTEGER,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE
);

CREATE UNIQUE INDEX IF NOT EXISTS uix_hl_wallet_auth_status_wallet_id
    ON hl_wallet_auth_status(wallet_id);

CREATE INDEX IF NOT EXISTS idx_hl_wallet_auth_status_address
    ON hl_wallet_auth_status(wallet_address);

CREATE INDEX IF NOT EXISTS idx_hl_wallet_auth_status_all_authorized
    ON hl_wallet_auth_status(all_authorized);

CREATE INDEX IF NOT EXISTS idx_hl_wallet_auth_status_activation_status
    ON hl_wallet_auth_status(activation_status);

ALTER TABLE hl_wallet_auth_status
    ADD COLUMN IF NOT EXISTS builder_fee_checked_at TIMESTAMP WITH TIME ZONE;

-- =====================================================
-- 钱包激活任务表
-- =====================================================
CREATE TABLE IF NOT EXISTS hl_wallet_activation_jobs (
    id SERIAL PRIMARY KEY,
    wallet_id INTEGER NOT NULL REFERENCES hl_user_wallets(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES hl_users(id) ON DELETE CASCADE,
    amount_usdc DECIMAL(20, 8),
    start_step VARCHAR(50),
    current_step VARCHAR(50),
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    deposit_tx_hash VARCHAR(100),
    referral_tx_hash VARCHAR(100),
    agent_tx_hash VARCHAR(100),
    builder_fee_tx_hash VARCHAR(100),
    error_code VARCHAR(50),
    error_message TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    started_at TIMESTAMP WITH TIME ZONE,
    finished_at TIMESTAMP WITH TIME ZONE
);

CREATE INDEX IF NOT EXISTS idx_hl_wallet_activation_jobs_wallet_status
    ON hl_wallet_activation_jobs(wallet_id, status);

CREATE INDEX IF NOT EXISTS idx_hl_wallet_activation_jobs_user_id
    ON hl_wallet_activation_jobs(user_id);

CREATE INDEX IF NOT EXISTS idx_hl_wallet_activation_jobs_status_id
    ON hl_wallet_activation_jobs(status, id);

CREATE UNIQUE INDEX IF NOT EXISTS uix_hl_wallet_activation_jobs_wallet_active
    ON hl_wallet_activation_jobs(wallet_id)
    WHERE status IN ('pending', 'running');

-- =====================================================
-- 钱包激活事件表
-- =====================================================
CREATE TABLE IF NOT EXISTS hl_wallet_activation_events (
    id SERIAL PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES hl_wallet_activation_jobs(id) ON DELETE CASCADE,
    step VARCHAR(50) NOT NULL,
    level VARCHAR(20) NOT NULL DEFAULT 'info',
    message TEXT NOT NULL,
    payload JSONB,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_hl_wallet_activation_events_job_id
    ON hl_wallet_activation_events(job_id);

CREATE INDEX IF NOT EXISTS idx_hl_wallet_activation_events_step
    ON hl_wallet_activation_events(step);

-- =====================================================
-- hl_copy_configs 扩展字段
-- =====================================================
ALTER TABLE hl_copy_configs ADD COLUMN IF NOT EXISTS funding_wallet_id INTEGER REFERENCES hl_user_wallets(id);
ALTER TABLE hl_copy_configs ADD COLUMN IF NOT EXISTS execution_mode VARCHAR(30) DEFAULT 'binance';
ALTER TABLE hl_copy_configs ADD COLUMN IF NOT EXISTS activation_required_snapshot BOOLEAN DEFAULT FALSE;
DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_name = 'hl_user_wallets' AND column_name = 'agent_public_key'
    ) AND NOT EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_name = 'hl_user_wallets' AND column_name = 'agent_address'
    ) THEN
        ALTER TABLE hl_user_wallets RENAME COLUMN agent_public_key TO agent_address;
    END IF;
END $$;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_name = 'hl_copy_configs' AND column_name = 'agent_public_key_snapshot'
    ) AND NOT EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_name = 'hl_copy_configs' AND column_name = 'agent_address_snapshot'
    ) THEN
        ALTER TABLE hl_copy_configs RENAME COLUMN agent_public_key_snapshot TO agent_address_snapshot;
    END IF;
END $$;

ALTER TABLE hl_copy_configs ADD COLUMN IF NOT EXISTS agent_address_snapshot VARCHAR(100);

-- execution_mode 只区分执行落在哪条链路:
-- 1. binance: 保留原有币安跟单执行逻辑
-- 2. hyperliquid_agent: 新增资金钱包 + Agent 执行逻辑
UPDATE hl_copy_configs
SET execution_mode = 'hyperliquid_agent'
WHERE funding_wallet_id IS NOT NULL;

UPDATE hl_copy_configs
SET execution_mode = 'binance'
WHERE execution_mode IS NULL;

UPDATE hl_copy_configs
SET activation_required_snapshot = TRUE
WHERE funding_wallet_id IS NOT NULL;

UPDATE hl_copy_configs
SET activation_required_snapshot = FALSE
WHERE funding_wallet_id IS NULL;

ALTER TABLE hl_copy_configs ALTER COLUMN execution_mode SET DEFAULT 'binance';
ALTER TABLE hl_copy_configs ALTER COLUMN activation_required_snapshot SET DEFAULT FALSE;

CREATE INDEX IF NOT EXISTS idx_hl_copy_configs_funding_wallet_id
    ON hl_copy_configs(funding_wallet_id);

CREATE INDEX IF NOT EXISTS idx_hl_copy_configs_agent_reconcile
    ON hl_copy_configs(status, execution_mode, activation_required_snapshot, funding_wallet_id);
