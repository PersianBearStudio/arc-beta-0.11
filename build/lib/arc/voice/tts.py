"""Text to speech.

Two engines, both real:

* **SAPI** — Windows' built-in voices through ``pyttsx3``. Runs in a dedicated
  worker thread because COM requires a stable apartment and because synthesis blocks.
* **API** — any OpenAI-compatible ``/audio/speech`` endpoint, decoded as WAV and
  played with ``sounddevice``.

Persian vs English voice selection is explicit: Windows only speaks Persian if a
Persian voice is installed, and if it is not we say so rather than reading Persian
text with an English phonemiser and calling it success.
"""

from __future__ import annotations

import asyncio
import io
import queue
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from arc.errors import CapabilityMissing
from arc.logging_setup import get_logger
from arc.runtime import module_available, run_blocking, try_import

log = get_logger(__name__)


@dataclass(slots=True)
class Voice:
    id: str
    name: str
    languages: list[str]
    gender: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "languages": self.languages, "gender": self.gender}


class TTSEngine(ABC):
    name: str = "abstract"

    @abstractmethod
    async def speak(self, text: str, *, language: str = "", voice: str = "") -> bool:
        """Speak the text. Returns False when it could not."""

    @abstractmethod
    def stop(self) -> None:
        """Interrupt playback immediately (barge-in)."""

    def voices(self) -> list[Voice]:
        return []

    def supports(self, language: str) -> bool:
        """Whether this engine can render the given language plausibly."""
        return True

    async def aclose(self) -> None:
        return None


# ---------------------------------------------------------------------------
# SAPI
# ---------------------------------------------------------------------------


class SapiTTS(TTSEngine):
    """Windows SAPI5 through pyttsx3, on a dedicated thread."""

    name = "sapi"

    def __init__(self, *, rate: int = 175, volume: float = 1.0) -> None:
        self.rate = rate
        self.volume = max(0.0, min(1.0, volume))
        self._jobs: queue.Queue[tuple[str, str, str, Any]] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._engine: Any = None
        self._ready = threading.Event()
        self._speaking = threading.Event()
        self._failure: str | None = None
        self._support_cache: dict[str, bool] = {}
        self._lock = threading.Lock()

    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._worker, name="arc-sapi", daemon=True)
            self._thread.start()
        # COM init is normally instant; a long wait means something is wedged, and a
        # wedged voice engine must not stall a reply.
        self._ready.wait(timeout=4.0)

    def _worker(self) -> None:
        try:
            import pyttsx3

            engine = pyttsx3.init()
            engine.setProperty("rate", int(self.rate))
            engine.setProperty("volume", float(self.volume))
            self._engine = engine
            self._ready.set()
        except Exception as exc:  # noqa: BLE001
            self._failure = str(exc)
            self._ready.set()
            log.error("SAPI initialisation failed: %s", exc)
            return

        while True:
            job = self._jobs.get()
            if job is None:
                break
            text, voice, language, done = job
            try:
                engine = self._engine
                if engine is None:
                    raise RuntimeError(self._failure or "no engine")
                try:
                    engine.setProperty("rate", int(self.rate))
                    engine.setProperty("volume", float(self.volume))
                    if voice:
                        engine.setProperty("voice", voice)
                    elif language:
                        selected = _pick_sapi_voice(engine, language)
                        if selected:
                            engine.setProperty("voice", selected)
                except Exception as exc:  # noqa: BLE001
                    log.debug("voice property failed: %s", exc)
                self._speaking.set()
                engine.say(text)
                engine.runAndWait()
            except Exception as exc:  # noqa: BLE001
                log.warning("SAPI speak failed: %s", exc)
            finally:
                self._speaking.clear()
                if isinstance(done, dict) and "event" in done:
                    done["event"].set()

    async def speak(self, text: str, *, language: str = "", voice: str = "") -> bool:
        if not text.strip():
            return True
        if not module_available("pyttsx3"):
            raise CapabilityMissing("voice.output", "pip install pyttsx3")
        await run_blocking(self._ensure_thread, timeout=10)
        if self._engine is None:
            raise CapabilityMissing(
                "voice.output", self._failure or "Windows SAPI could not be initialised"
            )
        event = threading.Event()
        self._jobs.put((text, voice, language, {"event": event}))
        # Bound the wait by the amount of text, so a wedged SAPI engine cannot hang
        # the kernel for minutes. ~12 characters per second is conservative.
        budget = max(20.0, len(text) / 12.0 + 10.0)
        deadline = time.monotonic() + budget
        while time.monotonic() < deadline:
            if event.is_set():
                return True
            await asyncio.sleep(0.05)
        log.warning("SAPI did not finish speaking within %.0fs; interrupting", budget)
        self.stop()
        return False

    def stop(self) -> None:
        engine = self._engine
        if engine is not None:
            try:
                engine.stop()
            except Exception:  # noqa: BLE001
                pass

    def voices(self) -> list[Voice]:
        try:
            self._ensure_thread()
            engine = self._engine
            if engine is None:
                return []
            return _enumerate_sapi_voices(engine)
        except Exception as exc:  # noqa: BLE001
            log.debug("cannot enumerate SAPI voices: %s", exc)
            return []

    @property
    def speaking(self) -> bool:
        return self._speaking.is_set()

    def supports(self, language: str) -> bool:
        """True when an installed SAPI voice speaks this language.

        Windows ships English voices by default, so stating this honestly is what
        lets the composite engine route Persian to a Persian-capable voice instead
        of reading it with an English phonemiser.

        The answer is cached: starting the SAPI engine to enumerate voices is slow
        enough that doing it on every utterance is visible to the user.
        """
        if not language:
            return True
        primary = language.split("-")[0].lower()
        cached = self._support_cache.get(primary)
        if cached is not None:
            return cached
        available = False
        for voice in self.voices():
            for code in voice.languages:
                if code.lower().startswith(primary) or primary in voice.name.lower():
                    available = True
                    break
            if available:
                break
        self._support_cache[primary] = available
        return available

    async def aclose(self) -> None:
        self.stop()
        try:
            self._jobs.put(None)  # type: ignore[arg-type]
        except Exception:  # noqa: BLE001
            pass


