"""Internal Kelly -> UK execution service client."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import uuid4

import httpx
from fastapi.encoders import jsonable_encoder

from app.core.config import settings


class KellyUKExecutionClient:
    """Thin HTTP client for the UK execution control plane."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout: float = 10.0,
        client: httpx.AsyncClient | None = None,
    ):
        self.base_url = (base_url or settings.KELLY_UK_EXECUTION_BASE_URL).rstrip("/")
        self.api_key = api_key or settings.KELLY_UK_EXECUTION_API_KEY
        self.timeout = timeout
        self.client = client

    async def sync_account(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", "/internal/execution/accounts/sync", json=payload)

    async def sync_task(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", "/internal/execution/tasks/sync", json=payload)

    async def start_task(self, execution_task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", f"/internal/execution/tasks/{execution_task_id}/commands/start", json=payload)

    async def stop_task(self, execution_task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", f"/internal/execution/tasks/{execution_task_id}/commands/stop", json=payload)

    async def decommission_task(self, execution_task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/internal/execution/tasks/{execution_task_id}/commands/decommission",
            json=payload,
        )

    async def submit_order(self, execution_task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", f"/internal/execution/tasks/{execution_task_id}/orders", json=payload)

    async def get_task(self, execution_task_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/internal/execution/tasks/{execution_task_id}")

    async def get_task_events(
        self,
        execution_task_id: str,
        *,
        params: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self._request(
            "GET",
            f"/internal/execution/tasks/{execution_task_id}/events",
            params=dict(params or {}),
        )

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        params: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not self.base_url:
            raise ValueError("KELLY_UK_EXECUTION_BASE_URL is not configured")
        if not self.api_key:
            raise ValueError("KELLY_UK_EXECUTION_API_KEY is not configured")

        headers = {
            "X-API-Key": self.api_key,
            "X-Kelly-Request-Id": str(uuid4()),
        }
        if method.upper() != "GET":
            headers["Content-Type"] = "application/json"

        if self.client is not None:
            response = await self.client.request(
                method,
                path,
                headers=headers,
                json=None if json is None else jsonable_encoder(json),
                params=None if params is None else jsonable_encoder(dict(params)),
            )
        else:
            async with httpx.AsyncClient(base_url=self.base_url, timeout=self.timeout, trust_env=False) as client:
                response = await client.request(
                    method,
                    path,
                    headers=headers,
                    json=None if json is None else jsonable_encoder(json),
                    params=None if params is None else jsonable_encoder(dict(params)),
                )

        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("UK execution service returned a non-object response")
        return data
