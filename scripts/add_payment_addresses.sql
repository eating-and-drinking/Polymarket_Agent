-- 添加会员收款钱包地址到 hl_premium_config 表

INSERT INTO hl_premium_config (name, payment_address, payment_platform, weight, is_active, created_at, updated_at) VALUES
('钱包1', '0xAE84aB33aE8E460B4393c6dEb28266DE4Ec995fe', 'binance', 1, true, NOW(), NOW()),
('钱包2', '0xc6356dBF5BD533BD41B944A7029B5900E9cD40BE', 'binance', 1, true, NOW(), NOW()),
('钱包3', '0xA1beaC8c9A7Ceff50B64644BdDD252EA25344E01', 'binance', 1, true, NOW(), NOW()),
('钱包4', '0x2d3790CA867de4c6ed203c2435e97d9e546794eC', 'binance', 1, true, NOW(), NOW()),
('钱包5', '0x5F4BC746cD91bcB89b9C55bA4376B57E4d7442F7', 'binance', 1, true, NOW(), NOW());

-- 验证插入结果
SELECT * FROM hl_premium_config;
