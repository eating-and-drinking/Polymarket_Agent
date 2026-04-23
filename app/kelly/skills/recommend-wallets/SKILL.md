---
name: recommend-wallets
description: Use when the user asks for Polymarket wallet recommendations, copy-trading candidates, or capital allocation plans.
---

# Recommend Wallets

## Overview

Use this skill when the user wants a ranked Polymarket wallet shortlist, copy-trading suggestions, or a capital allocation plan.

## When to Use

**Explicit triggers:**
- "推荐钱包"
- "推荐几个 smart wallets"
- "给我一个跟单方案"
- "怎么分配资金"
- "筛选适合跟单的钱包"

**Proactive triggers:**
- The user provides capital size, target return, max drawdown, or risk preference
- The user asks for a shortlist of wallets to follow
- The user asks how to split capital across multiple wallets

## Workflow

1. Extract user constraints: total capital, target annualized return, max drawdown tolerance, risk preference, and preferred market categories.
2. Screen candidate wallets by activity, stability, and track record length.
3. Rank wallets by suitability score instead of raw P&L alone.
4. Build a compact markdown table with 3-7 wallets unless the user requests a different count.
5. If total capital is known, include allocation amount and allocation ratio, and ensure the allocations sum to 100%.
6. End with one short action question: `是否按此方案开始跟单？`

## Output Rules

- Use Chinese by default.
- Prefer markdown tables over prose.
- If key data is missing, state `数据暂不可用` rather than inventing values.
- Flag concentration risk when one wallet takes too much of the allocation.
- Flag correlation risk when multiple wallets appear to trade in the same style or market cluster.

## Recommended Table

| # | 钱包/地址 | 综合评分 | P&L | 胜率 | 最大回撤 | 风格标签 | 分配金额 | 分配占比 |
|---|----------|--------:|----:|-----:|---------:|----------|--------:|--------:|
