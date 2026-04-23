-- =====================================================
-- 008_drop_password_auth_artifacts.sql
-- 下线旧邮箱/密码登录遗留的数据结构
-- =====================================================

-- 1) HL 用户改为允许仅使用 Privy 登录，无需占位密码
ALTER TABLE hl_users
    ALTER COLUMN hashed_password DROP NOT NULL;

-- 2) 清理旧验证码类型历史数据，避免残留已废弃身份流程记录
UPDATE email_verification_codes
SET code_type = UPPER(code_type)
WHERE LOWER(code_type) IN ('bind_api_key', 'bind_wallet');

DELETE FROM email_verification_codes
WHERE code_type NOT IN ('BIND_API_KEY', 'BIND_WALLET');

-- 3) 新写入不再依赖旧默认值
ALTER TABLE email_verification_codes
    ALTER COLUMN code_type DROP DEFAULT;

-- 4) 下线密码重置 Token 表
DROP TABLE IF EXISTS password_reset_tokens;
