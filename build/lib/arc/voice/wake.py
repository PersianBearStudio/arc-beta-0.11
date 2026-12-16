"""Wake word matching.

Deliberately simple and honest: normalised substring/phonetic-tolerant matching in
a short window of the opening words. This catches "Arc, ..." and "هی آرک ..." and
does not pretend to be an always-on neural wake-word detector. When ``strict`` is
false it also accepts the wake word anywhere in the first few words, which is how
people actually speak.

A real always-on detector needs a trained keyword model; that is a documented gap,
not something to fake with a threshold on energy.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from arc.util import normalize_for_match

#: Latin variants of the wake word.
DEFAULT_ALIASES = {"arc", "ark", "are see", "a r c"}
#: Persian/Arabic transliterations.
PERSIAN_ALIASES = {"آرک", "ارک", "آر سی", "ار سی", "آر‌سی"}


def _fold(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text or "").casefold()
    folded = (
        folded.replace("\u064a", "\u06cc")
        .replace("\u0643", "\u06a9")
        .replace("\u200c", " ")
        .replace("\u0640", "")
    )
    return re.sub(r"\s+", " ", folded).strip()


@dataclass(slots=True)
class WakeResult:
    matched: bool
    command: str = ""
    confidence: float = 0.0
    matched_alias: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "matched": self.matched,
            "command": self.command,
            "confidence": round(self.confidence, 3),
            "alias": self.matched_alias,
        }


class WakeWordMatcher:
    def __init__(self, wake_word: str = "arc", *, window_words: int = 6, strict: bool = False) -> None:
        self.wake_word = wake_word
        self.window_words = window_words
        self.strict = strict
        alias_set = set(DEFAULT_ALIASES) | set(PERSIAN_ALIASES)
        if wake_word:
            alias_set.add(wake_word.casefold())
        self.aliases = sorted({_fold(alias).replace(" ", "") for alias in alias_set if alias.strip()})

    def match(self, transcript: str) -> WakeResult:
        if not transcript or not transcript.strip():
            return WakeResult(False)
        folded = _fold(transcript)
        words = folded.split()

        # 1. Compact form: handles "arc," / "آرک،" / "a.r.c".
        compact = re.sub(r"[^\w\u0600-\u06FF]", "", folded)
        for alias in self.aliases:
            if compact.startswith(alias):
                remainder = compact[len(alias) :]
                command = self._strip_leading_punct(transcript[len(alias) :] if len(transcript) > len(alias) else "")
                if remainder or command:
                    return WakeResult(True, command or self._tail(transcript), 0.95, alias)
                return WakeResult(True, self._tail(transcript), 0.9, alias)

        # 2. Word-window form: the alias appears among the first N words.
        window = words[: self.window_words]
        for index, word in enumerate(window):
            cleaned = re.sub(r"[^\w\u0600-\u06FF]", "", word)
            if cleaned in self.aliases or any(alias == cleaned for alias in self.aliases):
                command = " ".join(words[index + 1 :]).strip()
                return WakeResult(True, command, 0.8 - index * 0.05, cleaned)

        # 3. Lenient contains (only when not strict and the alias is distinctive).
        if not self.strict:
            for alias in self.aliases:
                if len(alias) >= 3 and alias in compact[:24]:
                    position = normalized_index(transcript, alias)
                    return WakeResult(True, self._tail(transcript, position), 0.6, alias)
        return WakeResult(False)

    def _tail(self, transcript: str, position: int | None = None) -> str:
        if position is None:
            return ""
        return normalize_for_match(transcript[position:])

    @staticmethod
    def _strip_leading_punct(text: str) -> str:
        return re.sub(r"^[\s,.;:!?،؛؟…-]+", "", text).strip()

    def strip(self, transcript: str) -> str:
        """Remove the wake word and return just the command."""
        result = self.match(transcript)
        if not result.matched:
            return transcript.strip()
        return result.command.strip()


def normalized_index(transcript: str, compact_alias: str) -> int:
    """Best-effort offset of the alias in the original transcript."""
    folded = _fold(transcript)
    # Compare on punctuation-stripped characters, then map back approximately.
    stripped_chars: list[int] = []
    for index, character in enumerate(folded):
        if character.isalnum() or "\u0600" <= character <= "\u06FF":
            stripped_chars.append(index)
    target = compact_alias
    for start in range(0, max(0, len(stripped_chars) - len(target)) + 1):
        window = "".join(folded[stripped_chars[start + offset]] for offset in range(len(target)))
        if window == target:
            return stripped_chars[start]
    return 0


__all__ = ["WakeWordMatcher", "WakeResult", "DEFAULT_ALIASES", "PERSIAN_ALIASES"]