def _enumerate_sapi_voices(engine: Any) -> list[Voice]:
    out: list[Voice] = []
    for item in engine.getProperty("voices") or []:
        languages = []
        for language in getattr(item, "languages", []) or []:
            if isinstance(language, bytes):
                languages.append(language.decode("utf-8", "replace"))
            else:
                languages.append(str(language))
        out.append(
            Voice(
                id=str(getattr(item, "id", "")),
                name=str(getattr(item, "name", "")),
                languages=languages,
                gender=str(getattr(item, "gender", "") or ""),
            )
        )
    return out


def list_sapi_voices_isolated() -> list[Voice]:
    """Enumerate voices without leaving a persistent engine thread behind.

    A probe must not hold a SAPI5 engine: the real voice session creates its own, and
    two live engines on separate threads contend and wedge each other.
    """
    try:
        import pyttsx3

        engine = pyttsx3.init()
        try:
            return _enumerate_sapi_voices(engine)
        finally:
            try:
                engine.stop()
            except Exception:  # noqa: BLE001
                pass
    except Exception as exc:  # noqa: BLE001
        log.debug("isolated SAPI enumeration failed: %s", exc)
        return []


def _pick_sapi_voice(engine: Any, language: str) -> str | None:
    """Choose a voice whose language matches the requested one."""
    wanted = (language or "").lower()
    if not wanted:
        return None
    primary = wanted.split("-")[0]
    fallback = None
    for item in engine.getProperty("voices") or []:
        languages = []
        for language_item in getattr(item, "languages", []) or []:
            if isinstance(language_item, bytes):
                languages.append(language_item.decode("utf-8", "replace").lower())
            else:
                languages.append(str(language_item).lower())
        name = str(getattr(item, "name", "")).lower()
        joined = " ".join(languages) + " " + name
        if wanted in joined or primary in joined:
            return str(getattr(item, "id", ""))
        if fallback is None and any(code.startswith("en") for code in languages):
            fallback = str(getattr(item, "id", ""))
    return fallback


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------


