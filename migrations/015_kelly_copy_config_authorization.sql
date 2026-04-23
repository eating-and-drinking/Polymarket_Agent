ALTER TABLE kelly_copy_configs
    ADD COLUMN IF NOT EXISTS authorization_period_days INTEGER NOT NULL DEFAULT 30,
    ADD COLUMN IF NOT EXISTS auto_renew_authorization BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS remind_before_authorization_expire BOOLEAN NOT NULL DEFAULT TRUE;
