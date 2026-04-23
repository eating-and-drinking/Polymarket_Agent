from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from app.kelly.services.agent import agent as agent_module
from app.kelly.services.agent.agent import KellyAgentService


class DummyStore:
    pass


def _patch_prompt_roots(root: Path):
    return patch.multiple(
        agent_module,
        KELLY_PROMPT_ROOT=root,
        KELLY_WORKSPACE_DIR=root / "workspace",
        KELLY_SKILLS_DIR=root / "skills",
        KELLY_MCP_DIR=root / "mcp",
        KELLY_WORKSPACE_PROMPT_FILE=root / "workspace" / "KELLY.md",
    )


def test_build_system_prompt_uses_only_app_kelly_prompt_paths(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "KELLY.md").write_text("Focus on ranked Polymarket copy-trading outputs.", encoding="utf-8")

    skill_dir = tmp_path / "skills" / "review-pr"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\ndescription: Review changed code for bugs.\n---\nReview changed code for bugs.",
        encoding="utf-8",
    )

    mcp_dir = tmp_path / "mcp"
    mcp_dir.mkdir()
    (mcp_dir / "config.json").write_text(
        json.dumps(
            {
                "mcp_servers": {
                    "code-review-graph": {
                        "command": "uvx",
                        "enabled": True,
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    # These legacy locations should no longer affect prompt assembly.
    (tmp_path / "CLAUDE.md").write_text("Ignore root Claude instructions.", encoding="utf-8")
    (tmp_path / "AGENTS.md").write_text("Ignore root agent instructions.", encoding="utf-8")
    legacy_skill_dir = tmp_path / ".claude" / "skills" / "ignored"
    legacy_skill_dir.mkdir(parents=True)
    (legacy_skill_dir / "SKILL.md").write_text("This skill should be ignored.", encoding="utf-8")
    legacy_mcp_dir = tmp_path / ".kelly"
    legacy_mcp_dir.mkdir()
    (legacy_mcp_dir / "config.json").write_text(
        json.dumps({"mcp_servers": {"legacy-server": {"command": "python", "enabled": True}}}),
        encoding="utf-8",
    )

    with _patch_prompt_roots(tmp_path):
        service = KellyAgentService(db=None, store=DummyStore())
        prompt = service._build_system_prompt(
            session={"title": "Prompt Builder Test"},
            smart_wallets=[
                {
                    "alias": "wallet-a",
                    "address": "0xabc",
                    "pnl_30d": 12.5,
                    "markets_traded": 8,
                    "risk_level": "medium",
                }
            ],
            recommended_prompts=[{"title": "Top wallets", "prompt": "Recommend the best wallets."}],
        )
        sources = service.get_prompt_context_sources()

    assert "你是 Kelly Agent" in prompt
    assert "## Workspace Prompt" in prompt
    assert "Focus on ranked Polymarket copy-trading outputs." in prompt
    assert "## Project Instructions" not in prompt
    assert "Ignore root Claude instructions." not in prompt
    assert "Ignore root agent instructions." not in prompt
    assert "## MCP / Skill Context" in prompt
    assert "Configured MCP servers" in prompt
    assert "code-review-graph" in prompt
    assert "legacy-server" not in prompt
    assert "Available skills" in prompt
    assert "/review-pr" in prompt
    assert "ignored" not in prompt
    assert "Prompt Builder Test" in prompt
    assert "wallet-a" in prompt
    assert "Top wallets" in prompt
    assert sources == {
        "workspace_root": str(tmp_path),
        "workspace_prompt_files": [str(workspace / "KELLY.md")],
        "skills_dir": str(tmp_path / "skills"),
        "mcp_dir": str(tmp_path / "mcp"),
        "has_mcp_skill_context": True,
    }
    assert service.prompt_context.mcp_servers == [
        {
            "name": "code-review-graph",
            "command": "uvx",
            "disabled": False,
        }
    ]
    assert service.prompt_context.skills == [
        {
            "name": "review-pr",
            "description": "Review changed code for bugs.",
        }
    ]
