"""Tool framework tests: validation, policy, approvals, audit, real execution.

These run against the real registry and real tools on the real filesystem inside a
temporary directory. Nothing about the enforcement path is mocked.
"""

from __future__ import annotations

import asyncio
import sys

import pytest

from arc.events import EventBus
from arc.security.approvals import ApprovalBroker
from arc.security.policy import SecurityPolicy
from arc.tools import ToolContext, default_registry
from arc.tools.validate import coerce_scalars, validate
from arc.types import Risk


def make_registry(settings, *, approvals=None, memory=None):
    bus = EventBus()
    policy = SecurityPolicy(settings)
    registry = default_registry(
        settings=settings, policy=policy, bus=bus, memory=memory, approvals=approvals
    )
    ctx = ToolContext(
        settings=settings,
        policy=policy,
        bus=bus,
        memory=memory,
        approvals=approvals,
        cwd=settings.data_dir,
        artifacts_dir=settings.artifacts_dir,
    )
    return registry, ctx


# ---------------------------------------------------------------------------
# schema validation
# ---------------------------------------------------------------------------


def test_validate_reports_missing_and_wrong_types():
    schema = {
        "type": "object",
        "properties": {"path": {"type": "string"}, "count": {"type": "integer"}},
        "required": ["path"],
        "additionalProperties": False,
    }
    assert validate({"path": "x", "count": 2}, schema) == []
    problems = validate({"count": "2"}, schema)
    assert any("path is required" in p for p in problems)
    problems = validate({"path": 5}, schema)
    assert any("path should be string" in p for p in problems)
    problems = validate({"path": "x", "bogus": 1}, schema)
    assert any("not a recognised argument" in p for p in problems)


def test_coerce_scalars_fixes_common_model_mistakes():
    assert coerce_scalars("5", {"type": "integer"}) == 5
    assert coerce_scalars("true", {"type": "boolean"}) is True
    assert coerce_scalars("2.5", {"type": "number"}) == pytest.approx(2.5)
    assert coerce_scalars("x", {"type": "array"}) == ["x"]


# ---------------------------------------------------------------------------
# enforcement
# ---------------------------------------------------------------------------


async def _invoke(registry, ctx, name, args, **kwargs):
    return await registry.invoke(name, args, ctx=ctx, **kwargs)


def test_unknown_tool_is_rejected(settings):
    registry, ctx = make_registry(settings)

    async def go():
        return await registry.invoke("does_not_exist", {}, ctx=ctx)

    result = asyncio.run(go())
    assert not result.ok
    assert "unknown tool" in result.error
    assert result.data.get("unknown_tool") == "does_not_exist"


def test_invalid_arguments_are_rejected(settings):
    registry, ctx = make_registry(settings)

    async def go():
        return await registry.invoke("fs_read", {"wrong": 1}, ctx=ctx)

    result = asyncio.run(go())
    assert not result.ok
    assert "invalid arguments" in result.error
    assert "path is required" in result.error


def test_disabled_capability_blocks_tool(settings):
    settings.security.allow_shell = False
    registry, ctx = make_registry(settings)

    async def go():
        return await registry.invoke("shell_run", {"command": "echo hi"}, ctx=ctx)

    result = asyncio.run(go())
    assert not result.ok
    assert result.data.get("blocked") is True
    assert "shell.exec" in result.error
    # The tool must also disappear from the advertised set.
    assert "shell_run" not in [spec.name for spec in registry.specs()]


def test_denied_command_is_blocked_before_approval(settings):
    registry, ctx = make_registry(settings)

    async def go():
        return await registry.invoke("shell_run", {"command": "format D: /q"}, ctx=ctx)

    result = asyncio.run(go())
    assert not result.ok
    assert result.data.get("blocked") is True
    assert "blocked pattern" in result.error


def test_path_outside_sandbox_is_refused(settings):
    registry, ctx = make_registry(settings)

    async def go():
        # C:\ root is neither the home directory, the data directory, nor the cwd.
        return await registry.invoke("fs_read", {"path": "C:/arc-outside-probe.txt"}, ctx=ctx)

    result = asyncio.run(go())
    assert not result.ok
    assert result.data.get("blocked") is True


