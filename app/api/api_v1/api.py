"""
API路由配置
"""

from fastapi import APIRouter

from app.api.endpoints import (
    auth, users, accounts, symbols, orders, prices, admin,
    positions, market, statistics, streaming, kol, kol_binance, kol_gate, admin_kol,
    hyperliquid_auth, hyperliquid_wallets, hyperliquid_copy, admin_hyperliquid, hyperliquid_premium,
    hyperliquid_market, binance_portfolio, gate_portfolio, coinift, aicoin, hyperliquid_invite, hyperliquid_risk,
    hyperliquid_privy_auth, hyperliquid_funding_wallets,
    hl_orders, follower_api,
)
from app.kelly.api.router import router as kelly_router

api_router = APIRouter()

# 认证相关路由
api_router.include_router(
    auth.router,
    prefix="/auth",
    tags=["认证"]
)

# 用户相关路由
api_router.include_router(
    users.router,
    prefix="/users",
    tags=["用户管理"]
)

# 交易账号相关路由
api_router.include_router(
    accounts.router,
    prefix="/accounts",
    tags=["交易账号"]
)

# 交易对相关路由
api_router.include_router(
    symbols.router,
    prefix="/symbols",
    tags=["交易对"]
)

# 交易统计路由（必须在订单路由之前，避免被/{order_id}拦截）
api_router.include_router(
    statistics.router,
    prefix="/statistics",
    tags=["交易统计"]
)

# 订单相关路由
api_router.include_router(
    orders.router,
    prefix="/orders",
    tags=["订单管理"]
)

# 价格相关路由
api_router.include_router(
    prices.router,
    prefix="/prices",
    tags=["价格数据"]
)

# 管理员相关路由
api_router.include_router(
    admin.router,
    prefix="/admin",
    tags=["系统管理"]
)

# 持仓相关路由
api_router.include_router(
    positions.router,
    prefix="/positions",
    tags=["持仓管理"]
)

# 市场数据相关路由
api_router.include_router(
    market.router,
    prefix="/market",
    tags=["市场数据"]
)

# 流式响应相关路由（SSE）
api_router.include_router(
    streaming.router,
    prefix="/stream",
    tags=["流式响应"]
)

# KOL 相关路由
api_router.include_router(
    kol.router,
    prefix="/kol",
    tags=["KOL管理"]
)

# 币安 KOL 账户管理路由
api_router.include_router(
    kol_binance.router,
    prefix="/kol/binance",
    tags=["币安KOL账户管理"]
)

# Gate KOL 账户管理路由
api_router.include_router(
    kol_gate.router,
    prefix="/kol/gate",
    tags=["Gate KOL账户管理"]
)

# 管理员 KOL 审核路由
api_router.include_router(
    admin_kol.router,
    prefix="/admin/kol",
    tags=["管理员-KOL审核"]
)

# ==================== Hyperliquid 相关路由 ====================

# Hyperliquid 跟单用户认证路由（独立系统）
api_router.include_router(
    hyperliquid_auth.router,
    prefix="/hyperliquid/auth",
    tags=["Hyperliquid-用户认证"]
)

# Hyperliquid Privy 认证路由
api_router.include_router(
    hyperliquid_privy_auth.router,
    prefix="/hyperliquid/auth",
    tags=["Hyperliquid-Privy认证"],
)

# Hyperliquid 钱包管理路由（后台管理员专用）
api_router.include_router(
    hyperliquid_wallets.router,
    prefix="/hyperliquid/wallets",
    tags=["Hyperliquid-钱包管理"]
)

# Hyperliquid 资金钱包路由
api_router.include_router(
    hyperliquid_funding_wallets.router,
    prefix="/hyperliquid/wallets",
    tags=["Hyperliquid-资金钱包"],
)

# Hyperliquid 跟单管理路由（跟单用户专用）
api_router.include_router(
    hyperliquid_copy.router,
    prefix="/hyperliquid/copy",
    tags=["Hyperliquid-跟单管理"]
)

# Hyperliquid 管理员数据查看路由（后台管理员专用）
api_router.include_router(
    admin_hyperliquid.router,
    prefix="/admin/hyperliquid",
    tags=["后台管理-Hyperliquid数据"]
)

# Hyperliquid 会员相关路由
api_router.include_router(
    hyperliquid_premium.router,
    prefix="/hyperliquid/premium",
    tags=["Hyperliquid-会员服务"]
)

# Hyperliquid 行情页路由（关联 HLUser）
api_router.include_router(
    hyperliquid_market.router,
    prefix="/hyperliquid/market",
    tags=["Hyperliquid-行情数据"]
)

# Hyperliquid 邀请相关路由
api_router.include_router(
    hyperliquid_invite.router,
    prefix="/hyperliquid/invite",
    tags=["Hyperliquid-邀请"]
)

# Hyperliquid 风控配置路由
api_router.include_router(
    hyperliquid_risk.router,
    prefix="/hyperliquid",
    tags=["Hyperliquid-风控配置"]
)

# ==================== 新增功能路由 ====================

# Hyperliquid 链上交易路由（基于 Agent Key 签名）
api_router.include_router(
    hl_orders.router,
    prefix="/hl",
    tags=["HL-交易"]
)

# Follower 服务 API 路由（Follower 监控系统专用）
api_router.include_router(
    follower_api.router,
    prefix="/follower",
    tags=["Follower服务"]
)

# Kelly 路由
api_router.include_router(
    kelly_router,
    prefix="/kelly",
    tags=["Kelly"],
)

# ==================== 其他数据路由 ====================

# 币安跟单 Portfolio 路由（公开数据）
api_router.include_router(
    binance_portfolio.router,
    prefix="/binance-portfolio",
    tags=["币安跟单数据"]
)

# Gate 跟单数据路由
api_router.include_router(
    gate_portfolio.router,
    prefix="/gate-portfolio",
    tags=["Gate跟单数据"]
)

# 币印 Coinift 路由（交易员数据）
api_router.include_router(
    coinift.router,
    prefix="/coinift",
    tags=["币印数据"]
)

# Aicoin 路由（Hyperliquid 数据）
api_router.include_router(
    aicoin.router,
    prefix="/aicoin",
    tags=["Aicoin数据"]
)
