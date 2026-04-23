-- 007_wallet_transfer_logs.sql
-- 记录资金钱包外部转账，并支持每日 sponsor 配额统计

CREATE TABLE IF NOT EXISTS hl_wallet_transfer_logs (
    id SERIAL PRIMARY KEY,
    wallet_id INTEGER NOT NULL REFERENCES hl_user_wallets(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES hl_users(id) ON DELETE CASCADE,
    wallet_address VARCHAR(100) NOT NULL,
    destination_address VARCHAR(100) NOT NULL,
    asset VARCHAR(20) NOT NULL,
    amount DECIMAL(30, 18) NOT NULL,
    sponsored BOOLEAN NOT NULL DEFAULT FALSE,
    status VARCHAR(20) NOT NULL DEFAULT 'submitted',
    tx_hash VARCHAR(100),
    privy_transaction_id VARCHAR(100),
    user_operation_hash VARCHAR(100),
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_hl_wallet_transfer_logs_wallet_address
    ON hl_wallet_transfer_logs(wallet_address);

CREATE INDEX IF NOT EXISTS idx_hl_wallet_transfer_logs_destination_address
    ON hl_wallet_transfer_logs(destination_address);

CREATE INDEX IF NOT EXISTS idx_hl_wallet_transfer_logs_user_created
    ON hl_wallet_transfer_logs(user_id, created_at);

CREATE INDEX IF NOT EXISTS idx_hl_wallet_transfer_logs_user_sponsored_created
    ON hl_wallet_transfer_logs(user_id, sponsored, created_at);

CREATE INDEX IF NOT EXISTS idx_hl_wallet_transfer_logs_wallet_created
    ON hl_wallet_transfer_logs(wallet_id, created_at);
