# Privy + Polymarket 验证脚本

## 目标

这组脚本用于按步骤验证 Kelly 所需的 Privy + Polymarket 集成链路，重点验证：

1. Privy `ethereum` 钱包是否可查询
2. Privy 钱包是否具备服务端签名能力
3. Polymarket `funder / proxy wallet` 是否已准备
4. 是否能基于 funder 地址生成充值入口
5. 是否能读取 USDC.e 余额和 allowance 前置条件
6. 订单链路的关键依赖是否齐备

## 推荐执行顺序

```bash
python scripts/privy_polymarket/check_privy_wallet.py
python scripts/privy_polymarket/check_polymarket_funder.py
python scripts/privy_polymarket/check_deposit_intent.py
python scripts/privy_polymarket/check_allowance.py
python scripts/privy_polymarket/check_order_flow.py
```

也可以一次串行执行：

```bash
python scripts/privy_polymarket/run_all.py
```

## 环境变量

### Privy

- `PRIVY_APP_ID`
- `PRIVY_APP_SECRET`
- `PRIVY_API_BASE_URL`，可选，默认 `https://api.privy.io`
- `PRIVY_WALLET_ID`
- `PRIVY_WALLET_ADDRESS`，可选，建议提供，用于校验返回地址
- `PRIVY_AUTHORIZATION_PRIVATE_KEY`，如要验证服务端 `signTypedData`，必须提供

### Polymarket

- `POLYMARKET_FUNDER_ADDRESS`
- `POLYMARKET_SIGNATURE_TYPE`，默认 `2`
- `POLYMARKET_BRIDGE_URL`，默认 `https://bridge.polymarket.com`
- `POLYMARKET_CLOB_URL`，默认 `https://clob.polymarket.com`
- `POLYGON_RPC_URL`，用于链上余额/allowance 校验
- `POLYMARKET_COLLATERAL_ADDRESS`，默认 `USDC.e` 地址
- `POLYMARKET_ALLOWANCE_SPENDER`，用于 allowance 校验

### 订单链可选

- `POLYMARKET_API_KEY`
- `POLYMARKET_API_SECRET`
- `POLYMARKET_API_PASSPHRASE`
- `POLYMARKET_MARKET_ID`
- `POLYMARKET_TOKEN_ID`

## 输出说明

每个脚本都会输出：

- 当前步骤名称
- 已发现的关键参数
- 验证结果
- 失败原因
- 下一步建议

## 注意事项

- 这些脚本默认以“验证”为目标，不会主动创建真实订单
- `check_deposit_intent.py` 会向 Polymarket bridge API 请求充值入口，但不会替用户实际打款
- `check_allowance.py` 需要你们提供正确的链上 RPC 地址和 spender 地址
- `check_order_flow.py` 目前主要验证订单链前置条件是否齐备，不默认提交真实订单
