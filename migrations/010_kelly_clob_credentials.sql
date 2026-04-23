-- =====================================================
-- 010_kelly_clob_credentials.sql
-- Persist Kelly account-scoped Polymarket CLOB credentials
-- =====================================================

ALTER TABLE kelly_polymarket_accounts
    ADD COLUMN IF NOT EXISTS clob_api_key TEXT,
    ADD COLUMN IF NOT EXISTS clob_api_secret TEXT,
    ADD COLUMN IF NOT EXISTS clob_api_passphrase TEXT,
    ADD COLUMN IF NOT EXISTS clob_api_derived_at TIMESTAMP WITH TIME ZONE,
    ADD COLUMN IF NOT EXISTS clob_api_last_verified_at TIMESTAMP WITH TIME ZONE;