def test_denied_path_is_refused(settings):
    registry, ctx = make_registry(settings)

    async def go():
        return await registry.invoke("fs_list", {"path": r"C:\Windows\System32"}, ctx=ctx)

    result = asyncio.run(go())
    assert not result.ok
    assert result.data.get("blocked") is True


# ---------------------------------------------------------------------------
# approval gating
# ---------------------------------------------------------------------------


def test_high_risk_tool_without_broker_fails_closed(settings):
    settings.security.approval_threshold = Risk.MEDIUM
    registry, ctx = make_registry(settings, approvals=None)
    target = settings.data_dir / "victim.txt"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("x", encoding="utf-8")

    async def go():
        return await registry.invoke(
            "fs_delete", {"paths": [str(target)], "confirm": True}, ctx=ctx
        )

    result = asyncio.run(go())
    assert not result.ok
    assert result.data.get("blocked") is True
    assert "approval" in result.error.lower()
    assert target.exists(), "the file must survive a refused approval"


def test_high_risk_tool_runs_after_approval(settings, memory):
    settings.security.approval_threshold = Risk.MEDIUM
    bus = EventBus()
    policy = SecurityPolicy(settings)
    broker = ApprovalBroker(settings, store=memory.store, bus=bus, policy=policy)
    registry = default_registry(
        settings=settings, policy=policy, bus=bus, memory=memory, approvals=broker
    )
    ctx = ToolContext(
        settings=settings, policy=policy, bus=bus, memory=memory, approvals=broker,
        cwd=settings.data_dir, artifacts_dir=settings.artifacts_dir,
    )
    target = settings.data_dir / "delete-me.txt"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("x", encoding="utf-8")

    async def go():
        task = asyncio.create_task(
            registry.invoke("fs_delete", {"paths": [str(target)], "confirm": True}, ctx=ctx)
        )
        # Wait for the request to appear, then approve it.
        for _ in range(200):
            pending = broker.pending()
            if pending:
                await broker.decide(pending[0].id, True, reason="test approval")
                break
            await asyncio.sleep(0.01)
        return await task

    result = asyncio.run(go())
    assert result.ok, result.error
    assert not target.exists()


def test_critical_risk_always_needs_a_human(settings):
    settings.security.require_approval = False
    policy = SecurityPolicy(settings)
    assert policy.approval_required(Risk.CRITICAL) is True
    assert policy.can_auto_approve(Risk.CRITICAL) is False


# ---------------------------------------------------------------------------
# real tool execution
# ---------------------------------------------------------------------------


def test_fs_write_read_list_roundtrip(settings):
    registry, ctx = make_registry(settings)
    target = settings.data_dir / "notes" / "hello.txt"

    async def go():
        written = await registry.invoke(
            "fs_write", {"path": str(target), "content": "سلام ARC\nline two\n"}, ctx=ctx
        )
        read = await registry.invoke("fs_read", {"path": str(target)}, ctx=ctx)
        listed = await registry.invoke("fs_list", {"path": str(target.parent)}, ctx=ctx)
        return written, read, listed

    written, read, listed = asyncio.run(go())
    assert written.ok, written.error
    assert read.ok
    assert "سلام ARC" in read.data["text"]
    assert listed.ok
    assert any(entry["name"] == "hello.txt" for entry in listed.data["entries"])


def test_fs_move_and_delete(settings):
    settings.security.approval_threshold = Risk.CRITICAL  # avoid approvals in this test
    registry, ctx = make_registry(settings)
    source = settings.data_dir / "a.txt"
    dest = settings.data_dir / "sub" / "b.txt"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("payload", encoding="utf-8")

    async def go():
        moved = await registry.invoke(
            "fs_move", {"source": str(source), "destination": str(dest)}, ctx=ctx
        )
        moved_ok = dest.exists() and not source.exists()
        deleted = await registry.invoke(
            "fs_delete", {"paths": [str(dest)], "confirm": True}, ctx=ctx
        )
        return moved, moved_ok, deleted

    moved, moved_ok, deleted = asyncio.run(go())
    assert moved.ok, moved.error
    assert moved_ok
    assert deleted.ok, deleted.error
    assert not dest.exists()


