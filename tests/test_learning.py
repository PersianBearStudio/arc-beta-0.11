"""Learning tests: similarity, strategy reuse, lessons and improvement suggestions."""

from __future__ import annotations

import pytest

from arc.learning import (
    derive_lessons,
    goal_signature,
    improvement_suggestions,
    record_mission_experience,
    record_tool_failure,
    render_strategies,
    similar_strategies,
    similarity,
)
from arc.memory import open_memory


class FakeOutcome:
    def __init__(self, title="step", ok=True, error=None, tool="fs_list"):
        self.title = title
        self.ok = ok
        self.error = error
        self.tool = tool


class FakeTask:
    def __init__(self, tool):
        self.tool = tool


class FakePlan:
    def __init__(self, tools):
        self.tasks = [FakeTask(tool) for tool in tools]


class FakeMission:
    def __init__(self, mission_id, goal):
        self.id = mission_id
        self.goal = goal


# ---------------------------------------------------------------------------
# signature and similarity
# ---------------------------------------------------------------------------


def test_goal_signature_is_stable_and_order_insensitive():
    assert goal_signature("tidy the downloads folder") == goal_signature("downloads folder tidy")
    assert goal_signature("tidy downloads") != goal_signature("deploy the website")


def test_similarity_reflects_meaning_over_words():
    assert similarity("organize my downloads folder", "organize downloads folder") > 0.6
    assert similarity("organize my downloads folder", "write a python unit test") < 0.2


# ---------------------------------------------------------------------------
# strategy reuse
# ---------------------------------------------------------------------------


def test_successful_experience_is_offered_for_a_similar_goal(memory):
    mission = FakeMission("msn_1", "clean up the downloads folder")
    plan = FakePlan(["fs_list", "fs_move"])
    outcomes = [FakeOutcome(ok=True), FakeOutcome(ok=True)]

    experience = record_mission_experience(
        memory.store,
        mission=mission,
        plan=plan,
        outcomes=outcomes,
        succeeded=True,
        score=0.95,
        duration_s=12.0,
        cost_usd=0.02,
        tool_calls=2,
        verdict_reason="verified",
    )
    assert experience is not None
    assert set(experience.tools) == {"fs_list", "fs_move"}

    strategies = similar_strategies(memory.store, "organize downloads folder")
    assert strategies, "a near-identical goal must retrieve the strategy"
    assert strategies[0].similarity > 0.3
    assert "fs_list" in strategies[0].tools

    unrelated = similar_strategies(memory.store, "compile a rust binary for release")
    assert unrelated == []


def test_failed_experience_is_not_offered(memory):
    record_mission_experience(
        memory.store,
        mission=FakeMission("msn_2", "delete the old backups"),
        plan=FakePlan(["fs_delete"]),
        outcomes=[FakeOutcome(ok=False, error="permission denied")],
        succeeded=False,
        score=0.1,
        duration_s=3.0,
        cost_usd=0.0,
        tool_calls=1,
    )
    assert similar_strategies(memory.store, "delete old backups") == []


def test_render_strategies_is_prompt_ready():
    from arc.learning import Strategy

    text = render_strategies(
        [
            Strategy(
                experience_id="exp_1",
                goal="tidy downloads",
                strategy="classify by extension then age",
                lessons="ask before deleting",
                score=0.9,
                similarity=0.8,
                tools=["fs_list", "fs_move"],
            )
        ]
    )
    assert "Strategies that worked" in text
    assert "classify by extension" in text
    assert "ask before deleting" in text
    assert render_strategies([]) == ""


# ---------------------------------------------------------------------------
# lessons
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "outcome,expected",
    [
        (FakeOutcome(ok=False, error="not approved (denied)"), "permission"),
        (FakeOutcome(ok=False, error="file does not exist"), "verify the target"),
        (FakeOutcome(ok=False, error="tool timed out after 30s"), "split it into smaller steps"),
        (FakeOutcome(ok=False, error="invalid arguments for fs_read"), "schema"),
    ],
)
def test_derive_lessons_classifies_failures(outcome, expected):
    lesson = derive_lessons([outcome])
    assert expected.lower() in lesson.lower()


def test_derive_lessons_reports_success():
    assert "reuse it" in derive_lessons([FakeOutcome(ok=True)])


# ---------------------------------------------------------------------------
# error patterns and suggestions
# ---------------------------------------------------------------------------


def test_recurring_error_produces_a_suggestion(memory):
    for _ in range(4):
        record_tool_failure(memory.store, tool="shell_run", error="command timed out after 60s")

    patterns = memory.store.recurring_errors(min_occurrences=2)
    assert patterns and patterns[0].error_type == "timeout"

    suggestions = improvement_suggestions(memory.store)
    assert suggestions
    assert suggestions[0]["kind"] == "recurring_error"
    assert "timeout" in suggestions[0]["suggested_fix"]


def test_unreliable_tool_produces_a_suggestion(memory):
    for _ in range(6):
        memory.store.record_tool_call("fs_move", ok=False, error="boom")
    suggestions = improvement_suggestions(memory.store)
    assert any(item["kind"] == "unreliable_tool" for item in suggestions)


def test_no_suggestions_on_a_clean_system(tmp_path, settings):
    service = open_memory(settings)
    try:
        assert improvement_suggestions(service.store) == []
    finally:
        service.store.close()