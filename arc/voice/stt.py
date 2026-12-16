"""Speech to text.

* **API** — OpenAI-compatible ``/audio/transcriptions`` (multipart WAV upload).
* **local** — ``faster-whisper`` when installed; runs on the blocking pool.

The local path is deliberately optional and probed at runtime, because pulling a
Whisper model is a heavy dependency. When neither route exists the caller gets a
:class:`CapabilityMissing` naming both options — never a fabricated transcript.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from arc.errors import CapabilityMissing
from arc.logging_setup import get_logger
from arc.runtime import module_available, run_blocking

log = get_logger(__name__)

_local_models: dict[str, Any] = {}


@dataclass(slots=True)
class Transcript:
    text: str
    engine: str
    language: str = ""
    duration_s: float = 0.0
    latency_s: float = 0.0
    confidence: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "engine": self.engine,
            "language": self.language,
            "duration_s": round(self.duration_s, 2),
            "latency_s": round(self.latency_s, 3),
            "confidence": round(self.confidence, 3),
        }


class STTEngine(ABC):
    name: str = "abstract"

    @abstractmethod
    async def transcribe(self, wav_bytes: bytes, *, language: str = "") -> Transcript:
        """Transcribe WAV audio to text."""

    async def aclose(self) -> None:
        return None


class ApiSTT(STTEngine):
    name = "api"

    def __init__(self, provider: Any, *, model: str = "whisper-1") -> None:
        self.provider = provider
        self.model = model

    async def transcribe(self, wav_bytes: bytes, *, language: str = "") -> Transcript:
        import httpx

        started = time.perf_counter()
        url = self.provider.base_url.rstrip("/") + "/audio/transcriptions"
        headers: dict[str, str] = {}
        key = self.provider.resolve_api_key()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        files = {"file": ("speech.wav", wav_bytes, "audio/wav")}
        data: dict[str, str] = {"model": self.model, "response_format": "json"}
        if language:
            data["language"] = language.split("-")[0]
        try:
            async with httpx.AsyncClient(timeout=120) as client:
                response = await client.post(url, files=files, data=data, headers=headers)
        except Exception as exc:  # noqa: BLE001
            raise CapabilityMissing("voice.input", f"transcription request failed: {exc}") from exc
        if response.status_code >= 400:
            raise CapabilityMissing(
                "voice.input", f"transcription endpoint returned {response.status_code}: {response.text[:200]}"
            )
        try:
            payload = response.json()
            text = str(payload.get("text") or "").strip()
        except Exception:  # noqa: BLE001
            text = response.text.strip()
        return Transcript(
            text=text,
            engine=self.name,
            language=language,
            latency_s=time.perf_counter() - started,
        )


class LocalSTT(STTEngine):
    name = "local"

    def __init__(
        self,
        *,
        model_size: str = "small",
        device: str = "cpu",
        compute_type: str = "int8",
        timeout_s: float = 420.0,
    ) -> None:
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.timeout_s = timeout_s

    def _model(self) -> Any:
        cached = _local_models.get(self.model_size)
        if cached is not None:
            return cached
        from faster_whisper import WhisperModel

        log.info("loading speech model %r (the first run downloads it)", self.model_size)
        model = WhisperModel(self.model_size, device=self.device, compute_type=self.compute_type)
        _local_models[self.model_size] = model
        log.info("speech model %r ready", self.model_size)
        return model

    async def warmup(self) -> dict[str, Any]:
        """Download and load the model now rather than during the first sentence."""
        started = time.perf_counter()
        await run_blocking(self._model, timeout=self.timeout_s)
        return {
            "engine": self.name,
            "model": self.model_size,
            "loaded": True,
            "seconds": round(time.perf_counter() - started, 1),
        }

    def _transcribe_sync(self, wav_bytes: bytes, language: str) -> tuple[str, str, float]:
        import numpy as np

        model = self._model()
        audio = np.frombuffer(wav_bytes, dtype="<i2").astype(np.float32) / 32768.0
        segments, info = model.transcribe(audio, language=language or None, vad_filter=True)
        text = " ".join(segment.text.strip() for segment in segments).strip()
        return text, getattr(info, "language", language), float(getattr(info, "language_probability", 0.0))

    async def transcribe(self, wav_bytes: bytes, *, language: str = "") -> Transcript:
        started = time.perf_counter()
        # Strip the 44-byte WAV header: faster-whisper wants raw PCM for ndarray input.
        pcm = wav_bytes[44:] if wav_bytes[:4] == b"RIFF" else wav_bytes
        text, detected, confidence = await run_blocking(
            self._transcribe_sync,
            pcm,
            language.split("-")[0] if language else "",
            timeout=self.timeout_s,
        )
        return Transcript(
            text=text,
            engine=self.name,
            language=detected or language,
            latency_s=time.perf_counter() - started,
            confidence=confidence,
        )


def available_engines(settings: Any = None) -> dict[str, bool]:
    engines = {"local": module_available("faster_whisper"), "api": False, "windows": False}
    if settings is not None:
        engines["api"] = any(config.enabled for config in settings.providers)
    return engines


def make_stt(settings: Any) -> STTEngine:
    config = settings.voice
    choice = config.stt_engine
    if choice in {"auto", "local"} and module_available("faster_whisper"):
        return LocalSTT(
            model_size=_local_model_size(config),
            timeout_s=float(getattr(config, "stt_timeout_s", 420.0)),
        )
    if choice in {"auto", "api"}:
        provider = settings.active_provider()
        if provider is not None:
            return ApiSTT(provider, model=config.stt_model)
    if choice == "local":
        raise CapabilityMissing("voice.input", "pip install faster-whisper")
    raise CapabilityMissing(
        "voice.input",
        "no speech-to-text engine: `pip install faster-whisper` for offline transcription, "
        "or configure a provider that exposes /audio/transcriptions",
    )


#: Sizes faster-whisper can load directly.
WHISPER_SIZES = {
    "tiny", "tiny.en", "base", "base.en", "small", "small.en",
    "medium", "medium.en", "large-v1", "large-v2", "large-v3", "distil-large-v3",
}
#: Default local model. Small is the sweet spot for Persian on CPU.
DEFAULT_LOCAL_MODEL = "small"


def _local_model_size(config: Any) -> str:
    """Interpret `voice.stt_model` for the local engine.

    The same setting is used for API STT, where the value is an API model name like
    ``whisper-1``. For the local engine we map that to a whisper size and ignore
    anything unrecognised, so switching engines does not need a second setting.
    """
    candidate = str(getattr(config, "stt_model", "") or "").strip()
    if candidate in WHISPER_SIZES:
        return candidate
    if candidate.startswith(("Systran/", "mobiuslabsgmbh/", "openai/whisper")):
        return candidate
    return DEFAULT_LOCAL_MODEL


__all__ = [
    "Transcript",
    "STTEngine",
    "ApiSTT",
    "LocalSTT",
    "make_stt",
    "available_engines",
    "WHISPER_SIZES",
    "DEFAULT_LOCAL_MODEL",
]