def test_fs_delete_refuses_without_confirm(settings):
    settings.security.approval_threshold = Risk.CRITICAL
    registry, ctx = make_registry(settings)
    target = settings.data_dir / "keep.txt"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("x", encoding="utf-8")

    async def go():
        return await registry.invoke("fs_delete", {"paths": [str(target)], "confirm": False}, ctx=ctx)

    result = asyncio.run(go())
    assert not result.ok
    assert target.exists()


def test_fs_search_finds_content(settings):
    registry, ctx = make_registry(settings)
    root = settings.data_dir / "searchme"
    root.mkdir(parents=True, exist_ok=True)
    (root / "one.py").write_text("def needle_function():\n    pass\n", encoding="utf-8")
    (root / "two.txt").write_text("nothing here\n", encoding="utf-8")

    async def go():
        return await registry.invoke(
            "fs_search", {"query": "needle_function", "path": str(root), "mode": "content"}, ctx=ctx
        )

    result = asyncio.run(go())
    assert result.ok, result.error
    assert result.data["matches"]
    assert result.data["matches"][0]["path"] == "one.py"
    assert result.data["matches"][0]["line"] == 1


def test_binary_read_is_refused(settings):
    registry, ctx = make_registry(settings)
    binary = settings.data_dir / "blob.bin"
    binary.parent.mkdir(parents=True, exist_ok=True)
    binary.write_bytes(b"\x00\x01\x02\x03" * 100)

    async def go():
        return await registry.invoke("fs_read", {"path": str(binary)}, ctx=ctx)

    result = asyncio.run(go())
    assert not result.ok
    assert "binary" in result.error.lower()


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell is Windows-only")
def test_shell_run_executes_powershell(settings):
    settings.security.approval_threshold = Risk.CRITICAL
    registry, ctx = make_registry(settings)

    async def go():
        return await registry.invoke(
            "shell_run",
            {"command": "Write-Output ('ARC-' + (2 * 21))", "timeout_s": 30},
            ctx=ctx,
        )

    result = asyncio.run(go())
    assert result.ok, result.error
    assert "ARC-42" in result.data["stdout"]


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell is Windows-only")
def test_shell_failure_reports_exit_code(settings):
    settings.security.approval_threshold = Risk.CRITICAL
    registry, ctx = make_registry(settings)

    async def go():
        return await registry.invoke(
            "shell_run", {"command": "throw 'boom'", "timeout_s": 30}, ctx=ctx
        )

    result = asyncio.run(go())
    assert not result.ok
    assert result.data["exit_code"] != 0
    assert "boom" in (result.output + (result.error or ""))


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell is Windows-only")
def test_shell_timeout_kills_the_process(settings):
    settings.security.approval_threshold = Risk.CRITICAL
    registry, ctx = make_registry(settings)

    async def go():
        return await registry.invoke(
            "shell_run", {"command": "Start-Sleep -Seconds 30", "timeout_s": 1}, ctx=ctx
        )

    result = asyncio.run(go())
    assert not result.ok
    assert result.data.get("timeout") is True


def test_system_info_returns_facts(settings):
    registry, ctx = make_registry(settings)

    async def go():
        return await registry.invoke("system_info", {"section": "all"}, ctx=ctx)

    result = asyncio.run(go())
    assert result.ok, result.error
    assert result.data["os"]["platform"] == "Windows"
    assert result.data["cpu"]["logical_cores"] >= 1
    assert result.data["memory"]["total_gb"] > 0


