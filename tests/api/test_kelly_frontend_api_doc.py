from __future__ import annotations

import re

from fastapi.routing import APIRoute

from app.kelly.api.router import router as kelly_router


DOC_PATH = "docs/Kelly 前端页面完整API文档.md"
PUBLIC_PREFIX = "/api/v1/kelly"
HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}
EXCLUDED_PREFIXES = ("/admin", "/internal")


def _documented_endpoints() -> set[tuple[str, str]]:
    with open(DOC_PATH, encoding="utf-8") as handle:
        content = handle.read()
    return {
        (method, path)
        for method, path in re.findall(r"##\s+\d+\.\d+\s+`(GET|POST|PUT|PATCH|DELETE)\s+([^`]+)`", content)
    }


def _public_kelly_routes() -> set[tuple[str, str]]:
    routes: set[tuple[str, str]] = set()
    for route in kelly_router.routes:
        if not isinstance(route, APIRoute):
            continue
        if route.path.startswith(EXCLUDED_PREFIXES):
            continue
        for method in sorted(route.methods & HTTP_METHODS):
            routes.add((method, f"{PUBLIC_PREFIX}{route.path}"))
    return routes


def test_kelly_frontend_api_doc_covers_public_routes():
    documented = _documented_endpoints()
    public_routes = _public_kelly_routes()

    missing = sorted(public_routes - documented)

    assert not missing, f"Kelly 前端 API 文档缺少这些公开接口: {missing}"
