"""Coding-loop tests: the persistent shell, the test runner, atomic multi-file edits
and the diff preview shown on the approval card.

These run real PowerShell, a real pytest subprocess and real files on disk — nothing
about the loop the agent actually uses is simulated.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

from arc.events import EventBus
from arc.security.approvals import ApprovalBroker
from arc.security.policy import SecurityPolicy, preview_diff
from arc.tools import ToolContext, default_registry
from arc.tools.coding import _detect_suite, _parse_counts
from arc.types import Risk


def make_env(settings, *, cwd=None, approvals=None, memory=None, threshold=Risk.CRITICAL):
    settings.security.approval_threshold = threshold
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
        cwd=cwd or settings.data_dir,
        artifacts_dir=settings.artifacts_dir,
    )
    return registry, ctx


@pytest.fixture(autouse=True)
def _close_shell_session():
    """The persistent shell is a process-wide singleton; do not leak it between tests."""
    yield
    from arc.tools import session_shell

    session = session_shell._session  # noqa: SLF001 - test teardown of a module singleton
    session_shell._session = None  # noqa: SLF001
    session_shell._session_loop = None  # noqa: SLF001
    process = getattr(session, "_process", None)
    if process is not None:
        try:
            if process.returncode is None:
                process.kill()
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------------------
# diff preview
# ---------------------------------------------------------------------------


def test_preview_diff_for_patch_shows_both_sides(tmp_path: Path):
    target = tmp_path / "sample.py"
    target.write_text("a = 1\nb = 2\n", encoding="utf-8")
    diff = preview_diff("code_apply_patch", {"path": str(target), "find": "b = 2", "replace": "b = 3"})
    assert "-b = 2" in diff
    assert "+b = 3" in diff
    assert str(target) in diff


def test_preview_diff_for_write_is_empty_when_unchanged(tmp_path: Path):
    target = tmp_path / "same.txt"
    target.write_text("hello\n", encoding="utf-8")
    assert preview_diff("fs_write", {"path": str(target), "content": "hello\n"}) == ""


def test_preview_diff_ignores_unrelated_tools():
    assert preview_diff("shell_run", {"command": "echo hi"}) == ""


# ---------------------------------------------------------------------------
# multi-file edits
# ---------------------------------------------------------------------------


def test_apply_edits_writes_every_file(settings, tmp_path: Path):
    registry, ctx = make_env(settings, cwd=tmp_path)
    first = tmp_path / "one.py"
    second = tmp_path / "two.py"
    first.write_text("value = 1\n", encoding="utf-8")
    second.write_text("VALUE = 'a'\n", encoding="utf-8")

    async def go():
        return await registry.invoke(
            "code_apply_edits",
            {
                "edits": [
                    {"path": str(first), "find": "value = 1", "replace": "value = 2"},
                    {"path": str(second), "find": "VALUE = 'a'", "replace": "VALUE = 'b'"},
                ]
            },
            ctx=ctx,
        )

    result = asyncio.run(go())
    assert result.ok, result.error
    assert first.read_text(encoding="utf-8") == "value = 2\n"
    assert second.read_text(encoding="utf-8") == "VALUE = 'b'\n"
    assert result.data["lines_added"] == 2 and result.data["lines_removed"] == 2


def test_apply_edits_is_atomic_when_an_anchor_is_missing(settings, tmp_path: Path):
    registry, ctx = make_env(settings, cwd=tmp_path)
    good = tmp_path / "good.py"
    bad = tmp_path / "bad.py"
    good.write_text("x = 1\n", encoding="utf-8")
    bad.write_text("y = 1\n", encoding="utf-8")

    async def go():
        return await registry.invoke(
            "code_apply_edits",
            {
                "edits": [
                    {"path": str(good), "find": "x = 1", "replace": "x = 2"},
                    {"path": str(bad), "find": "does not exist", "replace": "y = 2"},
                ]
            },
            ctx=ctx,
        )

    result = asyncio.run(go())
    assert not result.ok
    assert "nothing was written" in (result.error or "")
    # The good edit must not have been applied either.
    assert good.read_text(encoding="utf-8") == "x = 1\n"
    assert bad.read_text(encoding="utf-8") == "y = 1\n"


def test_apply_edits_rejects_an_ambiguous_anchor(settings, tmp_path: Path):
    registry, ctx = make_env(settings, cwd=tmp_path)
    target = tmp_path / "dup.py"
    target.write_text("x = 1\nx = 1\n", encoding="utf-8")

    async def go():
        return await registry.invoke(
            "code_apply_edits",
            {"edits": [{"path": str(target), "find": "x = 1", "replace": "x = 2"}]},
            ctx=ctx,
        )

    result = asyncio.run(go())
    assert not result.ok
    assert "appears 2 times" in (result.error or "")
    assert target.read_text(encoding="utf-8") == "x = 1\nx = 1\n"


def test_apply_edits_dry_run_changes_nothing(settings, tmp_path: Path):
    registry, ctx = make_env(settings, cwd=tmp_path)
    target = tmp_path / "dry.py"
    target.write_text("n = 1\n", encoding="utf-8")

    async def go():
        return await registry.invoke(
            "code_apply_edits",
            {"edits": [{"path": str(target), "find": "n = 1", "replace": "n = 9"}], "dry_run": True},
            ctx=ctx,
        )

    result = asyncio.run(go())
    assert result.ok
    assert result.data["dry_run"] is True
    assert "n = 9" in result.output
    assert target.read_text(encoding="utf-8") == "n = 1\n"


def test_apply_edits_full_rewrite(settings, tmp_path: Path):
    registry, ctx = make_env(settings, cwd=tmp_path)
    target = tmp_path / "rewrite.py"
    target.write_text("old contents\n", encoding="utf-8")

    async def go():
        return await registry.invoke(
            "code_apply_edits",
            {"edits": [{"path": str(target), "content": "brand new\n"}]},
            ctx=ctx,
        )

    result = asyncio.run(go())
    assert result.ok
    assert target.read_text(encoding="utf-8") == "brand new\n"


# ---------------------------------------------------------------------------
# test runner
# ---------------------------------------------------------------------------


def test_detect_suite_finds_pytest(tmp_path: Path):
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    (tmp_path / "test_x.py").write_text("def test_x():\n    assert True\n", encoding="utf-8")
    detected = _detect_suite(tmp_path)
    assert detected is not None
    framework, argv = detected
    assert framework == "pytest"
    assert argv[-1] == "-q"


def test_detect_suite_prefers_declared_npm_test(tmp_path: Path):
    (tmp_path / "package.json").write_text(
        '{"name":"x","scripts":{"test":"jest"}}', encoding="utf-8"
    )
    detected = _detect_suite(tmp_path)
    assert detected is not None and detected[0] == "npm"


def test_parse_counts_reads_pytest_summary():
    output = "collected 4 items\n2 passed, 1 failed, 1 error in 0.12s\n"
    counts = _parse_counts("pytest", output)
    assert counts["passed"] == 2 and counts["failed"] == 1 and counts["errors"] == 1


def test_run_tests_reports_a_green_suite(settings, tmp_path: Path):
    project = tmp_path / "green"
    project.mkdir()
    (project / "pyproject.toml").write_text("[project]\nname='green'\n", encoding="utf-8")
    (project / "test_ok.py").write_text("def test_ok():\n    assert 2 + 2 == 4\n", encoding="utf-8")
    registry, ctx = make_env(settings, cwd=project)

    async def go():
        return await registry.invoke("run_tests", {"path": str(project), "timeout_s": 120}, ctx=ctx)

    result = asyncio.run(go())
    assert result.ok, result.error
    assert result.data["framework"] == "pytest"
    assert result.data["passed_suite"] is True
    assert result.data["passed"] >= 1


def test_run_tests_reports_a_failing_suite(settings, tmp_path: Path):
    project = tmp_path / "red"
    project.mkdir()
    (project / "pyproject.toml").write_text("[project]\nname='red'\n", encoding="utf-8")
    (project / "test_bad.py").write_text("def test_bad():\n    assert 1 == 2\n", encoding="utf-8")
    registry, ctx = make_env(settings, cwd=project)

    async def go():
        return await registry.invoke("run_tests", {"path": str(project), "timeout_s": 120}, ctx=ctx)

    result = asyncio.run(go())
    assert not result.ok
    assert result.data["passed_suite"] is False
    assert result.data["failed"] >= 1


def test_run_tests_with_an_explicit_command(settings, tmp_path: Path):
    project = tmp_path / "custom"
    project.mkdir()
    script = project / "check.py"
    script.write_text("print('CUSTOM-OK')\n", encoding="utf-8")
    registry, ctx = make_env(settings, cwd=project)

    async def go():
        return await registry.invoke(
            "run_tests",
            {"path": str(project), "command": f'& "{sys.executable}" check.py'},
            ctx=ctx,
        )

    result = asyncio.run(go())
    assert result.ok, result.error
    assert "CUSTOM-OK" in result.output


# ---------------------------------------------------------------------------
# persistent shell
# ---------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell is Windows-only")
def test_shell_session_keeps_state_between_calls(settings, tmp_path: Path):
    registry, ctx = make_env(settings, cwd=tmp_path)

    async def go():
        try:
            first = await registry.invoke(
                "shell_session", {"command": "$arcprobe = 41 ; $arcprobe + 1", "timeout_s": 30}, ctx=ctx
            )
            second = await registry.invoke(
                "shell_session", {"command": "$arcprobe + 1", "timeout_s": 30}, ctx=ctx
            )
            return first, second
        finally:
            from arc.tools.session_shell import close_shell_session

            await close_shell_session()

    first, second = asyncio.run(go())
    assert first.ok and "42" in first.data["output"]
    assert second.ok and "42" in second.data["output"], "session state must persist between calls"


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell is Windows-only")
def test_shell_session_reset_clears_state(settings, tmp_path: Path):
    registry, ctx = make_env(settings, cwd=tmp_path)

    async def go():
        try:
            await registry.invoke(
                "shell_session", {"command": "$gone = 'MARKER-ALPHA'", "timeout_s": 30}, ctx=ctx
            )
            reset = await registry.invoke("shell_session", {"command": "x", "reset": True}, ctx=ctx)
            after = await registry.invoke("shell_session", {"command": "$gone", "timeout_s": 30}, ctx=ctx)
            return reset, after
        finally:
            from arc.tools.session_shell import close_shell_session

            await close_shell_session()

    reset, after = asyncio.run(go())
    assert reset.ok
    assert "MARKER-ALPHA" not in (after.data.get("output") or "")


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell is Windows-only")
def test_shell_session_honours_the_working_directory(settings, tmp_path: Path):
    workdir = tmp_path / "workdir"
    workdir.mkdir()
    registry, ctx = make_env(settings, cwd=workdir)

    async def go():
        try:
            return await registry.invoke(
                "shell_session", {"command": "(Get-Location).Path", "timeout_s": 30}, ctx=ctx
            )
        finally:
            from arc.tools.session_shell import close_shell_session

            await close_shell_session()

    result = asyncio.run(go())
    assert result.ok
    assert str(workdir) in result.data["output"]


# ---------------------------------------------------------------------------
# approval carries the diff
# ---------------------------------------------------------------------------


def test_approval_request_includes_a_diff_preview(settings, memory, tmp_path: Path):
    target = tmp_path / "guarded.py"
    target.write_text("retries = 1\n", encoding="utf-8")
    captured: dict[str, object] = {}

    async def prompter(request):
        captured["preview"] = request.preview
        captured["tool"] = request.tool
        return True, "approved"

    bus = EventBus()
    policy = SecurityPolicy(settings)
    broker = ApprovalBroker(settings, store=memory.store, bus=bus, policy=policy, prompter=prompter)
    registry, ctx = make_env(
        settings, cwd=tmp_path, approvals=broker, memory=memory, threshold=Risk.MEDIUM
    )

    async def go():
        return await registry.invoke(
            "code_apply_patch",
            {"path": str(target), "find": "retries = 1", "replace": "retries = 3"},
            ctx=ctx,
        )

    result = asyncio.run(go())
    assert result.ok, result.error
    assert captured["tool"] == "code_apply_patch"
    preview = str(captured["preview"])
    assert "-retries = 1" in preview and "+retries = 3" in preview
    assert "retries = 3" in target.read_text(encoding="utf-8")
