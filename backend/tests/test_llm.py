"""The planner's model clients. Threat model T4: the planner has no tools at all, so a
prompt injection that reached it through an option's text has no way to send data out.

Both clients are driven with fakes here; nothing calls a model.
"""

import json
import subprocess
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.agents.planner.llm import AnthropicAPI, ClaudeCLI

SCHEMA = {"type": "object", "properties": {"plans": {"type": "array"}}}


def test_claude_cli_runs_with_every_tool_off(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []

    def fake_run(cmd: list[str], **kwargs: Any) -> SimpleNamespace:
        seen.append(cmd)
        out = {
            "structured_output": {"plans": []},
            "total_cost_usd": 0.02,
            "usage": {"input_tokens": 10, "output_tokens": 5},
        }
        return SimpleNamespace(stdout=json.dumps(out), stderr="", returncode=0)

    monkeypatch.setattr(subprocess, "run", fake_run)

    data, log = ClaudeCLI("claude-opus-5-5").complete_json("sys", "prompt", SCHEMA, agent="planner")

    (cmd,) = seen
    assert cmd[cmd.index("--tools") + 1] == ""  # no tools: no web, no shell, no files
    assert "--no-session-persistence" in cmd
    assert not any(flag in cmd for flag in ("--allowedTools", "--mcp-config", "--add-dir"))
    assert data == {"plans": []}
    assert float(log.cost_usd) == pytest.approx(0.02)


def test_the_api_client_sends_no_tools() -> None:
    sent: dict[str, Any] = {}

    def create(**kwargs: Any) -> SimpleNamespace:
        sent.update(kwargs)
        usage = SimpleNamespace(
            input_tokens=10,
            output_tokens=5,
            cache_read_input_tokens=0,
            cache_creation_input_tokens=0,
        )
        return SimpleNamespace(
            usage=usage,
            model="claude-opus-5-5",
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text='{"plans": []}')],
        )

    client = AnthropicAPI.__new__(AnthropicAPI)  # skip __init__: no real SDK client or key
    client.model, client.effort = "claude-opus-5-5", "medium"
    client._client = cast(
        Any, SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))
    )

    data, log = client.complete_json("sys", "prompt", SCHEMA, agent="planner")

    assert "tools" not in sent and "tool_choice" not in sent and "mcp_servers" not in sent
    assert data == {"plans": []}
    assert log.input_tokens == 10 and log.cost_usd > 0