class ApiTTS(TTSEngine):
    """Text to speech via an OpenAI-compatible ``/audio/speech`` endpoint."""

    name = "api"

    def __init__(self, provider: Any, *, model: str = "tts-1", voice: str = "alloy") -> None:
        self.provider = provider
        self.model = model
        self.voice = voice
        self._stopped = False

    async def speak(self, text: str, *, language: str = "", voice: str = "") -> bool:
        import httpx

        if not text.strip():
            return True
        url = self.provider.base_url.rstrip("/") + "/audio/speech"
        headers = {"Content-Type": "application/json"}
        key = self.provider.resolve_api_key()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        payload = {
            "model": self.model,
            "voice": voice or self.voice,
            "input": text,
            "response_format": "wav",
        }
        self._stopped = False
        try:
            async with httpx.AsyncClient(timeout=90) as client:
                response = await client.post(url, json=payload, headers=headers)
            if response.status_code >= 400:
                log.warning("TTS API returned %s: %s", response.status_code, response.text[:200])
                return False
            if self._stopped:
                return False
            await run_blocking(_play_wav, response.content, timeout=180)
            return True
        except Exception as exc:  # noqa: BLE001
            log.warning("TTS API failed: %s", exc)
            return False

    def stop(self) -> None:
        self._stopped = True
        try:
            import sounddevice

            sounddevice.stop()
        except Exception:  # noqa: BLE001
            pass


def _play_wav(data: bytes) -> None:
    import wave

    import numpy as np
    import sounddevice as sd

    with wave.open(io.BytesIO(data), "rb") as handle:
        frames = handle.readframes(handle.getnframes())
        sample_rate = handle.getframerate()
        channels = handle.getnchannels()
    samples = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        samples = samples.reshape(-1, channels)
    sd.play(samples, sample_rate)
    sd.wait()


# ---------------------------------------------------------------------------
# Edge neural voices (cloud, optional) — the practical way to speak Persian
# ---------------------------------------------------------------------------


class EdgeTTS(TTSEngine):
    """Microsoft Edge's neural voices.

    Honest label: this is a **cloud** engine. It is the only way to get a natural
    Persian voice without buying/installing a Windows voice pack, so it is offered
    as the Persian path and skips straight past SAPI, which only has English on a
    default install. If the network is down, the composite engine falls back.
    """

    name = "edge"

    #: Locale prefixes this service covers (it covers far more; these are the two
    #: A.R.C. targets).
    LOCALES = {"fa", "en"}

    def __init__(self, *, voice_fa: str = "fa-IR-DilaraNeural", voice_en: str = "en-US-AriaNeural", rate: int = 0) -> None:
        self.voice_fa = voice_fa
        self.voice_en = voice_en
        self.rate = rate
        self._stopped = False

    def _voice_for(self, language: str) -> str:
        return self.voice_fa if language.lower().startswith("fa") else self.voice_en

    def supports(self, language: str) -> bool:
        if not language:
            return True
        return language.split("-")[0].lower() in self.LOCALES

    async def speak(self, text: str, *, language: str = "", voice: str = "") -> bool:
        if not text.strip():
            return True
        module = try_import("edge_tts")
        if module is None:
            raise CapabilityMissing("voice.output", "pip install edge-tts")
        from arc.voice import audio

        selected = voice or self._voice_for(language or "en-US")
        rate = f"{'+' if self.rate >= 0 else ''}{self.rate}%"
        self._stopped = False

        # The service drops connections often enough that a single attempt is not
        # honest engineering. Two attempts, then report failure so the caller can
        # fall back or stay silent.
        for attempt in range(2):
            try:
                communicate = module.Communicate(text, selected, rate=rate)
                buffer = bytearray()
                async for chunk in communicate.stream():
                    if chunk.get("type") == "audio":
                        buffer.extend(chunk["data"])
                if not buffer:
                    log.warning("edge-tts returned no audio for %r", selected)
                    return False
                if self._stopped:
                    return False
                await run_blocking(audio.play, bytes(buffer), timeout=180)
                return True
            except Exception as exc:  # noqa: BLE001
                if attempt == 0:
                    log.info("edge-tts attempt 1 failed (%s); retrying", exc)
                    await asyncio.sleep(0.8)
                    continue
                log.warning("edge-tts failed twice: %s", exc)
        return False

    def stop(self) -> None:
        self._stopped = True
        from arc.voice import audio

        audio.stop_playback()

    def voices(self) -> list[Voice]:
        return [
            Voice(id=self.voice_fa, name="Dilara (Persian, neural)", languages=["fa-IR"], gender="Female"),
            Voice(id=self.voice_en, name="Aria (English, neural)", languages=["en-US"], gender="Female"),
        ]


# ---------------------------------------------------------------------------
# Composite: pick the right voice per language
# ---------------------------------------------------------------------------


