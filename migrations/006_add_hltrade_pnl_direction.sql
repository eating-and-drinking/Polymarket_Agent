-- 005_add_hltrade_pnl_direction.sql
-- 为 hl_trades 表添加平仓盈亏和方向字段，用于统计接口

-- 添加 closed_pnl 字段（平仓盈亏，只有平仓交易有值）
ALTER TABLE hl_trades ADD COLUMN IF NOT EXISTS closed_pnl NUMERIC(20, 8);
COMMENT ON COLUMN hl_trades.closed_pnl IS '平仓盈亏，只有平仓交易有值，开仓交易为 NULL';

-- 添加 direction 字段（交易方向）
ALTER TABLE hl_trades ADD COLUMN IF NOT EXISTS direction VARCHAR(16);
COMMENT ON COLUMN hl_trades.direction IS '交易方向: Open Long / Close Long / Open Short / Close Short';

-- 添加索引优化 closed_pnl 查询
CREATE INDEX IF NOT EXISTS ix_hl_trades_closed_pnl ON hl_trades (closed_pnl);

-- =====================================================
-- 补建 hl_orders / hl_trades / hl_transfers（兼容老库缺表场景）
-- =====================================================

CREATE TABLE IF NOT EXISTS hl_orders (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL,
    wallet_address VARCHAR(64) NOT NULL,
    order_id VARCHAR(64) NOT NULL UNIQUE,
    symbol VARCHAR(16) NOT NULL,
    side VARCHAR(4) NOT NULL,
    order_type VARCHAR(16) NOT NULL,
    size NUMERIC(20, 8) NOT NULL,
    price NUMERIC(20, 8),
    reduce_only BOOLEAN DEFAULT FALSE,
    leverage INTEGER DEFAULT 10,
    filled_size NUMERIC(20, 8) DEFAULT 0,
    average_price NUMERIC(20, 8),
    tp_price NUMERIC(20, 8),
    sl_price NUMERIC(20, 8),
    tp_order_id VARCHAR(64),
    sl_order_id VARCHAR(64),
    status VARCHAR(16) NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE
);
CREATE INDEX IF NOT EXISTS ix_hl_orders_user_id ON hl_orders(user_id);
CREATE INDEX IF NOT EXISTS ix_hl_orders_wallet_address ON hl_orders(wallet_address);
CREATE INDEX IF NOT EXISTS ix_hl_orders_order_id ON hl_orders(order_id);
CREATE INDEX IF NOT EXISTS ix_hl_orders_symbol ON hl_orders(symbol);
CREATE INDEX IF NOT EXISTS ix_hl_orders_status ON hl_orders(status);
CREATE INDEX IF NOT EXISTS ix_hl_orders_user_wallet ON hl_orders(user_id, wallet_address);
CREATE INDEX IF NOT EXISTS ix_hl_orders_symbol_status ON hl_orders(symbol, status);

CREATE TABLE IF NOT EXISTS hl_trades (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL,
    wallet_address VARCHAR(64) NOT NULL,
    trade_id VARCHAR(64) NOT NULL UNIQUE,
    order_id VARCHAR(64) NOT NULL,
    symbol VARCHAR(16) NOT NULL,
    side VARCHAR(4) NOT NULL,
    size NUMERIC(20, 8) NOT NULL,
    price NUMERIC(20, 8) NOT NULL,
    fee NUMERIC(20, 8) DEFAULT 0,
    tx_hash VARCHAR(66),
    closed_pnl NUMERIC(20, 8),
    direction VARCHAR(16),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_hl_trades_user_id ON hl_trades(user_id);
CREATE INDEX IF NOT EXISTS ix_hl_trades_trade_id ON hl_trades(trade_id);
CREATE INDEX IF NOT EXISTS ix_hl_trades_order_id ON hl_trades(order_id);
CREATE INDEX IF NOT EXISTS ix_hl_trades_user_wallet ON hl_trades(user_id, wallet_address);
CREATE INDEX IF NOT EXISTS ix_hl_trades_closed_pnl ON hl_trades(closed_pnl);

CREATE TABLE IF NOT EXISTS hl_transfers (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL,
    wallet_address VARCHAR(64) NOT NULL,
    transfer_id VARCHAR(64) NOT NULL UNIQUE,
    direction VARCHAR(16) NOT NULL,
    amount NUMERIC(20, 8) NOT NULL,
    status VARCHAR(16) NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_hl_transfers_user_id ON hl_transfers(user_id);
CREATE INDEX IF NOT EXISTS ix_hl_transfers_wallet_address ON hl_transfers(wallet_address);
CREATE INDEX IF NOT EXISTS ix_hl_transfers_transfer_id ON hl_transfers(transfer_id);
CREATE INDEX IF NOT EXISTS ix_hl_transfers_user_wallet ON hl_transfers(user_id, wallet_address);