def test_tool_audit_trail_is_written(settings, memory):
    registry, ctx = make_registry(settings, memory=memory)

    async def go():
        return await registry.invoke("system_info", {"section": "os"}, ctx=ctx)

    result = asyncio.run(go())
    assert result.ok
    history = memory.store.tool_history(limit=5)
    assert history and history[0].tool == "system_info"
    assert history[0].ok == 1


def test_dry_run_does_not_execute(settings):
    registry, ctx = make_registry(settings)
    target = settings.data_dir / "dry.txt"

    async def go():
        return await registry.invoke(
            "fs_write", {"path": str(target), "content": "x"}, ctx=ctx, dry_run=True
        )

    result = asyncio.run(go())
    assert result.ok and result.data["dry_run"] is True
    assert not target.exists()


def test_inventory_reports_availability(settings):
    settings.security.allow_shell = False
    registry, ctx = make_registry(settings)
    inventory = {item["name"]: item for item in registry.inventory()}
    assert inventory["fs_read"]["available"] is True
    assert inventory["shell_run"]["available"] is False
    assert inventory["fs_delete"]["risk"] == "high"
    assert inventory["fs_delete"]["approval_required"] is True

# ---------------------------------------------------------------------------
# regression: apps that are not on PATH, and repeated approval prompts
# ---------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform != "win32", reason="Windows application layout")
def test_app_resolver_finds_apps_outside_path():
    from arc.tools.shell import _resolve_launch_target

    notepad = _resolve_launch_target("notepad.exe")
    assert notepad is not None and notepad.is_file()
    assert _resolve_launch_target("definitely-not-installed-xyz") is None


def test_app_launch_uses_resolver_for_a_known_name(settings):
    settings.security.approval_threshold = Risk.CRITICAL
    registry, ctx = make_registry(settings)

    async def go():
        return await registry.invoke("app_launch", {"target": "definitely-not-installed-xyz"}, ctx=ctx)

    result = asyncio.run(go())
    assert not result.ok
    assert "could not find" in (result.error or "").lower()


def test_identical_approval_request_is_not_asked_twice(settings, memory):
    """A replan must not re-prompt for the exact same action."""
    settings.security.approval_threshold = Risk.MEDIUM
    bus = EventBus()
    policy = SecurityPolicy(settings)
    asked: list[str] = []

    async def prompter(request):
        asked.append(request.id)
        return True, "approved in test"

    broker = ApprovalBroker(settings, store=memory.store, bus=bus, policy=policy, prompter=prompter)

    async def go():
        first = await broker.request(
            tool="fs_delete", risk=Risk.HIGH, summary="delete a", args={"paths": ["a"]}, mission_id="msn_x"
        )
        again = await broker.request(
            tool="fs_delete", risk=Risk.HIGH, summary="delete a", args={"paths": ["a"]}, mission_id="msn_x"
        )
        different = await broker.request(
            tool="fs_delete", risk=Risk.HIGH, summary="delete b", args={"paths": ["b"]}, mission_id="msn_x"
        )
        return first, again, different

    first, again, different = asyncio.run(go())
    assert first.granted and again.granted and different.granted
    assert len(asked) == 2, "only the first and the genuinely different request should prompt"
    assert "earlier" in again.reason


def test_denied_decision_is_also_remembered(settings, memory):
    settings.security.approval_threshold = Risk.MEDIUM
    bus = EventBus()
    policy = SecurityPolicy(settings)
    prompts = {"n": 0}

    async def prompter(request):
        prompts["n"] += 1
        return False, "not now"

    broker = ApprovalBroker(settings, store=memory.store, bus=bus, policy=policy, prompter=prompter)

    async def go():
        first = await broker.request(
            tool="shell_run", risk=Risk.HIGH, summary="run", args={"command": "x"}, mission_id="msn_y"
        )
        second = await broker.request(
            tool="shell_run", risk=Risk.HIGH, summary="run", args={"command": "x"}, mission_id="msn_y"
        )
        return first, second

    first, second = asyncio.run(go())
    assert first.granted is False and second.granted is False
    assert prompts["n"] == 1, "a denial must not be re-asked for the same call"