class CompositeTTS(TTSEngine):
    """Route each utterance to the first engine that speaks its language.

    When a language is requested, engines that cannot render it are **not** used as a
    fallback: an English phonemiser reading Persian is worse than silence, because it
    sounds like success. If nothing can speak the language, the call reports failure.
    """

    name = "composite"

    def __init__(self, engines: list[TTSEngine]) -> None:
        self.engines = [engine for engine in engines if engine is not None]
        self.last_engine: str | None = None

    def _candidates(self, language: str) -> list[TTSEngine]:
        # Kept for introspection: which engines claim to speak this language.
        return [engine for engine in self.engines if engine.supports(language)]

    async def speak(self, text: str, *, language: str = "", voice: str = "") -> bool:
        self.last_engine = None
        # Evaluate support lazily, in order. Asking SAPI whether it knows a language
        # spins up COM, so that question must only be asked if an earlier engine
        # actually failed — not on the happy path.
        tried = 0
        for engine in self.engines:
            try:
                if not engine.supports(language):
                    continue
            except Exception:  # noqa: BLE001
                continue
            tried += 1
            try:
                if await engine.speak(text, language=language, voice=voice):
                    self.last_engine = engine.name
                    return True
            except CapabilityMissing:
                continue
            except Exception as exc:  # noqa: BLE001
                log.warning("%s could not speak: %s", engine.name, exc)
        if not tried:
            log.warning("no speech engine can render language %r", language)
        return False

    def stop(self) -> None:
        for engine in self.engines:
            try:
                engine.stop()
            except Exception:  # noqa: BLE001
                pass

    def voices(self) -> list[Voice]:
        merged: list[Voice] = []
        for engine in self.engines:
            merged.extend(engine.voices())
        return merged

    def supports(self, language: str) -> bool:
        return any(engine.supports(language) for engine in self.engines)

    async def aclose(self) -> None:
        for engine in self.engines:
            try:
                await engine.aclose()
            except Exception:  # noqa: BLE001
                pass


# ---------------------------------------------------------------------------
# factory
# ---------------------------------------------------------------------------


def available_engines(settings: Any = None) -> dict[str, bool]:
    engines = {
        "sapi": module_available("pyttsx3"),
        "edge": module_available("edge_tts"),
        "api": False,
    }
    if settings is not None:
        engines["api"] = any(config.enabled for config in settings.providers)
    return engines


def make_tts(settings: Any) -> TTSEngine:
    config = settings.voice
    engine_choice = getattr(config, "tts_engine", "auto")
    if engine_choice == "none":
        raise CapabilityMissing("voice.output", "text-to-speech is disabled in the settings")

    if engine_choice == "api":
        provider = settings.active_provider()
        if provider is None:
            raise CapabilityMissing("voice.output", "no provider is configured for API speech")
        return ApiTTS(provider, model=config.tts_model, voice=config.tts_voice or "alloy")

    if engine_choice == "edge":
        if not module_available("edge_tts"):
            raise CapabilityMissing("voice.output", "pip install edge-tts")
        return EdgeTTS(
            voice_fa=config.tts_voice_fa or "fa-IR-DilaraNeural",
            voice_en=config.tts_voice_en or "en-US-AriaNeural",
        )

    global _shared_sapi
    if _shared_sapi is None:
        _shared_sapi = SapiTTS(rate=config.tts_rate, volume=config.tts_volume)

    def _sapi() -> SapiTTS | None:
        return _shared_sapi if module_available("pyttsx3") else None

    def _edge() -> EdgeTTS | None:
        if not module_available("edge_tts"):
            return None
        return EdgeTTS(
            voice_fa=config.tts_voice_fa or "fa-IR-DilaraNeural",
            voice_en=config.tts_voice_en or "en-US-AriaNeural",
        )

    # "auto" prefers the neural voices: they are the only ones that speak Persian at
    # all on a stock Windows install, and they sound better in English too. SAPI
    # remains the offline fallback, but only for languages it can actually render.
    if engine_choice == "sapi":
        order: list[TTSEngine] = [engine for engine in (_sapi(), _edge()) if engine is not None]
    else:  # auto
        order = [engine for engine in (_edge(), _sapi()) if engine is not None]

    if not order:
        raise CapabilityMissing(
            "voice.output", "no speech engine available (pip install pyttsx3 edge-tts)"
        )
    return order[0] if len(order) == 1 else CompositeTTS(order)


_shared_sapi: SapiTTS | None = None


__all__ = [
    "Voice",
    "TTSEngine",
    "SapiTTS",
    "ApiTTS",
    "EdgeTTS",
    "CompositeTTS",
    "make_tts",
    "available_engines",
    "list_sapi_voices_isolated",
]