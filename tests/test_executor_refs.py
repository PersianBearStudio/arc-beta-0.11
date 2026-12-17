"""Step-output references.

The planner cites earlier results as ``{{INDEX.field}}``. The executor must substitute the
real value; before this existed, ``{{0.result.path}}`` reached the tool as a literal string
and every multi-step task that passed a path or an element failed with "image not found".
"""

from __future__ import annotations

import asyncio

import pytest

from arc.core.executor import Executor, UnresolvedReference, resolve_refs
from arc.core.planner import TaskSpec
from arc.core.router import Budget
from arc.tools.base import ToolResult


def _ns():
    return {
        0: {
            "result": {"path": "C:/shots/a.png"},
            "path": "C:/shots/a.png",
            "artifacts": [{"path": "C:/shots/a.png"}],
            "output": "saved",
        },
        1: {"result": {"best": {"name": "Five", "rect": [1, 2, 3, 4]}}},
    }


def test_resolve_refs_typed_and_embedded():
    ns = _ns()
    assert resolve_refs("{{0.result.path}}", ns) == "C:/shots/a.png"
    assert resolve_refs("{{0.path}}", ns) == "C:/shots/a.png"
    assert resolve_refs("{{steps[0].result.path}}", ns) == "C:/shots/a.png"
    assert resolve_refs("{{1.result.best}}", ns) == {"name": "Five", "rect": [1, 2, 3, 4]}
    assert resolve_refs({"before": "{{0.result.path}}", "n": 1}, ns) == {
        "before": "C:/shots/a.png",
        "n": 1,
    }
    assert resolve_refs("prefix {{0.result.path}}", ns) == "prefix C:/shots/a.png"


def test_resolve_refs_rejects_unknown():
    with pytest.raises(UnresolvedReference):
        resolve_refs("{{9.result.path}}", _ns())


def test_validator_accepts_deferred_reference():
    # A {{N.field}} citation is a string now but an integer later; plan validation must not
    # reject the plan for it. A genuine wrong-typed literal is still rejected.
    from arc.tools.validate import validate

    schema = {"type": "object", "properties": {"window_handle": {"type": "integer"}}}
    assert validate({"window_handle": "{{1.result.best.hwnd}}"}, schema) == []
    assert validate({"window_handle": "not-a-number"}, schema)


class _Ctx:
    cancel_event = None
    session_id = "s"
    task_id = None


class _Registry:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    async def invoke(self, name, args, ctx=None):  # noqa: ANN001
        self.calls.append((name, dict(args)))
        return ToolResult.success("ok C:/shots/b.png", data={"path": "C:/shots/b.png"})


def test_executor_substitutes_previous_step_path():
    registry = _Registry()
    executor = Executor(
        registry=registry,
        ctx=_Ctx(),
        llm=None,
        settings=None,
        budget=Budget(),
        mission_id="m",
        verify_steps=False,
    )
    specs = [
        TaskSpec(title="capture", tool="screen_capture", args={}),
        TaskSpec(
            title="diff",
            tool="screen_diff",
            args={"before": "{{0.result.path}}", "after": "{{0.result.path}}"},
            depends_on=[0],
        ),
    ]
    result = asyncio.run(executor.run(specs, ["t0", "t1"], goal="g"))
    assert [outcome.status for outcome in result.outcomes] == ["done", "done"]
    assert registry.calls[1][0] == "screen_diff"
    assert registry.calls[1][1]["before"] == "C:/shots/b.png"


def test_executor_reports_an_unresolvable_reference():
    registry = _Registry()
    executor = Executor(
        registry=registry,
        ctx=_Ctx(),
        llm=None,
        settings=None,
        budget=Budget(),
        mission_id="m",
        verify_steps=False,
    )
    specs = [TaskSpec(title="diff", tool="screen_diff", args={"before": "{{4.result.path}}"})]
    result = asyncio.run(executor.run(specs, ["t0"], goal="g"))
    assert result.outcomes[0].status == "failed"
    assert "could not be resolved" in (result.outcomes[0].error or "")
    assert registry.calls == []


# ---------------------------------------------------------------------------
# automatic argument repair
# ---------------------------------------------------------------------------


class _Usage:
    prompt_tokens = 5
    completion_tokens = 5


class _FakeResult:
    usage = _Usage()


class _RepairLLM:
    def __init__(self) -> None:
        self.calls = 0

    async def complete_json(self, messages, **kwargs):  # noqa: ANN001
        self.calls += 1
        return {"before": "C:/shots/a.png", "after": "C:/shots/a.png"}, _FakeResult()


class _RepairRegistry:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def require(self, name):  # noqa: ANN001
        from types import SimpleNamespace

        return SimpleNamespace(
            parameters={
                "type": "object",
                "properties": {"before": {"type": "string"}, "after": {"type": "string"}},
            },
            description="compare two screenshots",
        )

    async def invoke(self, name, args, ctx=None):  # noqa: ANN001
        self.calls.append((name, dict(args)))
        if name == "screen_capture":
            return ToolResult.success("saved", data={"path": "C:/shots/a.png"})
        if "before_cursor_test" in str(args.get("before", "")):
            return ToolResult.failure("image not found: before_cursor_test")
        return ToolResult.success("changed 3%", data={"ratio": 0.03})


def test_executor_repairs_bad_arguments_once():
    registry = _RepairRegistry()
    llm = _RepairLLM()
    executor = Executor(
        registry=registry,
        ctx=_Ctx(),
        llm=llm,
        settings=None,
        budget=Budget(),
        mission_id="m",
        verify_steps=False,
        max_attempts=2,
    )
    specs = [
        TaskSpec(title="capture", tool="screen_capture", args={}),
        TaskSpec(
            title="diff",
            tool="screen_diff",
            args={"before": "before_cursor_test", "after": "after"},
            depends_on=[0],
        ),
    ]
    result = asyncio.run(executor.run(specs, ["t0", "t1"], goal="g"))
    assert [outcome.status for outcome in result.outcomes] == ["done", "done"]
    assert llm.calls == 1, "the model should be asked to repair exactly once"
    # capture, failed diff, repaired diff
    assert [name for name, _ in registry.calls] == ["screen_capture", "screen_diff", "screen_diff"]
    assert registry.calls[-1][1]["before"] == "C:/shots/a.png"