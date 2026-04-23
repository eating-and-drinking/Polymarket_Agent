-- =====================================================
-- 005_funding_trades.sql
-- 资金钱包链上操作记录表 hl_funding_trades
-- =====================================================

-- =====================================================
-- 资金钱包链上操作记录表
-- =====================================================
CREATE TABLE IF NOT EXISTS hl_funding_trades (
    id SERIAL PRIMARY KEY,
    wallet_id INTEGER NOT NULL REFERENCES hl_user_wallets(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES hl_users(id) ON DELETE CASCADE,
    wallet_address VARCHAR(100) NOT NULL,

    -- 操作类型: bridge_usdc / set_referrer / approve_agent / approve_builder_fee / withdraw
    action_type VARCHAR(30) NOT NULL,

    -- 金额信息（部分操作无金额）
    amount VARCHAR(50),
    destination VARCHAR(100),

    -- 链上标识
    tx_hash VARCHAR(100) UNIQUE,
    nonce VARCHAR(100),

    -- 状态
    status VARCHAR(20) NOT NULL DEFAULT 'confirmed',

    -- 完整响应（保存原始 receipt，便于排查）
    raw_payload JSONB,

    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_hl_funding_trades_wallet_id ON hl_funding_trades(wallet_id);
CREATE INDEX IF NOT EXISTS idx_hl_funding_trades_user_id ON hl_funding_trades(user_id);
CREATE INDEX IF NOT EXISTS idx_hl_funding_trades_wallet_address ON hl_funding_trades(wallet_address);
CREATE INDEX IF NOT EXISTS idx_hl_funding_trades_action_type ON hl_funding_trades(action_type);
CREATE INDEX IF NOT EXISTS idx_hl_funding_trades_created_at ON hl_funding_trades(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_hl_funding_trades_tx_hash ON hl_funding_trades(tx_hash);
