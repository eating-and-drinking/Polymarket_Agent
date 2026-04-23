-- =====================================================
-- 003_init_data.sql
-- 初始化数据（幂等，可重复执行）
-- =====================================================


-- =====================================================
-- 会员套餐数据
-- =====================================================
TRUNCATE TABLE hl_membership_features CASCADE;
TRUNCATE TABLE hl_premium_plans CASCADE;

INSERT INTO hl_premium_plans (id, plan_type, level_key, name, description, price_usdt, duration_days, max_position_size, is_default, payment_duration_minutes, is_active, sort_order, created_at, updated_at) VALUES
(1, 'free',     'free',     '免费', '永久免费使用',                    0.0,   0,  3000.0,  true,  30, true, 0, NOW(), NOW()),
(2, 'standard', 'standard', '标准', '$29/月，开仓上限 3000 USDT',      29.0,  30, 3000.0,  false, 30, true, 1, NOW(), NOW()),
(3, 'advanced', 'advanced', '高级', '$168/月，开仓上限 20000 USDT',    168.0, 30, 20000.0, false, 30, true, 2, NOW(), NOW()),
(4, 'custom',   'custom',   '定制', '高净值客户专属定制',               0.0,   30, NULL,    false, 30, true, 3, NOW(), NOW());


-- =====================================================
-- 会员功能权限数据
-- =====================================================
INSERT INTO hl_membership_features (level_key, feature_key, has_access, time_limit_days, created_at, updated_at) VALUES
-- 免费版
('free',     'market_browse', true,  NULL, NOW(), NOW()),
('free',     'hl_copy',       true,  NULL, NOW(), NOW()),
('free',     'kol_copy',      false, NULL, NOW(), NOW()),
('free',     'ai_copy',       false, NULL, NOW(), NOW()),
('free',     'whale_query',   true,  NULL, NOW(), NOW()),
('free',     'sr_query',      true,  NULL, NOW(), NOW()),
-- 标准版
('standard', 'market_browse', true,  NULL, NOW(), NOW()),
('standard', 'hl_copy',       true,  NULL, NOW(), NOW()),
('standard', 'kol_copy',      true,  NULL, NOW(), NOW()),
('standard', 'ai_copy',       true,  NULL, NOW(), NOW()),
('standard', 'whale_query',   true,  NULL, NOW(), NOW()),
('standard', 'sr_query',      true,  NULL, NOW(), NOW()),
-- 高级版
('advanced', 'market_browse', true,  NULL, NOW(), NOW()),
('advanced', 'hl_copy',       true,  NULL, NOW(), NOW()),
('advanced', 'kol_copy',      true,  NULL, NOW(), NOW()),
('advanced', 'ai_copy',       true,  NULL, NOW(), NOW()),
('advanced', 'whale_query',   true,  NULL, NOW(), NOW()),
('advanced', 'sr_query',      true,  NULL, NOW(), NOW()),
-- 定制版
('custom',   'market_browse',    true, NULL, NOW(), NOW()),
('custom',   'hl_copy',          true, NULL, NOW(), NOW()),
('custom',   'kol_copy',         true, NULL, NOW(), NOW()),
('custom',   'ai_copy',          true, NULL, NOW(), NOW()),
('custom',   'whale_query',      true, NULL, NOW(), NOW()),
('custom',   'sr_query',         true, NULL, NOW(), NOW()),
('custom',   'custom_manager',   true, NULL, NOW(), NOW()),
('custom',   'custom_api',       true, NULL, NOW(), NOW()),
('custom',   'custom_training',  true, NULL, NOW(), NOW());


-- =====================================================
-- 默认热门自选交易对
-- =====================================================
INSERT INTO system_config (config_key, config_value, description, config_type)
VALUES (
    'default_futures_symbols',
    '["BTCUSDT","ETHUSDT","SOLUSDT","XRPUSDT","ADAUSDT","DOGEUSDT","DOTUSDT","LINKUSDT"]',
    '默认热门合约交易对',
    'json'
)
ON CONFLICT (config_key) DO UPDATE SET
    config_value = EXCLUDED.config_value,
    description  = EXCLUDED.description,
    config_type  = EXCLUDED.config_type,
    updated_at   = NOW();

INSERT INTO system_config (config_key, config_value, description, config_type)
VALUES (
    'default_spot_symbols',
    '["BTCUSDT","ETHUSDT","SOLUSDT","XRPUSDT","BNBUSDT","ADAUSDT","DOGEUSDT","LINKUSDT"]',
    '默认热门现货交易对',
    'json'
)
ON CONFLICT (config_key) DO UPDATE SET
    config_value = EXCLUDED.config_value,
    description  = EXCLUDED.description,
    config_type  = EXCLUDED.config_type,
    updated_at   = NOW();
