-- 004_expand_demo_balance.sql
-- 扩大 hl_users.demo_balance 字段精度从 Numeric(20,8) 到 Numeric(28,8)
-- 以支持更大的交易金额

-- 修改 demo_balance 字段精度
ALTER TABLE hl_users ALTER COLUMN demo_balance TYPE NUMERIC(28, 8);

-- 确保默认值正确
ALTER TABLE hl_users ALTER COLUMN demo_balance SET DEFAULT 10000.00;

-- 验证修改
SELECT column_name, data_type, numeric_precision, numeric_scale
FROM information_schema.columns
WHERE table_name = 'hl_users' AND column_name = 'demo_balance';
