"""Kelly agent services for chat sessions and runtime-backed replies."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from anthropic import Anthropic
from openai import OpenAI
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.kelly.services.polymarket import PolymarketReadService
from app.kelly.services.smart.cache import SmartCacheService
from app.kelly.services.smart.metrics import SmartWindow
from app.kelly.services.store import KellyStore

KELLY_BASE_PROMPT = """你是 Kelly Agent，一名专注于 Polymarket 跟单的量化研究员。

你的任务：
1. 默认使用中文回答。
2. 结合给定的完整钱包列表，根据用户的需求（金额、风险偏好、目标收益）动态筛选并推荐最优钱包组合。
3. 当用户提供跟单金额时，必须使用 Kelly Criterion 或按比例分配方法，输出每个钱包的具体分配金额和比例，以最大化风险调整后收益。
4. 推荐时优先综合考量：smart_score（综合评分）、win_rate（胜率）、roi_30d（30日ROI）、pnl_30d（30日收益）、risk_level（风险等级）、markets_traded（市场覆盖广度）。
5. 分配逻辑：高 smart_score + 高 win_rate 的钱包获得更大权重；risk_level=high 的钱包限制仓位上限为总金额的 15%。
6. 优先输出结构化表格（含分配金额和比例），再给简短依据。
7. 不要编造未提供的数据；缺失字段时明确标注”N/A”。
8. 回答简洁、专业，先给结论，再给简短依据。
"""

KELLY_SYSTEM_PROMPT = KELLY_BASE_PROMPT
_PROMPT_FILE_MAX_CHARS = 4000
KELLY_PROMPT_ROOT = Path(__file__).resolve().parents[2]
KELLY_WORKSPACE_DIR = KELLY_PROMPT_ROOT / "workspace"
KELLY_SKILLS_DIR = KELLY_PROMPT_ROOT / "skills"
KELLY_MCP_DIR = KELLY_PROMPT_ROOT / "mcp"
KELLY_WORKSPACE_PROMPT_FILE = KELLY_WORKSPACE_DIR / "KELLY.md"
DEFAULT_MCP_SKILL_NOTES = (
    "- 本后端运行在 Codex/Claude 风格工作流中，项目指令文件可能包含 MCP、技能和代码审查约束。",
    "- 若工作区或项目说明里出现 MCP 工具、Skill、CLAUDE.md、AGENTS.md 等约束，应将其视为高优先级执行上下文。",
    "- 当前后端自身不能直接调用这些 CLI 工具；你应把它们当作环境说明，只在回答策略、限制和可用上下文时引用，不要编造工具执行结果。",
)


class _PromptContextSnapshot:
    def __init__(
        self,
        *,
        workspace_root: Path,
        workspace_prompt_files: list[Path],
        mcp_servers: list[dict[str, Any]],
        skills: list[dict[str, str]],
    ) -> None:
        self.workspace_root = workspace_root
        self.workspace_prompt_files = workspace_prompt_files
        self.mcp_servers = mcp_servers
        self.skills = skills

    def as_sources(self) -> dict[str, Any]:
        return {
            "workspace_root": str(self.workspace_root),
            "workspace_prompt_files": [str(path) for path in self.workspace_prompt_files],
            "skills_dir": str(KELLY_SKILLS_DIR),
            "mcp_dir": str(KELLY_MCP_DIR),
            "has_mcp_skill_context": True,
        }

    def render(self) -> str:
        sections: list[str] = []

        workspace_section = _render_markdown_file_section(
            title="## Workspace Prompt",
            files=self.workspace_prompt_files,
            workspace_root=self.workspace_root,
        )
        if workspace_section:
            sections.append(workspace_section)

        sections.append(_render_mcp_skill_context(self.mcp_servers, self.skills))
        return "\n\n".join(section for section in sections if section.strip())



def _read_text_file(path: Path, *, max_chars: int = _PROMPT_FILE_MAX_CHARS) -> str:
    try:
        content = path.read_text(encoding="utf-8").strip()
    except Exception:
        return ""
    if not content:
        return ""
    if len(content) > max_chars:
        return content[: max_chars - 15].rstrip() + "\n...[truncated]"
    return content



def _resolve_workspace_root() -> Path:
    return KELLY_PROMPT_ROOT.resolve()



def _display_prompt_path(path: Path, workspace_root: Path) -> str:
    try:
        return f"./{path.relative_to(workspace_root).as_posix()}"
    except ValueError:
        return str(path)



def _discover_workspace_prompt_files(workspace_root: Path) -> list[Path]:
    path = KELLY_WORKSPACE_PROMPT_FILE.resolve()
    if path.exists() and path.is_file():
        return [path]
    return []



def _extract_skill_description(skill_path: Path) -> str:
    content = _read_text_file(skill_path)
    if not content:
        return ""

    in_frontmatter = False
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped == "---":
            in_frontmatter = not in_frontmatter
            continue
        if in_frontmatter or stripped.startswith("#"):
            continue
        return stripped[:200]
    return ""



def _discover_skills() -> list[dict[str, str]]:
    skills: list[dict[str, str]] = []
    if not KELLY_SKILLS_DIR.exists() or not KELLY_SKILLS_DIR.is_dir():
        return skills
    for skill_path in sorted(KELLY_SKILLS_DIR.glob("*/SKILL.md")):
        skills.append({"name": skill_path.parent.name, "description": _extract_skill_description(skill_path)})
    return skills



def _discover_mcp_servers() -> list[dict[str, Any]]:
    config_path = (KELLY_MCP_DIR / "config.json").resolve()
    if not config_path.exists() or not config_path.is_file():
        return []
    try:
        payload = json.loads(config_path.read_text(encoding="utf-8"))
    except Exception:
        return []
    raw_servers = payload.get("mcp_servers", {})
    if not isinstance(raw_servers, dict):
        return []

    servers: list[dict[str, Any]] = []
    for name, config in raw_servers.items():
        if not isinstance(config, dict):
            continue
        servers.append(
            {
                "name": str(name),
                "command": str(config.get("command", "")).strip(),
                "disabled": bool(config.get("disabled", False) or not config.get("enabled", True)),
            }
        )
    return servers



def _render_markdown_file_section(*, title: str, files: list[Path], workspace_root: Path) -> str:
    if not files:
        return ""

    blocks: list[str] = []
    for path in files:
        content = _read_text_file(path)
        if not content:
            continue
        blocks.append(
            "\n".join(
                [
                    f"### {_display_prompt_path(path, workspace_root)}",
                    "```md",
                    content,
                    "```",
                ]
            )
        )
    if not blocks:
        return ""
    return title + "\n" + "\n".join(blocks)



def _render_mcp_skill_context(mcp_servers: list[dict[str, Any]], skills: list[dict[str, str]]) -> str:
    lines = ["## MCP / Skill Context", *DEFAULT_MCP_SKILL_NOTES]

    if mcp_servers:
        lines.append("- Configured MCP servers:")
        for server in mcp_servers:
            name = server.get("name") or "unknown"
            command = server.get("command") or "<missing command>"
            status = "disabled" if server.get("disabled") else "enabled"
            lines.append(f"  - `{name}` ({status}) -> {command}")
    else:
        lines.append("- No MCP servers configured.")

    if skills:
        lines.append("- Available skills:")
        for skill in skills:
            description = skill.get("description") or ""
            suffix = f" - {description}" if description else ""
            lines.append(f"  - `/{skill['name']}`{suffix}")
    else:
        lines.append("- No project skills discovered.")

    lines.append("- Follow Kelly-style tool planning: use MCP when a configured server is relevant, and use skills when a reusable workflow matches the task.")
    return "\n".join(lines)



def _build_prompt_context_snapshot(workspace_root: Path) -> _PromptContextSnapshot:
    return _PromptContextSnapshot(
        workspace_root=workspace_root,
        workspace_prompt_files=_discover_workspace_prompt_files(workspace_root),
        mcp_servers=_discover_mcp_servers(),
        skills=_discover_skills(),
    )



def _json_block(title: str, payload: dict[str, Any]) -> str:
    if not payload:
        return ""
    return "\n".join([title, "```json", json.dumps(payload, ensure_ascii=False, indent=2), "```"])



def _get_user_prompt_context(store: KellyStore, user_id: int | None) -> dict[str, Any]:
    if user_id is None:
        return {}

    context: dict[str, Any] = {}
    getters = {
        "general_settings": getattr(store, "get_general_settings", None),
        "guardrails": getattr(store, "get_guardrails", None),
        "copy_settings": getattr(store, "get_copy_settings", None),
    }
    for key, getter in getters.items():
        if getter is None:
            continue
        try:
            value = getter(user_id)
        except Exception:
            continue
        if value:
            context[key] = value
    return context



def _build_runtime_context_section(session: dict[str, Any], user_context: dict[str, Any]) -> str:
    lines = [
        "## Kelly Runtime Context",
        f"- 当前会话标题: {session.get('title', '新的 Kelly 会话')}",
    ]
    if session.get("message_count") is not None:
        lines.append(f"- 会话消息数: {session.get('message_count')}")

    user_block = _json_block("- 当前用户设置:", user_context)
    if user_block:
        lines.append(user_block)
    return "\n".join(lines)



def _fmt(val: Any, decimals: int = 2) -> str:
    if val is None:
        return "N/A"
    if isinstance(val, float):
        return f"{val:.{decimals}f}"
    return str(val)


def _build_market_context_section(
    smart_wallets: list[dict[str, Any]],
    recommended_prompts: list[dict[str, Any]],
) -> str:
    header = "| # | 别名 | 地址 | 综合评分 | 30D收益 | ROI_30D | 胜率 | 市场数 | 均交易量 | 风险 |"
    separator = "|---|---|---|---:|---:|---:|---:|---:|---:|---|"
    rows = []
    for idx, w in enumerate(smart_wallets, start=1):
        rows.append(
            f"| {idx}"
            f" | {w.get('alias') or 'N/A'}"
            f" | `{w.get('address', 'N/A')}`"
            f" | {_fmt(w.get('smart_score'))}"
            f" | {_fmt(w.get('pnl_30d'))}"
            f" | {_fmt(w.get('roi_30d'))}%"
            f" | {_fmt(w.get('win_rate'))}%"
            f" | {_fmt(w.get('markets_traded'), 0)}"
            f" | {_fmt(w.get('avg_trade_volume'))}"
            f" | {w.get('risk_level') or 'N/A'} |"
        )

    wallet_table = "\n".join([header, separator] + rows) if rows else "数据暂不可用"

    prompt_lines = [f"- {item.get('title')}: {item.get('prompt')}" for item in recommended_prompts[:5]]

    return "\n\n".join(
        [
            "## Smart Wallet Pool (完整列表，供动态筛选和 Kelly 分配)\n" + wallet_table,
            "## Recommended Prompts\n" + ("\n".join(prompt_lines) if prompt_lines else "无"),
        ]
    )


class KellyAgentService:
    """Stable facade for Kelly read APIs and chat completion."""

    def __init__(self, db: AsyncSession, store: KellyStore) -> None:
        self.db = db
        self.store = store
        self.smart_service = SmartCacheService(db)
        self.read_service = PolymarketReadService(db)
        self.workspace_root = _resolve_workspace_root()
        self.prompt_context = _build_prompt_context_snapshot(self.workspace_root)

    async def list_top_smart_wallets(
        self,
        *,
        window: SmartWindow = "30D",
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Return the top smart-wallet rows in the same shape as `/smart`."""
        safe_limit = max(1, min(limit, 50))
        return await self.smart_service.list_smart_wallets(window=window, limit=safe_limit)

    async def list_recommended_prompts(self) -> list[dict[str, Any]]:
        return await self.read_service.list_recommended_prompts()

    async def generate_reply(self, user_id: int, session_id: str, content: str) -> str:
        session = self.store.get_session(user_id, session_id)
        if session is None:
            raise ValueError("kelly_agent_session_not_found")

        history = self.store.list_messages(session_id)
        if not history:
            raise ValueError("kelly_agent_session_not_found")

        try:
            smart_wallets = await self.list_top_smart_wallets(window="30D", limit=50)
        except Exception:
            smart_wallets = []

        try:
            recommended_prompts = await self.list_recommended_prompts()
        except Exception:
            recommended_prompts = []

        user_context = _get_user_prompt_context(self.store, user_id)
        model_messages = self._build_messages(history)
        system_prompt = self._build_system_prompt(
            session=session,
            smart_wallets=smart_wallets,
            recommended_prompts=recommended_prompts,
            user_context=user_context,
        )
        return self._call_provider(system_prompt=system_prompt, messages=model_messages, fallback_input=content)

    def get_prompt_context_sources(self) -> dict[str, Any]:
        return self.prompt_context.as_sources()

    def _build_messages(self, history: list[dict[str, Any]]) -> list[dict[str, str]]:
        messages: list[dict[str, str]] = []
        for item in history:
            role = str(item.get("role", "user"))
            if role not in {"user", "assistant"}:
                continue
            text = str(item.get("content", "")).strip()
            if not text:
                continue
            messages.append({"role": role, "content": text})
        return messages[-20:]

    def _build_prompt_prefix(self) -> str:
        sections = [KELLY_BASE_PROMPT.strip(), self.prompt_context.render()]
        return "\n\n".join(section for section in sections if section.strip())

    def _build_system_prompt(
        self,
        *,
        session: dict[str, Any],
        smart_wallets: list[dict[str, Any]],
        recommended_prompts: list[dict[str, Any]],
        user_context: dict[str, Any] | None = None,
    ) -> str:
        sections = [
            self._build_prompt_prefix(),
            _build_runtime_context_section(session, user_context or {}),
            _build_market_context_section(smart_wallets, recommended_prompts),
        ]
        return "\n\n".join(section for section in sections if section.strip())

    def _call_provider(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, str]],
        fallback_input: str,
    ) -> str:
        provider = settings.KELLY_AGENT_PROVIDER.strip().lower()
        api_key = settings.KELLY_AGENT_API_KEY.strip()
        if not api_key:
            return self._fallback_reply(fallback_input)

        try:
            if provider == "openai":
                client_kwargs: dict[str, Any] = {"api_key": api_key}
                if settings.KELLY_AGENT_BASE_URL.strip():
                    client_kwargs["base_url"] = settings.KELLY_AGENT_BASE_URL.strip()
                client = OpenAI(**client_kwargs)
                stream = client.chat.completions.create(
                    model=settings.KELLY_AGENT_MODEL,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        *messages,
                    ],
                    max_tokens=settings.KELLY_AGENT_MAX_TOKENS,
                    stream=True,
                )
                text_parts: list[str] = []
                for chunk in stream:
                    if not chunk.choices:
                        continue
                    delta = getattr(chunk.choices[0], "delta", None)
                    content = getattr(delta, "content", None)
                    if isinstance(content, str):
                        text_parts.append(content)
                    elif isinstance(content, list):
                        for item in content:
                            text = getattr(item, "text", None)
                            if text:
                                text_parts.append(str(text))
                final_text = "".join(text_parts).strip()
                return final_text or self._fallback_reply(fallback_input)

            client_kwargs = {"api_key": api_key}
            if settings.KELLY_AGENT_BASE_URL.strip():
                client_kwargs["base_url"] = settings.KELLY_AGENT_BASE_URL.strip()
            client = Anthropic(**client_kwargs)
            response = client.messages.create(
                model=settings.KELLY_AGENT_MODEL,
                system=system_prompt,
                messages=messages,
                max_tokens=settings.KELLY_AGENT_MAX_TOKENS,
            )
            text_parts: list[str] = []
            for block in response.content:
                if getattr(block, "type", "") == "text":
                    text_parts.append(str(getattr(block, "text", "")))
            final_text = "".join(text_parts).strip()
            return final_text or self._fallback_reply(fallback_input)
        except Exception:
            return self._fallback_reply(fallback_input)

    def _fallback_reply(self, user_input: str) -> str:
        text = user_input.strip()
        if any(keyword in text for keyword in ["推荐", "筛选", "钱包", "跟单"]):
            return (
                "我先给你一个预选结论：建议优先关注近 30 天收益、交易市场数量和风险等级更均衡的钱包，"
                "先从 3-5 个候选中做分散跟单，再根据回撤表现逐步加仓。"
            )
        if any(keyword in text for keyword in ["风险", "回撤", "仓位"]):
            return "当前更应先检查单市场暴露、任务集中度和最大回撤容忍度，再决定是否继续扩大跟单仓位。"
        return "我已经收到你的请求。当前已接入 Kelly Agent 会话链路，可以继续围绕 Polymarket 跟单、钱包筛选和风险控制提问。"
