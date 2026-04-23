"""In-memory store for Kelly's first-stage API implementation.

This module intentionally keeps the persistence layer simple so the team can
finish the API contract before the Polymarket data pipeline is fully ready.
Routers depend on this store, while future real data integrations can replace
the implementation behind the same service methods.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


@dataclass
class KellyState:
    recommended_prompts: list[dict[str, Any]] = field(default_factory=list)
    smart_wallets: list[dict[str, Any]] = field(default_factory=list)
    leaderboard: list[dict[str, Any]] = field(default_factory=list)
    watchlist_by_user: dict[int, list[dict[str, Any]]] = field(default_factory=dict)
    portfolio_by_user: dict[int, list[dict[str, Any]]] = field(default_factory=dict)
    general_settings_by_user: dict[int, dict[str, Any]] = field(default_factory=dict)
    guardrails_by_user: dict[int, dict[str, Any]] = field(default_factory=dict)
    copy_settings_by_user: dict[int, dict[str, Any]] = field(default_factory=dict)
    history_by_user: dict[int, list[dict[str, Any]]] = field(default_factory=dict)
    sessions_by_user: dict[int, list[dict[str, Any]]] = field(default_factory=dict)
    messages_by_session: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    tasks_by_user: dict[int, list[dict[str, Any]]] = field(default_factory=dict)
    decisions_by_user: dict[int, list[dict[str, Any]]] = field(default_factory=dict)
    runtime_events: list[dict[str, Any]] = field(default_factory=list)
    runtime_heartbeats: list[dict[str, Any]] = field(default_factory=list)


class KellyStore:
    """A seeded in-memory service for Kelly API endpoints."""

    def __init__(self) -> None:
        self.state = KellyState()
        self._seed()

    def _seed(self) -> None:
        now = utc_now()
        self.state.recommended_prompts = [
            {
                "id": "prompt_market_scan",
                "title": "扫描今日值得跟单的钱包",
                "prompt": "帮我筛选最近 7 天在 Polymarket 胜率和收益都靠前的钱包，并说明原因。",
                "category": "discovery",
            },
            {
                "id": "prompt_risk_review",
                "title": "检查我的跟单风险",
                "prompt": "请审查我当前的跟单任务，指出仓位过大、集中度过高或市场相关性过强的问题。",
                "category": "risk",
            },
            {
                "id": "prompt_watchlist_build",
                "title": "生成观察列表",
                "prompt": "根据首页热门 trader 和我现有持仓，生成一个优先级清晰的 watchlist。",
                "category": "workflow",
            },
        ]

        self.state.smart_wallets = [
            {
                "address": "0xkelly0001",
                "alias": "Macro Owl",
                "win_rate": 0.71,
                "pnl_30d": 8421.55,
                "followers": 193,
                "markets_traded": 28,
                "risk_level": "medium",
            },
            {
                "address": "0xkelly0002",
                "alias": "Event Sniper",
                "win_rate": 0.67,
                "pnl_30d": 12034.21,
                "followers": 257,
                "markets_traded": 34,
                "risk_level": "high",
            },
            {
                "address": "0xkelly0003",
                "alias": "Spread Keeper",
                "win_rate": 0.74,
                "pnl_30d": 6350.44,
                "followers": 121,
                "markets_traded": 19,
                "risk_level": "low",
            },
        ]

        self.state.leaderboard = [
            {
                "rank": 1,
                "address": "0xleader0001",
                "alias": "Macro Owl",
                "win_rate": 0.71,
                "roi_30d": 0.26,
                "pnl_30d": 8421.55,
                "followers": 193,
                "aum": 49200.0,
                "risk_level": "medium",
                "positions": [
                    {
                        "market_slug": "us-recession-in-2026",
                        "outcome": "Yes",
                        "side": "buy",
                        "size": 1200.0,
                        "avg_price": 0.43,
                        "mark_price": 0.48,
                        "unrealized_pnl": 139.53,
                    },
                    {
                        "market_slug": "fed-rate-cut-by-july",
                        "outcome": "No",
                        "side": "buy",
                        "size": 950.0,
                        "avg_price": 0.55,
                        "mark_price": 0.58,
                        "unrealized_pnl": 51.82,
                    },
                ],
            },
            {
                "rank": 2,
                "address": "0xleader0002",
                "alias": "Event Sniper",
                "win_rate": 0.67,
                "roi_30d": 0.39,
                "pnl_30d": 12034.21,
                "followers": 257,
                "aum": 61800.0,
                "risk_level": "high",
                "positions": [
                    {
                        "market_slug": "election-2028-democrat",
                        "outcome": "Yes",
                        "side": "buy",
                        "size": 2100.0,
                        "avg_price": 0.31,
                        "mark_price": 0.37,
                        "unrealized_pnl": 406.45,
                    }
                ],
            },
            {
                "rank": 3,
                "address": "0xleader0003",
                "alias": "Spread Keeper",
                "win_rate": 0.74,
                "roi_30d": 0.19,
                "pnl_30d": 6350.44,
                "followers": 121,
                "aum": 30500.0,
                "risk_level": "low",
                "positions": [
                    {
                        "market_slug": "eth-above-4000-by-2026",
                        "outcome": "No",
                        "side": "buy",
                        "size": 880.0,
                        "avg_price": 0.63,
                        "mark_price": 0.66,
                        "unrealized_pnl": 41.9,
                    }
                ],
            },
        ]

        default_watchlist = [
            {
                "entity_id": "watch_1",
                "address": "0xleader0001",
                "alias": "Macro Owl",
                "source": "leaderboard",
                "note": "宏观事件型交易者",
                "alerts": [
                    {
                        "alert_id": "alert_1",
                        "kind": "new_position",
                        "enabled": True,
                        "threshold": None,
                    }
                ],
                "created_at": iso(now - timedelta(days=4)),
            },
            {
                "entity_id": "watch_2",
                "address": "0xleader0003",
                "alias": "Spread Keeper",
                "source": "manual",
                "note": "低风险、频次稳定",
                "alerts": [],
                "created_at": iso(now - timedelta(days=1, hours=3)),
            },
        ]

        default_tasks = [
            {
                "task_id": "task_1",
                "source_address": "0xleader0001",
                "source_alias": "Macro Owl",
                "status": "running",
                "allocation_mode": "fixed_amount",
                "allocation_value": 250.0,
                "max_slippage_bps": 150,
                "max_position_per_market": 400.0,
                "copy_percentage": 1.0,
                "enabled": True,
                "notes": "首页快速创建",
                "created_at": iso(now - timedelta(days=6)),
                "updated_at": iso(now - timedelta(hours=2)),
                "last_trade_at": iso(now - timedelta(hours=5)),
                "history": [
                    {
                        "event_id": "evt_1",
                        "kind": "task_created",
                        "message": "任务已创建",
                        "created_at": iso(now - timedelta(days=6)),
                    },
                    {
                        "event_id": "evt_2",
                        "kind": "trade_executed",
                        "message": "复制执行市场 us-recession-in-2026",
                        "created_at": iso(now - timedelta(hours=5)),
                    },
                ],
            },
            {
                "task_id": "task_2",
                "source_address": "0xleader0002",
                "source_alias": "Event Sniper",
                "status": "paused",
                "allocation_mode": "ratio",
                "allocation_value": 0.35,
                "max_slippage_bps": 220,
                "max_position_per_market": 500.0,
                "copy_percentage": 0.5,
                "enabled": False,
                "notes": "等待数据源恢复后再打开",
                "created_at": iso(now - timedelta(days=9)),
                "updated_at": iso(now - timedelta(days=1)),
                "last_trade_at": iso(now - timedelta(days=2)),
                "history": [
                    {
                        "event_id": "evt_3",
                        "kind": "task_paused",
                        "message": "用户手动暂停",
                        "created_at": iso(now - timedelta(days=1)),
                    }
                ],
            },
        ]

        default_general = {
            "language": "zh-CN",
            "timezone": "Asia/Shanghai",
            "currency": "USDC",
            "auto_refresh_seconds": 30,
        }
        default_guardrails = {
            "daily_loss_limit": 300.0,
            "max_active_tasks": 8,
            "max_single_market_exposure": 500.0,
            "require_manual_approval": True,
            "block_high_volatility_markets": False,
        }
        default_copy = {
            "default_allocation_mode": "fixed_amount",
            "default_allocation_value": 150.0,
            "default_copy_percentage": 1.0,
            "default_max_slippage_bps": 180,
            "auto_pause_on_large_loss": True,
        }
        default_history = [
            {
                "trade_id": "hist_1",
                "task_id": "task_1",
                "market_slug": "us-recession-in-2026",
                "outcome": "Yes",
                "side": "buy",
                "amount": 250.0,
                "status": "filled",
                "realized_pnl": 46.12,
                "created_at": iso(now - timedelta(hours=11)),
            },
            {
                "trade_id": "hist_2",
                "task_id": "task_1",
                "market_slug": "fed-rate-cut-by-july",
                "outcome": "No",
                "side": "buy",
                "amount": 180.0,
                "status": "filled",
                "realized_pnl": -12.44,
                "created_at": iso(now - timedelta(days=1, hours=6)),
            },
        ]

        guest_user_id = 0
        self.state.watchlist_by_user[guest_user_id] = deepcopy(default_watchlist)
        self.state.portfolio_by_user[guest_user_id] = deepcopy(default_tasks)
        self.state.general_settings_by_user[guest_user_id] = deepcopy(default_general)
        self.state.guardrails_by_user[guest_user_id] = deepcopy(default_guardrails)
        self.state.copy_settings_by_user[guest_user_id] = deepcopy(default_copy)
        self.state.history_by_user[guest_user_id] = deepcopy(default_history)
        self.state.sessions_by_user[guest_user_id] = []
        self.state.tasks_by_user[guest_user_id] = []
        self.state.decisions_by_user[guest_user_id] = [
            {
                "decision_id": "decision_1",
                "status": "pending",
                "title": "是否跟随 Macro Owl 新建仓位",
                "summary": "检测到目标地址在 us-recession-in-2026 市场新增 Yes 仓位。",
                "action": {
                    "market_slug": "us-recession-in-2026",
                    "outcome": "Yes",
                    "side": "buy",
                    "proposed_amount": 150.0,
                },
                "created_at": iso(now - timedelta(minutes=35)),
                "updated_at": iso(now - timedelta(minutes=35)),
            }
        ]

    def _ensure_user(self, user_id: int) -> None:
        if user_id not in self.state.watchlist_by_user:
            self.state.watchlist_by_user[user_id] = deepcopy(self.state.watchlist_by_user[0])
            self.state.portfolio_by_user[user_id] = deepcopy(self.state.portfolio_by_user[0])
            self.state.general_settings_by_user[user_id] = deepcopy(self.state.general_settings_by_user[0])
            self.state.guardrails_by_user[user_id] = deepcopy(self.state.guardrails_by_user[0])
            self.state.copy_settings_by_user[user_id] = deepcopy(self.state.copy_settings_by_user[0])
            self.state.history_by_user[user_id] = deepcopy(self.state.history_by_user[0])
            self.state.sessions_by_user[user_id] = []
            self.state.tasks_by_user[user_id] = []
            self.state.decisions_by_user[user_id] = deepcopy(self.state.decisions_by_user[0])

    def list_recommended_prompts(self) -> list[dict[str, Any]]:
        return deepcopy(self.state.recommended_prompts)

    def list_smart_wallets(self) -> list[dict[str, Any]]:
        return deepcopy(self.state.smart_wallets)

    def get_smart_summary(self) -> dict[str, Any]:
        wallets = self.state.smart_wallets
        return {
            "wallet_count": len(wallets),
            "avg_win_rate": round(sum(item["win_rate"] for item in wallets) / len(wallets), 4),
            "avg_pnl_30d": round(sum(item["pnl_30d"] for item in wallets) / len(wallets), 2),
            "total_followers": sum(item["followers"] for item in wallets),
        }

    def list_leaderboard(self) -> list[dict[str, Any]]:
        return deepcopy(self.state.leaderboard)

    def get_leaderboard_summary(self) -> dict[str, Any]:
        rows = self.state.leaderboard
        return {
            "trader_count": len(rows),
            "total_followers": sum(item["followers"] for item in rows),
            "avg_win_rate": round(sum(item["win_rate"] for item in rows) / len(rows), 4),
            "avg_roi_30d": round(sum(item["roi_30d"] for item in rows) / len(rows), 4),
        }

    def get_leaderboard_address(self, address: str) -> dict[str, Any] | None:
        for item in self.state.leaderboard:
            if item["address"] == address:
                return deepcopy(item)
        return None

    def list_watchlist(self, user_id: int) -> list[dict[str, Any]]:
        self._ensure_user(user_id)
        return deepcopy(self.state.watchlist_by_user[user_id])

    def create_watchlist_entity(self, user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        self._ensure_user(user_id)
        item = {
            "entity_id": f"watch_{uuid4().hex[:8]}",
            "address": payload["address"],
            "alias": payload.get("alias") or payload["address"],
            "source": payload.get("source", "manual"),
            "note": payload.get("note"),
            "alerts": [],
            "created_at": iso(utc_now()),
        }
        self.state.watchlist_by_user[user_id].insert(0, item)
        return deepcopy(item)

    def delete_watchlist_entity(self, user_id: int, entity_id: str) -> bool:
        self._ensure_user(user_id)
        before = len(self.state.watchlist_by_user[user_id])
        self.state.watchlist_by_user[user_id] = [
            item for item in self.state.watchlist_by_user[user_id] if item["entity_id"] != entity_id
        ]
        return len(self.state.watchlist_by_user[user_id]) != before

    def get_watchlist_summary(self, user_id: int) -> dict[str, Any]:
        items = self.list_watchlist(user_id)
        return {
            "entity_count": len(items),
            "with_alerts_count": sum(1 for item in items if item["alerts"]),
            "sources": sorted({item["source"] for item in items}),
        }

    def search_watchlist_candidates(self, query: str) -> list[dict[str, Any]]:
        query_lower = query.lower()
        candidates = []
        for row in self.state.leaderboard:
            if query_lower in row["address"].lower() or query_lower in row["alias"].lower():
                candidates.append(
                    {
                        "address": row["address"],
                        "alias": row["alias"],
                        "source": "leaderboard",
                    }
                )
        return candidates

    def create_watchlist_alert(self, user_id: int, entity_id: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        self._ensure_user(user_id)
        for item in self.state.watchlist_by_user[user_id]:
            if item["entity_id"] == entity_id:
                alert = {
                    "alert_id": f"alert_{uuid4().hex[:8]}",
                    "kind": payload["kind"],
                    "enabled": payload.get("enabled", True),
                    "threshold": payload.get("threshold"),
                }
                item["alerts"].append(alert)
                return deepcopy(alert)
        return None

    def update_watchlist_alert(
        self, user_id: int, entity_id: str, alert_id: str, payload: dict[str, Any]
    ) -> dict[str, Any] | None:
        self._ensure_user(user_id)
        for item in self.state.watchlist_by_user[user_id]:
            if item["entity_id"] == entity_id:
                for alert in item["alerts"]:
                    if alert["alert_id"] == alert_id:
                        for key, value in payload.items():
                            if value is not None:
                                alert[key] = value
                        return deepcopy(alert)
        return None

    def delete_watchlist_alert(self, user_id: int, entity_id: str, alert_id: str) -> bool:
        self._ensure_user(user_id)
        for item in self.state.watchlist_by_user[user_id]:
            if item["entity_id"] == entity_id:
                before = len(item["alerts"])
                item["alerts"] = [alert for alert in item["alerts"] if alert["alert_id"] != alert_id]
                return len(item["alerts"]) != before
        return False

    def list_portfolio(self, user_id: int) -> list[dict[str, Any]]:
        self._ensure_user(user_id)
        return deepcopy(self.state.portfolio_by_user[user_id])

    def get_portfolio_summary(self, user_id: int) -> dict[str, Any]:
        tasks = self.list_portfolio(user_id)
        history = self.state.history_by_user[user_id]
        return {
            "task_count": len(tasks),
            "running_count": sum(1 for task in tasks if task["status"] == "running"),
            "paused_count": sum(1 for task in tasks if task["status"] == "paused"),
            "total_realized_pnl": round(sum(item["realized_pnl"] for item in history), 2),
            "active_capital": round(
                sum(task["max_position_per_market"] for task in tasks if task["status"] == "running"),
                2,
            ),
        }

    def get_portfolio_task(self, user_id: int, task_id: str) -> dict[str, Any] | None:
        self._ensure_user(user_id)
        for item in self.state.portfolio_by_user[user_id]:
            if item["task_id"] == task_id:
                return deepcopy(item)
        return None

    def create_portfolio_task(self, user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        self._ensure_user(user_id)
        now = utc_now()
        task = {
            "task_id": f"task_{uuid4().hex[:8]}",
            "source_address": payload["source_address"],
            "source_alias": payload.get("source_alias") or payload["source_address"],
            "status": "running",
            "allocation_mode": payload["allocation_mode"],
            "allocation_value": payload["allocation_value"],
            "max_slippage_bps": payload["max_slippage_bps"],
            "max_position_per_market": payload["max_position_per_market"],
            "copy_percentage": payload.get("copy_percentage", 1.0),
            "enabled": True,
            "notes": payload.get("notes"),
            "created_at": iso(now),
            "updated_at": iso(now),
            "last_trade_at": None,
            "history": [
                {
                    "event_id": f"evt_{uuid4().hex[:8]}",
                    "kind": "task_created",
                    "message": "任务已创建",
                    "created_at": iso(now),
                }
            ],
        }
        self.state.portfolio_by_user[user_id].insert(0, task)
        return deepcopy(task)

    def update_portfolio_task(self, user_id: int, task_id: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        self._ensure_user(user_id)
        for item in self.state.portfolio_by_user[user_id]:
            if item["task_id"] == task_id:
                for key, value in payload.items():
                    if value is not None:
                        item[key] = value
                item["updated_at"] = iso(utc_now())
                item["history"].insert(
                    0,
                    {
                        "event_id": f"evt_{uuid4().hex[:8]}",
                        "kind": "task_updated",
                        "message": "任务配置已更新",
                        "created_at": item["updated_at"],
                    },
                )
                return deepcopy(item)
        return None

    def delete_portfolio_task(self, user_id: int, task_id: str) -> bool:
        self._ensure_user(user_id)
        before = len(self.state.portfolio_by_user[user_id])
        self.state.portfolio_by_user[user_id] = [
            item for item in self.state.portfolio_by_user[user_id] if item["task_id"] != task_id
        ]
        return len(self.state.portfolio_by_user[user_id]) != before

    def set_task_status(self, user_id: int, task_id: str, status: str) -> dict[str, Any] | None:
        enabled = status == "running"
        return self.update_portfolio_task(user_id, task_id, {"status": status, "enabled": enabled})

    def list_task_history(self, user_id: int, task_id: str) -> list[dict[str, Any]] | None:
        task = self.get_portfolio_task(user_id, task_id)
        return task["history"] if task else None

    def get_settings_assets(self, user_id: int) -> dict[str, Any]:
        self._ensure_user(user_id)
        summary = self.get_portfolio_summary(user_id)
        return {
            "wallet_balance": 12840.55,
            "available_balance": 9210.42,
            "locked_balance": 3630.13,
            "running_task_count": summary["running_count"],
            "open_exposure": summary["active_capital"],
        }

    def get_general_settings(self, user_id: int) -> dict[str, Any]:
        self._ensure_user(user_id)
        return deepcopy(self.state.general_settings_by_user[user_id])

    def update_general_settings(self, user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        self._ensure_user(user_id)
        self.state.general_settings_by_user[user_id].update(payload)
        return deepcopy(self.state.general_settings_by_user[user_id])

    def get_guardrails(self, user_id: int) -> dict[str, Any]:
        self._ensure_user(user_id)
        return deepcopy(self.state.guardrails_by_user[user_id])

    def update_guardrails(self, user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        self._ensure_user(user_id)
        self.state.guardrails_by_user[user_id].update(payload)
        return deepcopy(self.state.guardrails_by_user[user_id])

    def get_copy_settings(self, user_id: int) -> dict[str, Any]:
        self._ensure_user(user_id)
        return deepcopy(self.state.copy_settings_by_user[user_id])

    def update_copy_settings(self, user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        self._ensure_user(user_id)
        self.state.copy_settings_by_user[user_id].update(payload)
        return deepcopy(self.state.copy_settings_by_user[user_id])

    def list_history(self, user_id: int) -> list[dict[str, Any]]:
        self._ensure_user(user_id)
        return deepcopy(self.state.history_by_user[user_id])

    def get_history_summary(self, user_id: int) -> dict[str, Any]:
        items = self.list_history(user_id)
        return {
            "trade_count": len(items),
            "filled_count": sum(1 for item in items if item["status"] == "filled"),
            "total_realized_pnl": round(sum(item["realized_pnl"] for item in items), 2),
            "win_count": sum(1 for item in items if item["realized_pnl"] > 0),
        }

    def list_sessions(self, user_id: int) -> list[dict[str, Any]]:
        self._ensure_user(user_id)
        return deepcopy(self.state.sessions_by_user[user_id])

    def create_session(self, user_id: int, title: str | None) -> dict[str, Any]:
        self._ensure_user(user_id)
        now = iso(utc_now())
        session = {
            "session_id": f"session_{uuid4().hex[:8]}",
            "title": title or "新的 Kelly 会话",
            "status": "active",
            "created_at": now,
            "updated_at": now,
            "message_count": 0,
        }
        self.state.sessions_by_user[user_id].insert(0, session)
        self.state.messages_by_session[session["session_id"]] = []
        return deepcopy(session)

    def get_session(self, user_id: int, session_id: str) -> dict[str, Any] | None:
        self._ensure_user(user_id)
        for item in self.state.sessions_by_user[user_id]:
            if item["session_id"] == session_id:
                return deepcopy(item)
        return None

    def delete_session(self, user_id: int, session_id: str) -> bool:
        self._ensure_user(user_id)
        before = len(self.state.sessions_by_user[user_id])
        self.state.sessions_by_user[user_id] = [
            item for item in self.state.sessions_by_user[user_id] if item["session_id"] != session_id
        ]
        self.state.messages_by_session.pop(session_id, None)
        return len(self.state.sessions_by_user[user_id]) != before

    def list_messages(self, session_id: str) -> list[dict[str, Any]]:
        return deepcopy(self.state.messages_by_session.get(session_id, []))

    def update_message(
        self,
        session_id: str,
        message_id: str,
        *,
        content: str | None = None,
    ) -> dict[str, Any] | None:
        messages = self.state.messages_by_session.get(session_id, [])
        for item in messages:
            if item["message_id"] != message_id:
                continue
            if content is not None:
                item["content"] = content
            return deepcopy(item)
        return None

    def append_message(self, user_id: int, session_id: str, content: str) -> list[dict[str, Any]] | None:
        self._ensure_user(user_id)
        session = None
        for item in self.state.sessions_by_user[user_id]:
            if item["session_id"] == session_id:
                session = item
                break
        if session is None:
            return None

        now = iso(utc_now())
        messages = self.state.messages_by_session.setdefault(session_id, [])
        user_message = {
            "message_id": f"msg_{uuid4().hex[:8]}",
            "role": "user",
            "content": content,
            "created_at": now,
        }
        assistant_message = {
            "message_id": f"msg_{uuid4().hex[:8]}",
            "role": "assistant",
            "content": "",
            "created_at": now,
        }
        messages.extend([user_message, assistant_message])
        session["message_count"] = len(messages)
        session["updated_at"] = now
        return deepcopy([user_message, assistant_message])

    def list_tasks(self, user_id: int) -> list[dict[str, Any]]:
        self._ensure_user(user_id)
        return deepcopy(self.state.tasks_by_user[user_id])

    def create_agent_task(self, user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        self._ensure_user(user_id)
        now = iso(utc_now())
        task = {
            "task_id": f"agent_task_{uuid4().hex[:8]}",
            "task_type": payload["task_type"],
            "title": payload["title"],
            "status": "queued",
            "input": payload["input"],
            "result": None,
            "created_at": now,
            "updated_at": now,
        }
        self.state.tasks_by_user[user_id].insert(0, task)
        return deepcopy(task)

    def get_agent_task(self, user_id: int, task_id: str) -> dict[str, Any] | None:
        self._ensure_user(user_id)
        for task in self.state.tasks_by_user[user_id]:
            if task["task_id"] == task_id:
                return deepcopy(task)
        return None

    def get_decision(self, user_id: int, decision_id: str) -> dict[str, Any] | None:
        self._ensure_user(user_id)
        for item in self.state.decisions_by_user[user_id]:
            if item["decision_id"] == decision_id:
                return deepcopy(item)
        return None

    def set_decision_status(self, user_id: int, decision_id: str, status: str) -> dict[str, Any] | None:
        self._ensure_user(user_id)
        for item in self.state.decisions_by_user[user_id]:
            if item["decision_id"] == decision_id:
                item["status"] = status
                item["updated_at"] = iso(utc_now())
                return deepcopy(item)
        return None

    def append_runtime_event(self, payload: dict[str, Any]) -> dict[str, Any]:
        event = {
            "event_id": f"runtime_evt_{uuid4().hex[:8]}",
            "received_at": iso(utc_now()),
            **payload,
        }
        self.state.runtime_events.insert(0, event)
        return deepcopy(event)

    def append_runtime_heartbeat(self, payload: dict[str, Any]) -> dict[str, Any]:
        heartbeat = {
            "heartbeat_id": f"heartbeat_{uuid4().hex[:8]}",
            "received_at": iso(utc_now()),
            **payload,
        }
        self.state.runtime_heartbeats.insert(0, heartbeat)
        return deepcopy(heartbeat)

    def list_runtime_events(self, *, limit: int = 50) -> list[dict[str, Any]]:
        return deepcopy(self.state.runtime_events[: max(0, limit)])

    def list_runtime_heartbeats(self, *, limit: int = 50) -> list[dict[str, Any]]:
        return deepcopy(self.state.runtime_heartbeats[: max(0, limit)])

    def get_home_payload(self, user_id: int) -> dict[str, Any]:
        self._ensure_user(user_id)
        return {
            "recommended_prompts": self.list_recommended_prompts(),
            "smart_summary": self.get_smart_summary(),
            "smart_wallets": self.list_smart_wallets()[:3],
            "leaderboard_summary": self.get_leaderboard_summary(),
            "leaderboard": self.list_leaderboard()[:3],
            "watchlist_summary": self.get_watchlist_summary(user_id),
            "watchlist": self.list_watchlist(user_id)[:3],
            "portfolio_summary": self.get_portfolio_summary(user_id),
            "portfolio": self.list_portfolio(user_id)[:3],
        }


store = KellyStore()
