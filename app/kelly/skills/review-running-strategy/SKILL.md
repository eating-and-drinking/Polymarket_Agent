---
name: review-running-strategy
description: Use when the user asks to review active Kelly copy-trading strategies, diagnose running positions, or suggest rebalancing actions.
---

# Review Running Strategy

## Overview

Use this skill when the user wants a direct review of current Kelly copy-trading strategies, active positions, running P&L, or rebalancing suggestions.

## When to Use

**Explicit triggers:**
- "看看我现在的跟单策略"
- "分析一下当前持仓"
- "哪些策略该停掉"
- "帮我审查运行中的策略"
- "要不要调仓"

**Proactive triggers:**
- The user asks why a running strategy is losing money
- The user asks whether to stop following a wallet
- The user asks for a rebalance or risk review of current copy-trading allocations

## Workflow

1. Identify the active strategy rows, wallet addresses, current P&L, annualized return, max drawdown, and current allocation.
2. Present the running strategies directly in a markdown table before giving commentary.
3. Flag concentration risk, drawdown stress, and correlated wallet behavior when they materially affect the decision.
4. Recommend only concrete actions: keep, reduce, rebalance, stop following, or close positions.
5. If data is incomplete, state `数据暂不可用` and continue with the reliable fields.
6. End with one short action question: `是否按这个调整方案执行？`

## Output Rules

- Use Chinese by default.
- Return the strategy table first. No acknowledgment preamble.
- Keep the diagnosis concise: conclusion first, then short rationale.
- Do not fabricate performance statistics or wallet behavior.
- If the user only asks to view current strategies, do not add extra analysis unless needed to explain a clear risk.

## Recommended Table

| 钱包地址 | 跟单开始时间 | P&L | 初始分配 | 当前持仓 | 策略收益 | 年化收益率 | 最大回撤 | 建议动作 |
|----------|------------:|----:|--------:|---------:|---------:|-----------:|---------:|----------|

## Decision Rules

- Keep strategies with stable returns, controlled drawdown, and acceptable concentration.
- Reduce allocation when drawdown expands faster than returns improve.
- Stop following when the wallet shows persistent underperformance or clear style drift.
- Rebalance when one wallet dominates capital or multiple wallets appear highly correlated.
- If a recommendation changes capital distribution, make the post-adjustment allocation sum to 100%.
