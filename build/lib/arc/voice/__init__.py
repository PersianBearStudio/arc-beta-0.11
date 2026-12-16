"""Voice: speech in, speech out, wake word, endpointing, barge-in."""

from __future__ import annotations

from arc.voice.session import VoiceSession, VoiceTurn
from arc.voice.stt import (
    ApiSTT,
    LocalSTT,
    STTEngine,
    Transcript,
    make_stt,
)
from arc.voice.stt import available_engines as stt_engines
from arc.voice.tts import (
    ApiTTS,
    CompositeTTS,
    EdgeTTS,
    SapiTTS,
    TTSEngine,
    Voice,
    make_tts,
)
from arc.voice.tts import available_engines as tts_engines
from arc.voice.vad import EndpointDetector, Utterance, VadEvent, VadState, trim_silence
from arc.voice.wake import WakeResult, WakeWordMatcher

__all__ = [
    "VoiceSession",
    "VoiceTurn",
    "STTEngine",
    "Transcript",
    "make_stt",
    "stt_engines",
    "ApiSTT",
    "LocalSTT",
    "TTSEngine",
    "Voice",
    "make_tts",
    "tts_engines",
    "ApiTTS",
    "SapiTTS",
    "EdgeTTS",
    "CompositeTTS",
    "EndpointDetector",
    "Utterance",
    "VadEvent",
    "VadState",
    "trim_silence",
    "WakeWordMatcher",
    "WakeResult",
]