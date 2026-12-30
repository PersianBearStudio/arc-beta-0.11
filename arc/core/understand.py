"""Understand: turn a message into a classified intent and a real goal.

The model is asked for a strict JSON shape. When it cannot be reached or returns
garbage, a rule-based fallback still classifies action-shaped requests as missions —
degraded, but never silently wrong. The intent records which path produced it.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from arc.core import prompts
from arc.llm.json_utils import coerce_bool, coerce_list, coerce_str, extract_json_object
from arc.llm.types import ChatMessage
from arc.logging_setup import get_logger
from arc.types import IntentKind

log = get_logger(__name__)

#: Verbs that indicate the user wants something *done*, in English and Persian.
_ACTION_VERBS = (
    r"\b(create|make|build|write|delete|remove|move|rename|copy|open|launch|run|execute|"
    r"install|uninstall|download|upload|search|find|list|check|fix|update|change|set|"
    r"organi[sz]e|clean|sort|rename|convert|extract|compress|send|open|close|start|stop|"
    r"restart|kill|commit|push|pull|clone|deploy|refactor|test|debug)\b"
)
_ACTION_VERBS_FA = (
    r"(بساز|درست کن|پاک کن|حذف کن|منتقل کن|تغییر نام|کپی کن|باز کن|اجرا کن|نصب کن|"
    r"حذف نصب|دانلود کن|آپلود کن|جستجو کن|جست‌وجو کن|پیدا کن|لیست کن|بررسی کن|درست کن|"
    r"به‌روزرسانی کن|تنظیم کن|مرتب کن|تمیز کن|تبدیل کن|استخراج کن|فشرده کن|بفرست|"
    r"ببند|شروع کن|متوقف کن|ری‌استارت|بکش|کامیت کن|پوش کن|کلون کن|تست کن|دیباگ کن)"
)

_QUESTION_MARKERS = (
    r"^\s*(what|who|when|where|why|how|which|is|are|can|could|should|do|does|did)\b",
    r"^\s*(چی|چیه|چه|کی|کجا|چرا|چطور|چگونه|آیا|کدام|چند)\b",
)

_GREETING = re.compile(
    r"^\s*(hi|hello|hey|thanks|thank you|ok|okay|سلام|درود|ممنون|مرسی|سپاس|باشه|خوبی)\b",
    re.IGNORECASE,
)


@dataclass(slots=True)
class Intent:
    kind: IntentKind
    goal: str
    constraints: list[str] = field(default_factory=list)
    entities: list[str] = field(default_factory=list)
    complexity: str = "moderate"
    needs_tools: bool = False
    ambiguity: str = ""
    reply: str = ""
    confidence: float = 0.5
    source: str = "model"  # model | heuristic
    raw: dict[str, Any] = field(default_factory=dict)
    language: str = ""

    @property
    def is_action(self) -> bool:
        return self.kind == IntentKind.MISSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind.value,
            "goal": self.goal,
            "constraints": self.constraints,
            "entities": self.entities,
            "complexity": self.complexity,
            "needs_tools": self.needs_tools,
            "ambiguity": self.ambiguity,
            "confidence": self.confidence,
            "source": self.source,
            "language": self.language,
        }


async def understand(
    llm: Any,
    *,
    user_text: str,
    observation: dict[str, Any] | None = None,
    memory_text: str = "",
    conversation: list[tuple[str, str]] | None = None,
    session_id: str | None = None,
    cursor_mode: bool = False,
    on_reasoning: Callable[[str], None] | None = None,
) -> Intent:
    text = (user_text or "").strip()
    if not text:
        return Intent(kind=IntentKind.CHAT, goal="", reply="", source="heuristic", confidence=1.0)

    if llm is None:
        return _heuristic(text)

    system = prompts.UNDERSTAND_SYSTEM + (prompts.CURSOR_MODE if cursor_mode else "")
    parts = [
        system,
        prompts.observation_block(observation or {}),
        prompts.memory_block(memory_text),
        prompts.conversation_block(conversation or []),
        f"User message:\n{text}",
    ]
    messages = [ChatMessage.system(parts[0]), ChatMessage.user("\n\n".join(parts[1:]))]

    # Stream the classification first: the model's thinking is forwarded live while
    # it decides what the request is, and the collected text is parsed as JSON. If
    # the stream yields nothing usable, fall through to the escalating JSON call.
    streamed_reasoning = False

    def _forward(chunk: str) -> None:
        nonlocal streamed_reasoning
        streamed_reasoning = True
        if on_reasoning is not None:
            on_reasoning(chunk)

    try:
        collected: list[str] = []
        async for chunk in llm.stream(
            messages, role="fast", temperature=0.0, max_tokens=2_000, session_id=session_id,
        ):
            if chunk.done:
                break
            if chunk.reasoning:
                _forward(chunk.reasoning)
            if chunk.text:
                collected.append(chunk.text)
        parsed = extract_json_object("".join(collected))
        if parsed is not None:
            return _from_payload(parsed, text)
    except Exception as exc:  # noqa: BLE001
        log.debug("streaming understanding failed (%s); falling back to JSON call", exc)

    try:
        # No explicit reasoning_effort: the configured model effort wins. Forcing a
        # level here made thinking-heavy models spend the whole JSON budget on hidden
        # reasoning and return nothing (three 20s attempts before falling back).
        parsed, result = await llm.complete_json(
            messages, role="fast", temperature=0.0, max_tokens=1200, session_id=session_id,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("understanding call failed (%s); using heuristics", exc)
        return _heuristic(text)

    if parsed is None:
        log.warning("understanding returned unparseable output; using heuristics")
        fallback = _heuristic(text)
        fallback.raw = {"raw_text": (result.text or "")[:1_000]}
        return fallback

    if not streamed_reasoning and result.reasoning:
        _forward(result.reasoning)
    return _from_payload(parsed, text)


def _from_payload(payload: dict[str, Any], text: str) -> Intent:
    kind_raw = coerce_str(payload.get("kind") or "question").lower()
    try:
        kind = IntentKind(kind_raw)
    except ValueError:
        kind = IntentKind.QUESTION

    complexity = coerce_str(payload.get("complexity") or "moderate").lower()
    if complexity not in {"simple", "moderate", "complex"}:
        complexity = "moderate"

    goal = coerce_str(payload.get("goal")) or text
    reply = coerce_str(payload.get("reply"))
    needs_tools = coerce_bool(payload.get("needs_tools"), default=False)

    # A mission with no reply and no goal is contradictory; trust the text.
    if kind == IntentKind.MISSION and not goal.strip():
        goal = text

    return Intent(
        kind=kind,
        goal=goal.strip(),
        constraints=[str(item).strip() for item in coerce_list(payload.get("constraints")) if str(item).strip()],
        entities=[str(item).strip() for item in coerce_list(payload.get("entities")) if str(item).strip()],
        complexity=complexity,
        needs_tools=needs_tools or kind == IntentKind.MISSION,
        ambiguity=coerce_str(payload.get("ambiguity")),
        reply=reply,
        confidence=0.85,
        source="model",
        raw=payload,
        language=_guess_language(text),
    )


def _heuristic(text: str) -> Intent:
    language = _guess_language(text)
    lowered = text.casefold()
    if _GREETING.match(text) and len(text) < 40:
        return Intent(kind=IntentKind.CHAT, goal=text, reply="", source="heuristic",
                      confidence=0.4, language=language)

    has_action = bool(re.search(_ACTION_VERBS, lowered, re.IGNORECASE)) or bool(
        re.search(_ACTION_VERBS_FA, text)
    )
    has_question = any(re.search(pattern, text, re.IGNORECASE) for pattern in _QUESTION_MARKERS)

    if has_action and not text.rstrip().endswith("?"):
        return Intent(
            kind=IntentKind.MISSION,
            goal=text,
            complexity=_guess_complexity(text),
            needs_tools=True,
            source="heuristic",
            confidence=0.45,
            language=language,
        )
    return Intent(
        kind=IntentKind.QUESTION if has_question or has_action else IntentKind.CHAT,
        goal=text,
        needs_tools=False,
        complexity="simple",
        source="heuristic",
        confidence=0.35,
        language=language,
    )


def _guess_complexity(text: str) -> str:
    lowered = text.casefold()
    markers = (
        "then", "after that", "and then", "steps", "plan", "project", "build", "refactor",
        "organize", "organise", "every", "each", "all files", "multiple",
        "سپس", "بعدش", "مرحله", "پروژه", "بساز", "همه", "همه‌ی", "چند",
    )
    if any(marker in lowered for marker in markers):
        return "complex"
    if len(text) > 160 or text.count(",") >= 3:
        return "moderate"
    return "simple"


def _guess_language(text: str) -> str:
    persian = len(re.findall(r"[\u0600-\u06FF]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    if persian > latin:
        return "fa"
    return "en"


__all__ = ["Intent", "understand"]