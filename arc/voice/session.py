"""The voice conversation loop.

Responsibilities:

* capture an utterance with endpointing (start/stop detection),
* transcribe it,
* hand the text to the kernel and let the mission machinery do its job,
* speak the result, with barge-in so the user can cut the assistant off,
* keep the conversation tied to the same session so spoken and typed turns share
  context, memory and missions.

Echo caveat, stated rather than hidden: barge-in detects the user by microphone
energy. With open speakers, the assistant's own voice can trip it. The detector
therefore ignores the first 500 ms and requires roughly twice the normal threshold.
For reliable barge-in, use headphones or set ``voice.barge_in = false``.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from arc.config import Settings, get_settings
from arc.errors import CapabilityMissing
from arc.events import EventBus, get_event_bus
from arc.logging_setup import get_logger
from arc.runtime import module_available, run_blocking
from arc.types import EventKind
from arc.voice.stt import STTEngine, Transcript, make_stt
from arc.voice.tts import TTSEngine, make_tts
from arc.voice.vad import EndpointDetector, Utterance, rms_energy, trim_silence
from arc.voice.wake import WakeWordMatcher

log = get_logger(__name__)

#: Pre-roll kept so the first syllable is not clipped by endpointing.
PREROLL_MS = 350


@dataclass(slots=True)
class VoiceTurn:
    transcript: Transcript | None
    reply: str
    mission_id: str | None = None
    ok: bool = True
    error: str | None = None
    timings: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "transcript": self.transcript.to_dict() if self.transcript else None,
            "reply": self.reply,
            "mission_id": self.mission_id,
            "ok": self.ok,
            "error": self.error,
            "timings": {key: round(value, 3) for key, value in self.timings.items()},
        }


class VoiceSession:
    def __init__(
        self,
        kernel: Any,
        settings: Settings | None = None,
        *,
        bus: EventBus | None = None,
        stt: STTEngine | None = None,
        tts: TTSEngine | None = None,
    ) -> None:
        self.kernel = kernel
        self.settings = settings or getattr(kernel, "settings", get_settings())
        self.bus = bus or getattr(kernel, "bus", None) or get_event_bus()
        self._stt = stt
        self._tts = tts
        self._matcher = WakeWordMatcher(
            self.settings.voice.wake_word, strict=False
        )
        self._stop = threading.Event()
        self._cancel = threading.Event()
        self._state = "idle"
        self._session_id: str | None = None
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------
    # state
    # ------------------------------------------------------------------

    @property
    def state(self) -> str:
        return self._state

    def _set_state(self, state: str) -> None:
        self._state = state
        self.bus.publish(EventKind.VOICE_STATE, {"state": state})

    @property
    def stt(self) -> STTEngine | None:
        if self._stt is None:
            try:
                self._stt = make_stt(self.settings)
            except CapabilityMissing as exc:
                log.warning("speech-to-text unavailable: %s", exc)
                return None
        return self._stt

    @property
    def tts(self) -> TTSEngine | None:
        if self._tts is None:
            try:
                self._tts = make_tts(self.settings)
            except CapabilityMissing as exc:
                log.warning("text-to-speech unavailable: %s", exc)
                return None
        return self._tts

    def capabilities(self) -> dict[str, Any]:
        return {
            "microphone": module_available("sounddevice"),
            "stt": type(self._stt).__name__ if self._stt else None,
            "tts": type(self._tts).__name__ if self._tts else None,
            "wake_word": self.settings.voice.wake_word,
            "continuous": self.settings.voice.continuous,
            "barge_in": self.settings.voice.barge_in,
            "state": self._state,
        }

    # ------------------------------------------------------------------
    # capture
    # ------------------------------------------------------------------

    async def listen(
        self,
        *,
        timeout_s: float = 15.0,
        expect_wake_word: bool = False,
    ) -> Transcript | None:
        """Capture one utterance and transcribe it."""
        if not module_available("sounddevice"):
            raise CapabilityMissing("voice.input", "pip install sounddevice numpy")
        engine = self.stt
        if engine is None:
            raise CapabilityMissing(
                "voice.input",
                "no speech-to-text engine available (install faster-whisper or configure a provider)",
            )

        self._cancel.clear()
        self._set_state("listening")
        started = time.perf_counter()
        try:
            samples = await run_blocking(self._record_utterance, timeout=timeout_s + 5, cancel=self._cancel)
        finally:
            self._set_state("idle")
        if samples is None or len(samples) == 0:
            return None
        captured = time.perf_counter() - started

        self._set_state("transcribing")
        try:
            utterance = Utterance(samples=samples, sample_rate=self.settings.voice.sample_rate)
            wav = await run_blocking(utterance.to_wav_bytes, timeout=20)
            self.bus.publish(EventKind.VOICE_STATE, {"state": "transcribing"})
            transcript = await engine.transcribe(wav, language=self.settings.voice.stt_language)
        finally:
            self._set_state("idle")

        if expect_wake_word and self.settings.voice.wake_word_enabled:
            match = self._matcher.match(transcript.text)
            if not match.matched:
                log.info("ignored (no wake word): %r", transcript.text[:80])
                return None
            if match.command:
                transcript.text = match.command

        if not transcript.text.strip():
            return None
        self.bus.publish(
            EventKind.TRANSCRIPT,
            {"text": transcript.text, "engine": transcript.engine, "capture_s": round(captured, 2)},
        )
        return transcript

    def _record_utterance(self, *, cancel: threading.Event | None = None) -> Any:
        import numpy as np
        import sounddevice as sd

        voice = self.settings.voice
        detector = EndpointDetector(
            sample_rate=voice.sample_rate,
            frame_ms=30,
            threshold=voice.vad_threshold,
            silence_ms=voice.silence_ms,
            max_utterance_ms=int(voice.max_utterance_s * 1000),
        )
        block = int(voice.sample_rate * 0.03)
        pre_roll: deque = deque(maxlen=max(1, PREROLL_MS // 30))
        captured: list[Any] = []
        started = False
        deadline = time.perf_counter() + voice.max_utterance_s + 5
        try:
            with sd.InputStream(
                samplerate=voice.sample_rate,
                channels=voice.channels,
                dtype="float32",
                blocksize=block,
            ) as stream:
                while time.perf_counter() < deadline:
                    if cancel is not None and cancel.is_set():
                        return None
                    data, _overflow = stream.read(block)
                    mono = data[:, 0] if data.ndim > 1 else data
                    event = detector.feed(mono)
                    if event.kind == "start":
                        started = True
                        captured.extend(pre_roll)
                        pre_roll.clear()
                    if started:
                        captured.append(mono.copy())
                    else:
                        pre_roll.append(mono.copy())
                    if event.kind == "end":
                        break
        except Exception as exc:  # noqa: BLE001
            log.warning("microphone capture failed: %s", exc)
            raise CapabilityMissing("voice.input", f"cannot read the microphone: {exc}") from exc
        if not captured:
            return None
        samples = np.concatenate(captured)
        return trim_silence(samples, sample_rate=voice.sample_rate, threshold=voice.vad_threshold * 0.6)

    # ------------------------------------------------------------------
    # speaking
    # ------------------------------------------------------------------

    async def speak(self, text: str, *, language: str = "", allow_barge_in: bool = True) -> bool:
        engine = self.tts
        if engine is None or not text.strip():
            return False
        voice = self.settings.voice
        voice_id = voice.tts_voice
        if not voice_id:
            voice_id = voice.tts_voice_fa if language.startswith("fa") else voice.tts_voice_en

        self._set_state("speaking")
        speak_task = asyncio.create_task(
            engine.speak(text, language=language or voice.language, voice=voice_id)
        )
        barge_task = None
        if allow_barge_in and voice.barge_in and module_available("sounddevice"):
            barge_task = asyncio.create_task(self._monitor_barge_in(speak_task))
        try:
            await speak_task
            return True
        except CapabilityMissing as exc:
            log.warning("speaking failed: %s", exc)
            return False
        except Exception as exc:  # noqa: BLE001
            log.warning("speaking failed: %s", exc)
            return False
        finally:
            if barge_task is not None:
                barge_task.cancel()
                try:
                    await barge_task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    pass
            self._set_state("idle")

    async def _monitor_barge_in(self, speak_task: asyncio.Task) -> None:
        """Stop speaking when the user starts talking over us."""
        try:
            await asyncio.sleep(0.5)  # ignore our own onset
            while not speak_task.done():
                energy = await run_blocking(_quick_level, self.settings.voice.sample_rate, timeout=3)
                if energy is not None and energy > self.settings.voice.vad_threshold * 2.0:
                    log.info("barge-in detected; interrupting speech")
                    self._tts and self._tts.stop()
                    return
                await asyncio.sleep(0.15)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.debug("barge-in monitor stopped: %s", exc)

    def stop(self) -> None:
        self._stop.set()
        self._cancel.set()
        if self._tts is not None:
            self._tts.stop()

    # ------------------------------------------------------------------
    # turns
    # ------------------------------------------------------------------

    async def converse_once(
        self,
        *,
        session_id: str | None = None,
        speak_reply: bool = True,
        expect_wake_word: bool = False,
        listen_timeout_s: float = 15.0,
    ) -> VoiceTurn:
        self._session_id = session_id or self._session_id
        timings: dict[str, float] = {}
        started = time.perf_counter()

        try:
            transcript = await self.listen(timeout_s=listen_timeout_s, expect_wake_word=expect_wake_word)
        except CapabilityMissing as exc:
            return VoiceTurn(None, "I cannot hear you: " + str(exc), ok=False, error=str(exc))
        timings["listen"] = time.perf_counter() - started
        if transcript is None:
            return VoiceTurn(None, "", ok=True)

        self._set_state("thinking")
        think_started = time.perf_counter()
        try:
            outcome = await self.kernel.handle(transcript.text, session_id=self._session_id)
        except Exception as exc:  # noqa: BLE001
            log.exception("voice turn failed")
            return VoiceTurn(transcript, f"I could not process that: {exc}", ok=False, error=str(exc))
        finally:
            self._set_state("idle")
        timings["think"] = time.perf_counter() - think_started

        self._session_id = outcome.session_id
        reply = outcome.text or ""
        language = "fa" if outcome.intent.language == "fa" else "en"

        if speak_reply and reply:
            speak_started = time.perf_counter()
            await self.speak(reply, language=language)
            timings["speak"] = time.perf_counter() - speak_started

        timings["total"] = time.perf_counter() - started
        return VoiceTurn(
            transcript,
            reply,
            mission_id=outcome.mission.id if outcome.mission else None,
            ok=outcome.ok,
            timings=timings,
        )

    async def run_continuous(self, *, session_id: str | None = None) -> None:
        """Wake-word gated continuous conversation until :meth:`stop` is called."""
        self._stop.clear()
        log.info("continuous voice loop started")
        while not self._stop.is_set():
            try:
                turn = await self.converse_once(
                    session_id=session_id,
                    expect_wake_word=self.settings.voice.wake_word_enabled,
                )
                if turn.transcript is not None:
                    session_id = self._session_id
            except asyncio.CancelledError:
                break
            except Exception as exc:  # noqa: BLE001
                log.warning("voice loop error: %s", exc)
                await asyncio.sleep(0.5)
            await asyncio.sleep(0.1)
        log.info("continuous voice loop stopped")

    async def transcribe_file(self, path: str) -> Transcript | None:
        """Transcribe an existing WAV file (used by tests and the CLI)."""
        engine = self.stt
        if engine is None:
            raise CapabilityMissing("voice.input", "no speech-to-text engine available")

        def _read_file() -> bytes:
            with open(path, "rb") as handle:
                return handle.read()

        data = await run_blocking(_read_file)
        return await engine.transcribe(data, language=self.settings.voice.stt_language)

    async def aclose(self) -> None:
        self.stop()
        if self._tts is not None:
            await self._tts.aclose()


def _quick_level(sample_rate: int) -> float:
    """Sample ~200 ms of microphone energy without endpointing."""
    try:
        import sounddevice as sd

        data = sd.rec(int(sample_rate * 0.2), samplerate=sample_rate, channels=1, dtype="float32")
        sd.wait()
        return rms_energy(data[:, 0] if data.ndim > 1 else data)
    except Exception:  # noqa: BLE001
        return 0.0


__all__ = ["VoiceSession", "VoiceTurn", "PREROLL_MS"]