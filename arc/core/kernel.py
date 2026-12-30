"""The kernel: observe → understand → plan → execute → verify → learn.

This is the only place that knows the whole loop. Everything it calls is a
subsystem with a narrow contract, which is what keeps the loop readable and makes
each phase independently testable.

Design commitments visible in this file:

* **Durable missions.** Every transition is written before the next one starts, so
  an interrupted mission is resumable rather than lost.
* **Bounded autonomy.** Budgets are checked before each step; replans are capped;
  approval decisions can stop a mission mid-flight.
* **No false success.** The user is told "done" only when verification produced
  positive evidence.
* **Strategy reuse.** Prior successful strategies for similar goals are injected
  into the planner prompt, and new outcomes are recorded afterwards.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from arc.config import Settings, get_settings
from arc.core import prompts
from arc.core.executor import ExecutionResult, Executor
from arc.core.observer import Snapshot, observe
from arc.core.planner import Plan, TaskSpec, build_tool_catalog
from arc.core.router import (
    Budget,
    answer_role_for,
    estimate_cost,
    plan_role_for,
    profile_for,
    verify_role_for,
)
from arc.core.understand import Intent, understand
from arc.core.verifier import MissionVerdict, verify_mission
from arc.errors import AllProvidersFailed, ArcError, NoModelAvailable, PlanInvalid
from arc.events import EventBus, get_event_bus
from arc.learning import (
    record_mission_experience,
    record_tool_failure,
    render_strategies,
    similar_strategies,
)
from arc.llm.manager import ModelManager
from arc.llm.types import ChatMessage
from arc.logging_setup import get_logger
from arc.memory import MemoryService, open_memory, session_scope
from arc.memory.models import Mission
from arc.security.approvals import ApprovalBroker
from arc.security.policy import SecurityPolicy
from arc.tools import default_registry
from arc.tools.base import ToolContext
from arc.tools.registry import ToolRegistry
from arc.types import EventKind, IntentKind, MissionStatus, Phase, VerdictKind
from arc.util import truncate

log = get_logger(__name__)


@dataclass(slots=True)
class TurnAttachments:
    """Files the user attached to this turn."""

    text_blocks: list[dict[str, str]] = field(default_factory=list)
    images: list[str] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    #: Every attachment with its on-disk path and kind (text/image/binary).
    files: list[dict[str, str]] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not self.text_blocks and not self.images and not self.files and not self.notes

    def prompt_block(self) -> str:
        if not self.text_blocks and not self.files and not self.notes:
            return ""
        parts: list[str] = ["The user attached these files:"]
        for item in self.files:
            kind = item.get("kind", "")
            line = f"- {item.get('name', 'file')} — path: {item.get('path', '')}"
            if kind == "image":
                line += " (image, attached for vision)"
            elif kind == "binary":
                line += " (binary file, not inlined — inspect it with the shell or python tools)"
            parts.append(line)
        for block in self.text_blocks:
            parts.append(f"\n--- {block.get('name', 'file')} ---\n{block.get('text', '')}")
        for note in self.notes:
            parts.append(f"Note: {note}")
        return "\n".join(parts)

    def to_trace(self) -> dict[str, Any]:
        return {
            "names": self.names,
            "images": len(self.images),
            "texts": len(self.text_blocks),
            "files": self.files,
            "notes": self.notes,
        }


@dataclass(slots=True)
class MissionOutcome:
    session_id: str
    text: str
    intent: Intent
    mission: Mission | None = None
    plan: Plan | None = None
    execution: ExecutionResult | None = None
    verdict: MissionVerdict | None = None
    phase_trace: list[str] = field(default_factory=list)
    #: Model reasoning kept for the transcript, one entry per phase that produced it.
    reasoning: list[dict[str, str]] = field(default_factory=list)
    #: Cumulative manager usage at the start of the turn, for accurate accounting.
    usage_baseline: tuple[int, int] = (0, 0)
    attachments: TurnAttachments | None = None
    duration_s: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    error: str | None = None

    @property
    def ok(self) -> bool:
        if self.intent.kind != IntentKind.MISSION:
            return self.error is None
        return bool(self.verdict and self.verdict.satisfied)

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "text": self.text,
            "ok": self.ok,
            "intent": self.intent.to_dict(),
            "mission": self.mission.to_dict() if self.mission else None,
            "plan": self.plan.to_dict() if self.plan else None,
            "execution": self.execution.to_dict() if self.execution else None,
            "verdict": self.verdict.to_dict() if self.verdict else None,
            "phase_trace": self.phase_trace,
            "duration_s": round(self.duration_s, 2),
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "cost_usd": round(self.cost_usd, 6),
            "error": self.error,
        }


class Kernel:
    """The autonomous agent."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        memory: MemoryService | None = None,
        llm: ModelManager | None = None,
        bus: EventBus | None = None,
        registry: ToolRegistry | None = None,
        approvals: ApprovalBroker | None = None,
        prompters: Any = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.settings.ensure_dirs()
        self.bus = bus or get_event_bus()
        self.memory = memory or open_memory(self.settings)
        self.llm = llm or ModelManager(self.settings, bus=self.bus)
        self.policy = SecurityPolicy(self.settings)
        self.approvals = approvals or ApprovalBroker(
            self.settings, store=self.memory.store, bus=self.bus, policy=self.policy
        )
        self.registry = registry or default_registry(
            settings=self.settings,
            policy=self.policy,
            bus=self.bus,
            memory=self.memory,
            approvals=self.approvals,
            llm=self.llm,
        )
        self._prompters = prompters
        self._cancel_events: dict[str, Any] = {}
        self._last_observation: Snapshot | None = None
        self._last_memory_text: str = ""
        self._last_conversation: list[tuple[str, str]] = []
        self._started = False
        # Proactivity: the kernel's own clock.
        from arc.schedule import Scheduler

        self.scheduler = Scheduler(self, bus=self.bus)
        # The registry hands the scheduler to tools invoked outside a mission
        # (e.g. the tools panel), so schedule tools work everywhere.
        self.registry.scheduler = self.scheduler

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        if self._started:
            return
        import asyncio

        try:
            self.bus.bind_loop(asyncio.get_running_loop())
        except RuntimeError:
            pass
        self._started = True
        await self.memory.embed_pending(limit=50)
        reconciled = self.reconcile_orphans()
        if reconciled:
            log.info("reconciled %s interrupted mission(s)", reconciled)
        await self.scheduler.start()
        try:
            self.apply_cursor_mode(self.settings.cursor.enabled)
        except Exception as exc:  # noqa: BLE001
            log.debug("cursor mode did not start: %s", exc)
        self.bus.publish(
            EventKind.KERNEL_STARTED,
            {
                "tools": len(self.registry),
                "providers": self.llm.provider_ids,
                "memory_backend": self.memory.embeddings.mode,
            },
        )
        log.info("kernel started (%s tools, %s providers)", len(self.registry), len(self.llm.provider_ids))

    async def shutdown(self) -> None:
        try:
            await self.scheduler.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            from arc.tools.session_shell import close_shell_session

            await close_shell_session()
        except Exception:  # noqa: BLE001
            pass
        try:
            from arc.browser import close_browser

            await close_browser()
        except Exception:  # noqa: BLE001
            pass
        try:
            from arc.vision import cursor as cursor_mod

            cursor_mod.get_cursor_controller().disable()
        except Exception:  # noqa: BLE001
            pass
        await self.llm.aclose()
        await self.memory.close()
        self.bus.publish(EventKind.KERNEL_STOPPED, {})
        self._started = False
        log.info("kernel stopped")

    def apply_cursor_mode(self, enabled: bool) -> dict[str, Any]:
        """Turn the visible virtual pointer on or off and mirror it into settings."""
        from arc.vision import cursor as cursor_mod

        enabled = bool(enabled)
        self.settings.cursor.enabled = enabled
        controller = cursor_mod.get_cursor_controller()
        try:
            status = (
                controller.enable(
                    accent=self.settings.cursor.color,
                    glide_ms=self.settings.cursor.glide_ms,
                )
                if enabled
                else controller.disable()
            )
        except Exception as exc:  # noqa: BLE001
            status = {
                "enabled": False,
                "available": cursor_mod.available(),
                "reason": str(exc),
            }
        self.bus.publish(EventKind.CURSOR_STATE, status)
        return status

    # ------------------------------------------------------------------
    # main entry points
    # ------------------------------------------------------------------

    async def handle(
        self,
        user_text: str,
        *,
        session_id: str | None = None,
        stream: bool = False,
        cwd: str | None = None,
        attachments: TurnAttachments | None = None,
        intent: Intent | None = None,
    ) -> MissionOutcome:
        started = time.time()
        store = self.memory.store
        session = store.ensure_session(session_id, title=_title_from(user_text))
        store.add_message(session.id, "user", user_text)
        store.touch_session(session.id)
        self.bus.publish(EventKind.TURN_STARTED, {"text": user_text}, session_id=session.id)

        outcome = MissionOutcome(session_id=session.id, text="", intent=_fallback_intent(user_text))
        outcome.attachments = attachments
        if attachments and attachments.names:
            # Keep the filenames with the mission so the transcript explains itself.
            store.add_message(
                session.id,
                "tool",
                "attached: " + ", ".join(attachments.names),
                meta=attachments.to_trace(),
            )
        if self.llm is not None:
            baseline = self.llm.total_usage
            outcome.usage_baseline = (baseline.prompt_tokens, baseline.completion_tokens)

        try:
            if intent is None:
                intent = await self._phase_understand(session.id, user_text, outcome, cwd=cwd)
            else:
                # The streaming path already observed, recalled and understood this turn.
                # Reuse that instead of paying for a second observe + recall + model call.
                outcome.phase_trace.extend([Phase.OBSERVE.value, Phase.UNDERSTAND.value])
                self.bus.publish(
                    EventKind.PHASE_CHANGED, {"phase": Phase.OBSERVE.value}, session_id=session.id
                )
                self.bus.publish(
                    EventKind.PHASE_CHANGED, {"phase": Phase.UNDERSTAND.value}, session_id=session.id
                )
                self.bus.publish(
                    EventKind.PHASE_CHANGED,
                    {"phase": Phase.UNDERSTAND.value, "done": True, "intent": intent.to_dict()},
                    session_id=session.id,
                )
            outcome.intent = intent

            if not (intent.kind == IntentKind.MISSION or intent.needs_tools):
                outcome.text = await self._phase_answer(
                    session.id, user_text, intent, outcome, stream=stream
                )
                self._finish_turn(session.id, outcome, reply=outcome.text)
                outcome.duration_s = time.time() - started
                return outcome

            await self._phase_mission(session.id, user_text, intent, outcome, cwd=cwd)
            # Mission replies must be persisted too. Without this the answer only
            # existed as a live event and vanished the moment the transcript was
            # reloaded from the database.
            self._finish_turn(session.id, outcome, reply=outcome.text)

        except NoModelAvailable as exc:
            outcome.error = f"no model is configured: {exc}"
            outcome.text = (
                "I have no model configured, so I cannot reason about this yet. "
                "Set an OpenAI-compatible endpoint in `.env` (ARC_PROVIDER__BASE_URL, "
                "ARC_PROVIDER__API_KEY, ARC_PROVIDER__MODEL) or in `config/arc.toml`, "
                "then run `python -m arc doctor` to confirm the connection."
            )
            self._abort_mission(outcome, outcome.text)
            self._finish_turn(session.id, outcome, reply=outcome.text)
        except PlanInvalid as exc:
            problems = "; ".join(exc.problems[:4])
            outcome.error = f"the planner could not produce a valid plan: {problems}"
            outcome.text = (
                "I could not turn that into a workable plan, so I did not start. "
                f"The specific problem was: {problems}"
            )
            self._abort_mission(outcome, str(outcome.error))
            self._finish_turn(session.id, outcome, reply=outcome.text)
        except ArcError as exc:
            outcome.error = str(exc)
            outcome.text = f"I could not complete that: {exc}"
            self._abort_mission(outcome, str(exc))
            self._finish_turn(session.id, outcome, reply=outcome.text)
        except Exception as exc:  # noqa: BLE001
            log.exception("kernel turn failed")
            outcome.error = f"{type(exc).__name__}: {exc}"
            outcome.text = (
                "Something went wrong while working on that. The failure was logged with a trace; "
                f"the short version is: {type(exc).__name__}: {exc}"
            )
            self._abort_mission(outcome, str(outcome.error))
            self._finish_turn(session.id, outcome, reply=outcome.text)

        outcome.duration_s = time.time() - started
        return outcome

    async def stream_turn(
        self,
        user_text: str,
        *,
        session_id: str | None = None,
        cwd: str | None = None,
    ) -> AsyncIterator[str]:
        """Yield assistant text as it is produced (conversational turns only)."""
        store = self.memory.store
        session = store.ensure_session(session_id, title=_title_from(user_text))
        store.add_message(session.id, "user", user_text)
        observation = await observe(cwd=cwd)
        memory_text = await self.memory.recall_context(
            user_text, extra_scopes=[session_scope(session.id)]
        )
        conversation = [(m.role, m.content) for m in store.recent_messages(session.id, turns=6)]
        session = store.get_session(session.id)
        if session is not None and session.summary:
            memory_text = (
                f"What you already know about this conversation:\n{session.summary}\n\n{memory_text}"
            ).strip()
        intent = await understand(
            self.llm,
            user_text=user_text,
            observation=observation.data,
            memory_text=memory_text,
            conversation=conversation,
            session_id=session.id,
            cursor_mode=self.settings.cursor.enabled,
        )
        if intent.kind == IntentKind.MISSION or intent.needs_tools:
            # Reuse the observation, recall and understanding we just computed instead of
            # making handle() do all of it a second time.
            self._last_observation = observation
            self._last_memory_text = memory_text
            self._last_conversation = conversation
            outcome = await self.handle(
                user_text, session_id=session.id, cwd=cwd, intent=intent
            )
            yield outcome.text
            return
        collected: list[str] = []
        async for token in self._answer_tokens(
            session.id, user_text, intent, memory_text, observation, conversation
        ):
            collected.append(token)
            yield token
        text = "".join(collected).strip()
        store.add_message(session.id, "assistant", text)

    # ------------------------------------------------------------------
    # phase 1-2: observe, understand
    # ------------------------------------------------------------------

    async def _phase_understand(
        self, session_id: str, user_text: str, outcome: MissionOutcome, *, cwd: str | None = None
    ) -> Intent:
        outro = outcome
        obs = await observe(cwd=cwd)
        outro.phase_trace.append(Phase.OBSERVE.value)
        self.bus.publish(
            EventKind.PHASE_CHANGED, {"phase": Phase.OBSERVE.value, "snapshot": obs.summary},
            session_id=session_id,
        )
        store = self.memory.store
        store.add_observation(
            "environment", obs.summary, data=obs.data, session_id=session_id
        )

        memory_text = await self.memory.recall_context(
            user_text, extra_scopes=[session_scope(session_id)]
        )
        conversation = [(m.role, m.content) for m in store.recent_messages(session_id, turns=6)]
        session = store.get_session(session_id)
        if session is not None and session.summary:
            # The conversation's own memory: what has happened in *this* chat.
            memory_text = (
                f"What you already know about this conversation:\n{session.summary}\n\n{memory_text}"
            ).strip()
        attachment_block = ""
        if outcome.attachments is not None and not outcome.attachments.empty:
            attachment_block = truncate(outcome.attachments.prompt_block(), 12_000)
            memory_text = f"{attachment_block}\n\n{memory_text}".strip()
        outro.phase_trace.append(Phase.UNDERSTAND.value)
        self.bus.publish(
            EventKind.PHASE_CHANGED, {"phase": Phase.UNDERSTAND.value}, session_id=session_id
        )
        understanding_reasoning: list[str] = []

        def _on_understanding_reasoning(chunk: str) -> None:
            understanding_reasoning.append(chunk)
            self.bus.publish(
                EventKind.REASONING, {"text": chunk, "phase": "understand"}, session_id=session_id
            )

        intent = await understand(
            self.llm,
            user_text=user_text,
            observation=obs.data,
            memory_text=memory_text,
            conversation=conversation,
            session_id=session_id,
            cursor_mode=self.settings.cursor.enabled,
            on_reasoning=_on_understanding_reasoning,
        )
        if understanding_reasoning:
            outcome.reasoning.append(
                {"phase": "understand", "text": "".join(understanding_reasoning)[:4_000]}
            )
        self.bus.publish(
            EventKind.PHASE_CHANGED,
            {"phase": Phase.UNDERSTAND.value, "done": True, "intent": intent.to_dict()},
            session_id=session_id,
        )
        self._last_observation = obs
        self._last_memory_text = memory_text
        self._last_conversation = conversation
        return intent

    # ------------------------------------------------------------------
    # conversational answer
    # ------------------------------------------------------------------

    def _answer_messages(
        self,
        session_id: str,
        user_text: str,
        intent: Intent,
        memory_text: str,
        obs: Snapshot | None,
        conversation: list[tuple[str, str]],
        attachments: TurnAttachments | None = None,
    ) -> list[ChatMessage]:
        system = prompts.ANSWER_SYSTEM
        if self.settings.cursor.enabled:
            system = system + prompts.CURSOR_MODE
        sections: list[str] = []
        attachments_block = ""
        if attachments is not None and not attachments.empty:
            attachments_block = attachments.prompt_block()
        if memory_text:
            sections.append(memory_text)
        if attachments_block:
            sections.append(attachments_block)
        if obs is not None:
            sections.append(prompts.observation_block(obs.data))
        if conversation:
            sections.append(prompts.conversation_block(conversation))
        if intent.ambiguity:
            sections.append(f"Note: the request may be ambiguous — {intent.ambiguity}")
        messages = [ChatMessage.system(system)]
        if sections:
            messages.append(ChatMessage.system("\n\n".join(sections)))
        images = list(attachments.images) if attachments is not None else []
        messages.append(ChatMessage.user(user_text, images=images) if images else ChatMessage.user(user_text))
        return messages

    async def _phase_answer(
        self,
        session_id: str,
        user_text: str,
        intent: Intent,
        outcome: MissionOutcome,
        *,
        stream: bool,
    ) -> str:
        if self.llm is None:
            if intent.reply.strip():
                text = intent.reply.strip()
                self.bus.publish(
                    EventKind.ASSISTANT_MESSAGE, {"text": text}, session_id=session_id
                )
                return text
            return "I have no model configured, so I cannot answer that yet."

        obs = getattr(self, "_last_observation", None)
        memory_text = getattr(self, "_last_memory_text", "")
        conversation = getattr(self, "_last_conversation", [])
        messages = self._answer_messages(
            session_id, user_text, intent, memory_text, obs, conversation,
            attachments=outcome.attachments,
        )

        # UI-only phase: the answer is being written now. It is deliberately not added
        # to the stored trace, so the transcript keeps its canonical six phases.
        self.bus.publish(EventKind.PHASE_CHANGED, {"phase": "answer"}, session_id=session_id)

        if stream:
            collected: list[str] = []
            reasoning: list[str] = []
            async for token in self._stream_answer(messages, session_id, intent, reasoning_sink=reasoning):
                collected.append(token)
            text = "".join(collected).strip()
            if reasoning:
                outcome.reasoning.append({"phase": "answer", "text": "".join(reasoning)[:4_000]})
        else:
            try:
                result = await self.llm.chat(
                    messages,
                    role=answer_role_for(intent.complexity),
                    temperature=0.4,
                    max_tokens=4_000,
                    reasoning_effort="high",
                    session_id=session_id,
                )
            except AllProvidersFailed as exc:
                return f"I could not reach a model to answer that. {exc}"
            text = result.text.strip()
            outcome.tokens_in += result.usage.prompt_tokens
            outcome.tokens_out += result.usage.completion_tokens
            if result.reasoning:
                outcome.reasoning.append({"phase": "answer", "text": result.reasoning[:4_000]})
            self.bus.publish(
                EventKind.ASSISTANT_MESSAGE,
                {"text": text, "model": result.model, "provider": result.provider},
                session_id=session_id,
            )
        return text

    async def _stream_answer(
        self,
        messages: list[ChatMessage],
        session_id: str,
        intent: Intent,
        reasoning_sink: list[str] | None = None,
    ) -> AsyncIterator[str]:
        try:
            async for chunk in self.llm.stream(
                messages,
                role=answer_role_for(intent.complexity),
                temperature=0.4,
                max_tokens=4_000,
                reasoning_effort="high",
                session_id=session_id,
            ):
                if chunk.done:
                    break
                if chunk.reasoning:
                    if reasoning_sink is not None:
                        reasoning_sink.append(chunk.reasoning)
                    # Live "thinking", shown collapsibly in the transcript.
                    self.bus.publish(
                        EventKind.REASONING,
                        {"text": chunk.reasoning, "phase": "answer"},
                        session_id=session_id,
                    )
                if chunk.text:
                    self.bus.publish(EventKind.TOKEN, {"text": chunk.text}, session_id=session_id)
                    yield chunk.text
        except AllProvidersFailed as exc:
            yield f"I could not reach a model to answer that. {exc}"

    async def _answer_tokens(
        self,
        session_id: str,
        user_text: str,
        intent: Intent,
        memory_text: str,
        obs: Snapshot,
        conversation: list[tuple[str, str]],
        attachments: TurnAttachments | None = None,
    ) -> AsyncIterator[str]:
        if intent.reply.strip():
            yield intent.reply.strip()
            return
        messages = self._answer_messages(
            session_id, user_text, intent, memory_text, obs, conversation, attachments=attachments
        )
        async for token in self._stream_answer(messages, session_id, intent):
            yield token

    # ------------------------------------------------------------------
    # phase 3-6: the mission
    # ------------------------------------------------------------------

    async def _phase_mission(
        self,
        session_id: str,
        user_text: str,
        intent: Intent,
        outcome: MissionOutcome,
        *,
        cwd: str | None = None,
    ) -> None:
        store = self.memory.store
        profile = profile_for(intent.complexity)
        mission = store.create_mission(
            goal=intent.goal or user_text,
            session_id=session_id,
            kind=intent.kind.value,
            intent=intent.kind.value,
            complexity=intent.complexity,
            model_role=plan_role_for(intent.complexity),
            context={
                "user_text": user_text,
                "constraints": intent.constraints,
                "entities": intent.entities,
                "cwd": str(Path(cwd).expanduser().resolve()) if cwd else str(Path.cwd().resolve()),
            },
            status=MissionStatus.PLANNING,
        )
        outcome.mission = mission
        store.set_mission_status(mission.id, MissionStatus.RUNNING)
        self.bus.publish(
            EventKind.MISSION_CREATED, mission.to_dict(), session_id=session_id, mission_id=mission.id
        )

        budget = Budget.from_settings(self.settings.loop)
        budget.max_tool_calls = min(budget.max_tool_calls, int(profile["max_tool_calls"]))
        ctx = self._tool_context(session_id, mission.id, cwd=cwd)
        cancel_event = ctx.cancel_event
        assert cancel_event is not None
        self._cancel_events[mission.id] = cancel_event

        observation = getattr(self, "_last_observation", None)
        memory_text = getattr(self, "_last_memory_text", "")
        conversation = getattr(self, "_last_conversation", [])

        strategies = similar_strategies(store, mission.goal, k=3)
        strategy_text = render_strategies(strategies)
        catalog = build_tool_catalog(self.registry)

        all_outcomes: list = []
        max_replans = min(int(profile["max_replans"]), self.settings.loop.max_replans)
        replans = 0
        problems: list[str] = []
        verdict: MissionVerdict | None = None
        plan: Plan | None = None
        direct_answer = ""

        while True:
            # -- plan ---------------------------------------------------
            outcome.phase_trace.append(Phase.PLAN.value)
            self.bus.publish(
                EventKind.PHASE_CHANGED, {"phase": Phase.PLAN.value, "replan": replans > 0},
                session_id=session_id, mission_id=mission.id,
            )
            plan_reasoning: list[str] = []

            def _on_plan_reasoning(chunk: str, sink: list[str] = plan_reasoning) -> None:
                sink.append(chunk)
                self.bus.publish(
                    EventKind.REASONING,
                    {"text": chunk, "phase": "plan"},
                    session_id=session_id,
                    mission_id=mission.id,
                )

            plan = await self._make_plan(
                goal=mission.goal,
                constraints=intent.constraints,
                observation=observation.data if observation else {},
                tools=catalog,
                memory_text=memory_text,
                strategies=strategy_text,
                conversation=conversation,
                max_tasks=int(profile["max_tasks"]),
                role=plan_role_for(intent.complexity),
                problems=problems,
                session_id=session_id,
                cursor_mode=self.settings.cursor.enabled,
                on_reasoning=_on_plan_reasoning,
            )
            outcome.plan = plan

            if plan_reasoning:
                outcome.reasoning.append({"phase": "plan", "text": "".join(plan_reasoning)[:4_000]})
            elif plan.reasoning:
                outcome.reasoning.append({"phase": "plan", "text": plan.reasoning})
                self.bus.publish(
                    EventKind.REASONING,
                    {"text": plan.reasoning, "phase": "plan"},
                    session_id=session_id,
                    mission_id=mission.id,
                )

            if plan.is_empty:
                reason = plan.rationale or "the goal cannot be achieved with the available tools"
                store.update_mission(
                    mission.id, plan=plan.to_dict(), rationale=reason, replans=replans
                )
                store.set_mission_status(mission.id, MissionStatus.FAILED, error=reason)
                outcome.verdict = MissionVerdict(
                    kind=VerdictKind.FAILED, reason=reason, source="planner"
                )
                outcome.text = await self._finalize(
                    mission, plan, all_outcomes or [], outcome.verdict, session_id,
                    extra_note=reason, reasoning_sink=outcome.reasoning,
                )
                outcome.error = reason
                return

            # -- persist tasks ------------------------------------------
            task_ids = self._persist_tasks(mission, plan, offset=len(all_outcomes))
            store.update_mission(
                mission.id,
                plan=plan.to_dict(),
                rationale=plan.rationale,
                replans=replans,
                phase=Phase.EXECUTE.value,
            )
            self.bus.publish(
                EventKind.PLAN_READY,
                {"mission_id": mission.id, "plan": plan.to_dict(), "replan": replans > 0},
                session_id=session_id, mission_id=mission.id,
            )

            # -- execute ------------------------------------------------
            # The model drives: it picks each next action from the *real* result of
            # the previous one. Executing a graph drawn before the first observation
            # is what made one bad argument cancel every downstream step.
            outcome.phase_trace.append(Phase.EXECUTE.value)
            self.bus.publish(
                EventKind.PHASE_CHANGED, {"phase": Phase.EXECUTE.value},
                session_id=session_id, mission_id=mission.id,
            )
            executor = Executor(
                registry=self.registry,
                ctx=ctx,
                llm=self.llm,
                settings=self.settings,
                budget=budget,
                mission_id=mission.id,
                complexity=intent.complexity,
                bus=self.bus,
                persist=lambda task_id, fields: store.update_task(task_id, **fields),
                on_usage=lambda result: self._account_usage(mission, budget, result),
                max_attempts=1 + self.settings.loop.tool_retry,
                verify_steps=self.settings.loop.step_verify,
            )

            def _add_task(index: int, spec: Any) -> str:
                task = store.add_task(
                    mission.id,
                    spec.title,
                    seq=len(all_outcomes) + index,
                    description=spec.description,
                    tool=spec.tool,
                    args=spec.args,
                )
                return task.id

            observation_text = ""
            if observation is not None:
                observation_text = str(
                    observation.data.get("summary")
                    or observation.data.get("description")
                    or json.dumps(observation.data, ensure_ascii=False, default=str)
                )[:2_000]
            if self.settings.loop.native_tools:
                execution = await executor.execute_native(
                    goal=mission.goal,
                    tool_specs=self.registry.specs(),
                    constraints=intent.constraints,
                    observation=observation_text,
                    memory=memory_text,
                    role=answer_role_for(intent.complexity),
                    next_task_id=_add_task,
                    max_steps=int(profile["max_tool_calls"]),
                    plan=plan,
                )
            elif self.settings.loop.adaptive_planning:
                execution = await executor.execute_adaptive(
                    goal=mission.goal,
                    tool_catalog=catalog,
                    constraints=intent.constraints,
                    observation=observation_text,
                    memory=memory_text,
                    role=answer_role_for(intent.complexity),
                    next_task_id=_add_task,
                    max_steps=int(profile["max_tool_calls"]),
                )
            else:
                execution = await executor.run(plan.tasks, task_ids, goal=mission.goal)
            outcome.execution = execution
            all_outcomes.extend(execution.outcomes)
            if execution.reasoning:
                outcome.reasoning.extend(execution.reasoning)
            try:
                store.accumulate_mission_usage(
                    mission.id,
                    tool_calls=sum(1 for item in execution.outcomes if item.tool),
                    iterations=len(execution.outcomes),
                )
            except Exception:  # noqa: BLE001
                pass
            for failed in [o for o in execution.outcomes if not o.ok and o.error]:
                record_tool_failure(
                    store, tool=failed.tool or "reasoning", error=failed.error or "", mission_id=mission.id
                )

            if (
                not execution.outcomes
                and execution.stop_kind == "finish"
                and execution.answer.strip()
            ):
                # The model answered directly without calling a tool — for example
                # it needs a clarification from the user. That is a real reply, not
                # a failed mission with "nothing was attempted".
                direct_answer = execution.answer.strip()
                verdict = MissionVerdict(
                    kind=VerdictKind.SATISFIED,
                    reason="answered directly without tool steps",
                    source="rule",
                )
                outcome.verdict = verdict
                break

            if execution.cancelled:
                store.set_mission_status(mission.id, MissionStatus.CANCELLED, error="cancelled by user")
                outcome.verdict = MissionVerdict(
                    kind=VerdictKind.FAILED, reason="mission cancelled", source="system"
                )
                outcome.text = await self._finalize(
                    mission, plan, all_outcomes, outcome.verdict, session_id,
                    reasoning_sink=outcome.reasoning,
                )
                return
            if execution.budget_exhausted:
                store.set_mission_status(mission.id, MissionStatus.FAILED, error=execution.stopped_reason)
                outcome.verdict = MissionVerdict(
                    kind=VerdictKind.FAILED, reason=execution.stopped_reason, source="budget"
                )
                outcome.text = await self._finalize(
                    mission, plan, all_outcomes, outcome.verdict, session_id,
                    reasoning_sink=outcome.reasoning,
                )
                return

            # -- verify -------------------------------------------------
            outcome.phase_trace.append(Phase.VERIFY.value)
            self.bus.publish(
                EventKind.PHASE_CHANGED, {"phase": Phase.VERIFY.value},
                session_id=session_id, mission_id=mission.id,
            )
            verdict = await verify_mission(
                self.llm,
                goal=mission.goal,
                success_criteria=plan.success_criteria,
                steps=[item.to_dict() for item in execution.outcomes],
                observation=observation.data if observation else None,
                role=verify_role_for(intent.complexity),
                session_id=session_id,
            )
            outcome.verdict = verdict
            if verdict.reasoning:
                outcome.reasoning.append({"phase": "verify", "text": verdict.reasoning[:4_000]})
                self.bus.publish(
                    EventKind.REASONING,
                    {"text": verdict.reasoning, "phase": "verify"},
                    session_id=session_id,
                    mission_id=mission.id,
                )
            store.update_mission(mission.id, phase=Phase.VERIFY.value)

            if verdict.satisfied or verdict.kind == VerdictKind.NEEDS_APPROVAL:
                break
            if verdict.kind in {VerdictKind.REPLAN, VerdictKind.RETRY} and replans < max_replans:
                replans += 1
                failed_steps = [
                    f"step {item.index} ({item.title}) was {item.status}: {(item.error or item.result or '')[:200]}"
                    for item in execution.outcomes
                    if not item.ok
                ]
                problems = [
                    f"the previous attempt was rejected: {verdict.reason}",
                    verdict.replan_hint or "add a step that reads the result back and proves it",
                    *failed_steps[:4],
                    *[f"evidence: {line}" for line in verdict.evidence[:4]],
                ]
                log.info("replanning mission %s (attempt %s): %s", mission.id, replans, verdict.reason[:160])
                continue
            break

        # -- learn + report ---------------------------------------------
        outcome.phase_trace.append(Phase.LEARN.value)
        self.bus.publish(
            EventKind.PHASE_CHANGED, {"phase": Phase.LEARN.value},
            session_id=session_id, mission_id=mission.id,
        )
        self._learn(mission, plan, all_outcomes, verdict, budget)

        status = (
            MissionStatus.COMPLETED
            if verdict is not None and verdict.satisfied
            else (
                MissionStatus.PAUSED
                if verdict is not None and verdict.kind == VerdictKind.NEEDS_APPROVAL
                else MissionStatus.FAILED
            )
        )
        store.set_mission_status(
            mission.id,
            status,
            error=None if status == MissionStatus.COMPLETED else (verdict.reason if verdict else None),
        )
        outcome.text = await self._finalize(
            mission, plan, all_outcomes, verdict, session_id,
            reasoning_sink=outcome.reasoning, direct_text=direct_answer,
        )
        refreshed = store.get_mission(mission.id)
        if refreshed is not None:
            outcome.mission = refreshed
        outcome.tokens_in = budget.tokens_in
        outcome.tokens_out = budget.tokens_out
        outcome.cost_usd = budget.cost_usd
        self._cancel_events.pop(mission.id, None)
        self.bus.publish(
            EventKind.MISSION_FINISHED,
            {
                "mission_id": mission.id,
                "status": status.value,
                "verdict": verdict.to_dict() if verdict else None,
                "duration_s": round(time.time() - (mission.started_at or time.time()), 2),
            },
            session_id=session_id, mission_id=mission.id,
        )

    async def _make_plan(self, **kwargs: Any) -> Plan:
        from arc.core.planner import plan as make_plan

        problems = kwargs.pop("problems", [])
        try:
            return await make_plan(self.llm, problems=problems, **kwargs)
        except PlanInvalid as first:
            log.info("plan rejected: %s", first.problems)
            # The retry goes straight to the fast (no-thinking) path: one slow
            # attempt is already spent, and the user is waiting.
            try:
                return await make_plan(self.llm, problems=first.problems, skip_stream=True, **kwargs)
            except PlanInvalid as second:
                raise PlanInvalid(second.problems, raw=second.raw) from second

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    def _tool_context(self, session_id: str, mission_id: str, *, cwd: str | None = None) -> ToolContext:
        import asyncio
        from pathlib import Path

        # Always absolute: tools anchor relative arguments here, so an unresolved
        # relative path would silently nest directories.
        working = Path(cwd).expanduser().resolve() if cwd else Path.cwd().resolve()
        return ToolContext(
            settings=self.settings,
            policy=self.policy,
            bus=self.bus,
            memory=self.memory,
            approvals=self.approvals,
            llm=self.llm,
            scheduler=self.scheduler,
            session_id=session_id,
            mission_id=mission_id,
            cwd=working,
            artifacts_dir=self.settings.artifacts_dir,
            cancel_event=asyncio.Event(),
        )

    def _persist_tasks(self, mission: Mission, plan: Plan, *, offset: int) -> list[str]:
        store = self.memory.store
        task_ids: list[str] = []
        for index, spec in enumerate(plan.tasks):
            task = store.add_task(
                mission.id,
                spec.title,
                seq=offset + index,
                description=spec.description,
                tool=spec.tool,
                args=spec.args,
                depends_on=[offset + dependency if dependency >= 0 else dependency for dependency in spec.depends_on],
                acceptance=spec.acceptance,
            )
            task_ids.append(task.id)
        return task_ids

    def _account_usage(self, mission: Mission, budget: Budget, result: Any) -> None:
        cost = 0.0
        try:
            resolved = self.settings.resolve_ref(f"{result.provider}/{result.model}")
            if resolved:
                cost = estimate_cost(result.usage, resolved[1])
        except Exception:  # noqa: BLE001
            cost = 0.0
        budget.spend(
            tokens_in=result.usage.prompt_tokens,
            tokens_out=result.usage.completion_tokens,
            cost_usd=cost,
        )
        try:
            self.memory.store.accumulate_mission_usage(
                mission.id,
                tokens_in=result.usage.prompt_tokens,
                tokens_out=result.usage.completion_tokens,
                cost_usd=cost,
            )
        except Exception:  # noqa: BLE001
            pass

    def _learn(
        self,
        mission: Mission,
        plan: Plan | None,
        outcomes: Sequence[Any],
        verdict: MissionVerdict | None,
        budget: Budget,
    ) -> None:
        if plan is None:
            return
        total = len(outcomes) or 1
        done = sum(1 for outcome in outcomes if getattr(outcome, "ok", False))
        score = done / total
        if verdict is not None and verdict.satisfied:
            score = max(score, 0.75)
        elif verdict is not None and verdict.kind == VerdictKind.FAILED:
            score = min(score, 0.4)
        record_mission_experience(
            self.memory.store,
            mission=mission,
            plan=plan,
            outcomes=outcomes,
            succeeded=bool(verdict and verdict.satisfied),
            score=score,
            duration_s=budget.elapsed_s,
            cost_usd=budget.cost_usd,
            tool_calls=budget.tool_calls,
            verdict_reason=verdict.reason if verdict else "",
        )

    async def _finalize(
        self,
        mission: Mission,
        plan: Plan | None,
        outcomes: Sequence[Any],
        verdict: MissionVerdict | None,
        session_id: str,
        *,
        extra_note: str = "",
        reasoning_sink: list[dict[str, str]] | None = None,
        direct_text: str = "",
    ) -> str:
        steps = [outcome.to_dict() for outcome in outcomes]
        if direct_text:
            # The model already wrote the reply itself (a finish decision with no
            # tool steps). Re-summarising it would only paraphrase the answer.
            text = direct_text
            self.bus.publish(
                EventKind.PHASE_CHANGED, {"phase": "answer"}, session_id=session_id, mission_id=mission.id
            )
            self.bus.publish(
                EventKind.TOKEN, {"text": text}, session_id=session_id, mission_id=mission.id
            )
        elif self.llm is None:
            text = _fallback_report(mission, steps, verdict, extra_note)
        else:
            body = [
                f"Mission goal:\n{mission.goal}",
                f"Declared success criteria:\n{(plan.success_criteria if plan else '') or '(none)'}",
                "Steps:",
                prompts.steps_block(steps),
                f"Verifier verdict: {verdict.kind.value if verdict else 'not verified'}\n{verdict.reason if verdict else ''}",
            ]
            if extra_note:
                body.append(f"Note from the planner:\n{extra_note}")
            messages = [
                ChatMessage.system(prompts.SUMMARY_SYSTEM),
                ChatMessage.user("\n\n".join(body)),
            ]
            # Stream the report so the mission answer types out like every other
            # reply. Only if that yields nothing do we fall back to a plain call and
            # finally to a static report — the answer always arrives.
            text = await self._stream_summary(
                messages,
                session_id=session_id,
                mission_id=mission.id,
                reasoning_sink=reasoning_sink,
            )
            if not text:
                for attempt in range(2):
                    try:
                        result = await self.llm.chat(
                            messages,
                            role="fast",
                            temperature=0.3,
                            max_tokens=2_000,
                            reasoning_effort="none",
                            session_id=session_id,
                            mission_id=mission.id,
                        )
                        text = result.text.strip()
                        if text:
                            break
                    except Exception as exc:  # noqa: BLE001
                        log.warning("could not generate the mission summary (attempt %s): %s", attempt + 1, exc)
            if not text:
                text = _fallback_report(mission, steps, verdict, extra_note)

        self.memory.store.update_mission(mission.id, summary=truncate(text, 4_000))
        return text

    async def _stream_summary(
        self,
        messages: list[ChatMessage],
        *,
        session_id: str,
        mission_id: str,
        reasoning_sink: list[dict[str, str]] | None = None,
    ) -> str:
        """Stream a mission report, publishing each token as it arrives."""
        collected: list[str] = []
        reasoning_collected: list[str] = []
        self.bus.publish(
            EventKind.PHASE_CHANGED, {"phase": "answer"}, session_id=session_id, mission_id=mission_id
        )
        try:
            async for chunk in self.llm.stream(
                messages,
                role="fast",
                temperature=0.3,
                max_tokens=2_000,
                reasoning_effort="none",
                session_id=session_id,
                mission_id=mission_id,
            ):
                if chunk.done:
                    break
                if chunk.reasoning:
                    reasoning_collected.append(chunk.reasoning)
                    self.bus.publish(
                        EventKind.REASONING,
                        {"text": chunk.reasoning, "phase": "answer"},
                        session_id=session_id,
                        mission_id=mission_id,
                    )
                if chunk.text:
                    collected.append(chunk.text)
                    self.bus.publish(
                        EventKind.TOKEN,
                        {"text": chunk.text},
                        session_id=session_id,
                        mission_id=mission_id,
                    )
        except Exception as exc:  # noqa: BLE001 - streaming must never lose the answer
            log.warning("could not stream the mission summary: %s", exc)
        if reasoning_collected and reasoning_sink is not None:
            reasoning_sink.append({"phase": "answer", "text": "".join(reasoning_collected)[:4_000]})
        return "".join(collected).strip()

    def _abort_mission(self, outcome: MissionOutcome, reason: str) -> None:
        """Mark a mission failed when an exception interrupted it mid-flight."""
        mission = outcome.mission
        if mission is None:
            return
        try:
            current = self.memory.store.get_mission(mission.id)
            if current is not None and not current.status_enum.is_terminal:
                self.memory.store.set_mission_status(
                    mission.id, MissionStatus.FAILED, error=truncate(reason, 2_000)
                )
            refreshed = self.memory.store.get_mission(mission.id)
            if refreshed is not None:
                outcome.mission = refreshed
        except Exception as exc:  # noqa: BLE001
            log.warning("could not mark mission %s as failed: %s", mission.id, exc)

    def _finish_turn(self, session_id: str, outcome: MissionOutcome, *, reply: str) -> None:
        store = self.memory.store
        # Attribute every model call made during this turn, including planning and
        # verification, which the span accounting alone would miss.
        if self.llm is not None:
            total = self.llm.total_usage
            outcome.tokens_in = max(outcome.tokens_in, total.prompt_tokens - outcome.usage_baseline[0])
            outcome.tokens_out = max(
                outcome.tokens_out, total.completion_tokens - outcome.usage_baseline[1]
            )
        trace = self._build_trace(outcome)
        message = store.add_message(
            session_id,
            "assistant",
            reply,
            mission_id=outcome.mission.id if outcome.mission else None,
            model=self._model_label(),
            tokens_in=outcome.tokens_in,
            tokens_out=outcome.tokens_out,
            meta={"trace": trace} if trace else {},
        )
        self.bus.publish(
            EventKind.ASSISTANT_STORED,
            {
                "message_id": message.id,
                "text": reply,
                "model": message.model,
                "tokens_in": outcome.tokens_in,
                "tokens_out": outcome.tokens_out,
                "created_at": message.created_at,
                "trace": trace,
            },
            session_id=session_id,
            mission_id=outcome.mission.id if outcome.mission else None,
        )
        self.bus.publish(
            EventKind.TURN_FINISHED,
            {"ok": outcome.ok, "error": outcome.error, "duration_s": round(outcome.duration_s, 2)},
            session_id=session_id,
        )
        # Per-conversation memory, updated in the background so the reply is not delayed.
        if self.settings.memory.auto_summarize:
            try:
                asyncio.create_task(self._maybe_summarize(session_id))
            except RuntimeError:
                pass

    def _model_label(self) -> str:
        try:
            candidates = self.settings.candidates_for("reasoning") or self.settings.candidates_for("fast")
            if candidates:
                provider, model = candidates[0]
                return model.id
        except Exception:  # noqa: BLE001
            pass
        return ""

    def _build_trace(self, outcome: MissionOutcome) -> dict[str, Any]:
        """Everything the turn did, shaped for the transcript."""
        trace: dict[str, Any] = {
            "phases": list(outcome.phase_trace),
            "duration_s": round(outcome.duration_s, 2),
            "model": self._model_label(),
            "usage": {
                "in": outcome.tokens_in,
                "out": outcome.tokens_out,
                "cost_usd": round(outcome.cost_usd, 6),
            },
        }
        if outcome.reasoning:
            trace["reasoning"] = outcome.reasoning

        if outcome.plan is not None:
            trace["plan"] = {
                "rationale": outcome.plan.rationale,
                "success_criteria": outcome.plan.success_criteria,
                "tasks": [
                    {
                        "title": task.title,
                        "tool": task.tool,
                        "description": task.description,
                        "acceptance": task.acceptance,
                    }
                    for task in outcome.plan.tasks
                ],
            }
        if outcome.execution is not None:
            trace["steps"] = [
                {
                    "title": step.title,
                    "description": step.description,
                    "tool": step.tool,
                    "args": step.args,
                    "status": step.status,
                    "result": step.result[:2_000],
                    "error": step.error,
                    "duration_ms": round(step.duration_ms, 1),
                    "attempts": step.attempts,
                }
                for step in outcome.execution.outcomes
            ]
            artifacts: list[dict[str, Any]] = []
            for step in outcome.execution.outcomes:
                for artifact in step.artifacts:
                    path = str(artifact.get("path") or "")
                    artifacts.append(
                        {
                            "kind": artifact.get("kind") or "file",
                            "label": artifact.get("label") or Path(path).name or "artifact",
                            "path": path,
                        }
                    )
            if artifacts:
                trace["artifacts"] = artifacts[:12]
        if outcome.verdict is not None:
            trace["verdict"] = {
                "kind": outcome.verdict.kind.value,
                "reason": outcome.verdict.reason[:400],
                "evidence": outcome.verdict.evidence[:4],
            }
        if outcome.intent is not None:
            trace["intent"] = {"kind": outcome.intent.kind.value, "goal": outcome.intent.goal[:300]}
        return trace

    async def _maybe_summarize(self, session_id: str) -> None:
        """Give every conversation its own compact memory.

        A chat-scoped note plus the session summary means recall inside a
        conversation is anchored to that conversation, while durable facts still go
        to global memory through the memory tools.
        """
        try:
            store = self.memory.store
            count = store.message_count(session_id)
            if count < 4 or count % 4 != 0:
                return
            if self.llm is None:
                return
            recent = store.recent_messages(session_id, turns=8)
            if not recent:
                return
            transcript = "\n".join(f"{m.role}: {m.content[:500]}" for m in recent)
            prompt = (
                "Summarise this conversation for its own memory. Keep only what is needed "
                "to continue it later: the user's goal, decisions made, facts learned about "
                "their machine or preferences, and anything left unfinished. "
                "Write at most 120 words, in the user's language, no preamble.\n\n" + transcript
            )
            result = await self.llm.chat(
                [ChatMessage.user(prompt)],
                role="fast",
                temperature=0.2,
                max_tokens=400,
                session_id=session_id,
            )
            summary = (result.text or "").strip()
            if not summary:
                return
            store.set_session_summary(session_id, summary)
            await self.memory.remember(
                summary,
                kind="summary",
                scope=session_scope(session_id),
                title="Conversation summary",
                salience=0.6,
                source="agent",
                index=False,
            )
            self.bus.publish(
                EventKind.LOG,
                {"level": "debug", "message": "conversation memory updated"},
                session_id=session_id,
            )
        except Exception as exc:  # noqa: BLE001 - memory upkeep must never break a turn
            log.debug("session summary skipped: %s", exc)

    # ------------------------------------------------------------------
    # crash recovery
    # ------------------------------------------------------------------

    def reconcile_orphans(self, *, older_than_s: float = 0.0) -> int:
        """Close the books on work interrupted by a crash.

        A mission left RUNNING belongs to a process that no longer exists. Leaving it
        as "running" makes the UI lie and blocks nothing from resuming it, so it is
        marked PAUSED with the reason — resumable, and honest.
        """
        store = self.memory.store
        reconciled = 0
        for mission in store.unfinished_missions(limit=50):
            if mission.status in {
                MissionStatus.COMPLETED.value,
                MissionStatus.FAILED.value,
                MissionStatus.CANCELLED.value,
            }:
                continue
            age = time.time() - (mission.updated_at or mission.created_at or time.time())
            if older_than_s and age < older_than_s:
                continue
            if mission.id in self._cancel_events:
                continue  # genuinely running in this process
            store.set_mission_status(
                mission.id,
                MissionStatus.PAUSED,
                error="interrupted before it finished; resume it to continue",
            )
            reconciled += 1
        # Approvals nobody can answer any more must not look pending forever.
        try:
            for approval in store.pending_approvals():
                if approval.expires_at and approval.expires_at < time.time():
                    store.decide_approval(
                        approval.id, "timeout", reason="expired while the kernel was stopped"
                    )
        except Exception:  # noqa: BLE001
            pass
        return reconciled

    # ------------------------------------------------------------------
    # control
    # ------------------------------------------------------------------

    def cancel(self, mission_id: str) -> bool:
        event = self._cancel_events.get(mission_id)
        if event is None:
            return False
        event.set()
        return True

    def pause(self, mission_id: str) -> bool:
        return self.cancel(mission_id)

    async def cancel_all(self) -> int:
        count = 0
        for event in list(self._cancel_events.values()):
            event.set()
            count += 1
        return count

    async def resume(self, mission_id: str) -> MissionOutcome | None:
        """Continue a mission that was interrupted or paused."""
        store = self.memory.store
        mission = store.get_mission(mission_id)
        if mission is None:
            return None
        tasks = store.tasks_for_mission(mission_id)
        if not tasks:
            return None
        if mission.status_enum.is_terminal:
            return None

        outcome = MissionOutcome(
            session_id=mission.session_id or "",
            text="",
            intent=Intent(
                kind=IntentKind.MISSION, goal=mission.goal,
                complexity=mission.complexity,
            ),
        )
        outcome.mission = mission
        session_id = mission.session_id or store.ensure_session().id
        budget = Budget.from_settings(self.settings.loop)
        ctx = self._tool_context(session_id, mission_id)
        self._cancel_events[mission_id] = ctx.cancel_event
        store.set_mission_status(mission_id, MissionStatus.RUNNING)

        specs = [
            TaskSpec(
                title=task.title,
                description=task.description,
                tool=task.tool,
                args=task.args,
                depends_on=[int(dep) for dep in task.depends_on if str(dep).lstrip("-").isdigit()],
                acceptance=task.acceptance,
            )
            for task in tasks
        ]
        statuses = [task.status for task in tasks]
        executor = Executor(
            registry=self.registry, ctx=ctx, llm=self.llm, settings=self.settings,
            budget=budget, mission_id=mission_id, complexity=mission.complexity, bus=self.bus,
            persist=lambda task_id, fields: store.update_task(task_id, **fields),
            on_usage=lambda result: self._account_usage(mission, budget, result),
            max_attempts=1 + self.settings.loop.tool_retry,
        )
        execution = await executor.run(
            specs, [task.id for task in tasks], goal=mission.goal, existing_statuses=statuses
        )
        outcome.execution = execution
        verdict = await verify_mission(
            self.llm, goal=mission.goal, success_criteria="", steps=[o.to_dict() for o in execution.outcomes],
            role="reasoning", session_id=session_id,
        )
        outcome.verdict = verdict
        self._learn(mission, None, execution.outcomes, verdict, budget)
        status = MissionStatus.COMPLETED if verdict.satisfied else MissionStatus.FAILED
        store.set_mission_status(mission_id, status)
        outcome.text = await self._finalize(
            mission, None, execution.outcomes, verdict, session_id, reasoning_sink=outcome.reasoning
        )
        self._cancel_events.pop(mission_id, None)
        return outcome

    def status(self) -> dict[str, Any]:
        return {
            "app": self.settings.app_name,
            "version": self.settings.version,
            "started": self._started,
            "tools": len(self.registry),
            "providers": self.llm.provider_ids,
            "memory": self.memory.embeddings.describe(),
            "active_missions": len(self._cancel_events),
            "security": {
                "approval_threshold": self.policy.security.approval_threshold.value,
                "pending_approvals": len(self.approvals.pending()),
            },
            "cursor": self._cursor_status(),
        }

    def _cursor_status(self) -> dict[str, Any]:
        try:
            from arc.vision import cursor as cursor_mod

            return cursor_mod.get_cursor_controller().status()
        except Exception:  # noqa: BLE001
            return {"enabled": False, "available": False}

    def capability_report(self) -> dict[str, Any]:
        from arc.doctor import capability_report

        return capability_report(self)


def _title_from(text: str) -> str:
    cleaned = " ".join((text or "").split())
    return truncate(cleaned, 60) if cleaned else "New session"


def _fallback_intent(text: str) -> Intent:
    return Intent(kind=IntentKind.CHAT, goal=text, source="fallback", complexity="simple")


def _fallback_report(
    mission: Mission, steps: list[dict[str, Any]], verdict: MissionVerdict | None, note: str
) -> str:
    lines = [f"Mission: {mission.goal}"]
    for step in steps:
        status = step.get("status")
        title = step.get("title")
        detail = step.get("result") or step.get("error") or ""
        detail = " ".join(str(detail).split())[:200]
        marker = "✓" if status == "done" else ("✗" if status == "failed" else "–")
        lines.append(f"{marker} {title}: {detail}")
    if verdict is not None:
        lines.append(f"Verdict: {verdict.kind.value} — {verdict.reason}")
    if note:
        lines.append(note)
    return "\n".join(lines)


__all__ = ["Kernel", "MissionOutcome"]
