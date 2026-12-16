"""Voice activity detection and utterance endpointing.

Pure signal processing on 16 kHz mono frames. No cloud round-trip, no model — RMS
energy with an adaptive noise floor and hysteresis. That is enough to answer the
only question that matters for a push-to-talk or wake-word loop: *has the user
started, and have they stopped?*

The detector is a state machine, which is what makes it testable without a
microphone: feed it frames, assert the emitted events.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum
from typing import Any

try:  # numpy is a hard dependency of the audio extra, but keep the module importable
    import numpy as np
except ImportError:  # pragma: no cover
    np = None  # type: ignore[assignment]


class VadState(str, Enum):
    SILENCE = "silence"
    SPEECH = "speech"


@dataclass(slots=True)
class VadEvent:
    kind: str  # "start" | "end" | "frame"
    rms: float = 0.0
    speech_ms: int = 0
    voiced_ms: int = 0

    def to_dict(self) -> dict[str, float | int | str]:
        return {
            "kind": self.kind,
            "rms": round(self.rms, 5),
            "speech_ms": self.speech_ms,
            "voiced_ms": self.voiced_ms,
        }


def rms_energy(frame: np.ndarray) -> float:
    """Root-mean-square amplitude, normalised to [-1, 1] float input."""
    if np is None or frame is None or len(frame) == 0:
        return 0.0
    data = frame.astype(np.float32, copy=False)
    return float(np.sqrt(np.mean(np.square(data))))


def frame_duration_ms(frame_length: int, sample_rate: int) -> float:
    if sample_rate <= 0:
        return 0.0
    return frame_length / sample_rate * 1000.0


class EndpointDetector:
    """Turn a stream of audio frames into start/end utterance events.

    ``threshold`` is the absolute RMS floor. ``adaptive`` additionally tracks a
    slow noise-floor estimate so a noisy room does not open the mic permanently.
    """

    def __init__(
        self,
        *,
        sample_rate: int = 16_000,
        frame_ms: int = 30,
        threshold: float = 0.018,
        silence_ms: int = 800,
        min_speech_ms: int = 200,
        max_utterance_ms: int = 30_000,
        adaptive: bool = True,
        noise_margin: float = 2.5,
    ) -> None:
        self.sample_rate = sample_rate
        self.frame_ms = frame_ms
        self.threshold = threshold
        self.silence_ms = silence_ms
        self.min_speech_ms = min_speech_ms
        self.max_utterance_ms = max_utterance_ms
        self.adaptive = adaptive
        self.noise_margin = noise_margin

        self.state = VadState.SILENCE
        self.noise_floor = threshold * 0.5
        self._silence_run_ms = 0.0
        self._speech_run_ms = 0.0
        self._utterance_ms = 0.0
        self._voiced_ms = 0.0

    # -- thresholds ----------------------------------------------------

    @property
    def effective_threshold(self) -> float:
        if not self.adaptive:
            return self.threshold
        return max(self.threshold, self.noise_floor * self.noise_margin)

    def reset(self) -> None:
        self.state = VadState.SILENCE
        self._silence_run_ms = 0.0
        self._speech_run_ms = 0.0
        self._utterance_ms = 0.0
        self._voiced_ms = 0.0

    # -- core ----------------------------------------------------------

    def feed(self, frame: np.ndarray) -> VadEvent:
        energy = rms_energy(frame)
        duration = frame_duration_ms(len(frame), self.sample_rate)
        threshold = self.effective_threshold
        voiced = energy >= threshold

        if not voiced and self.state == VadState.SILENCE and self.adaptive:
            # Track the floor slowly, only while we believe it is quiet.
            self.noise_floor = 0.98 * self.noise_floor + 0.02 * energy

        if self.state == VadState.SILENCE:
            if voiced:
                self._speech_run_ms += duration
                if self._speech_run_ms >= self.min_speech_ms:
                    self.state = VadState.SPEECH
                    self._utterance_ms = self._speech_run_ms
                    self._voiced_ms = self._speech_run_ms
                    self._silence_run_ms = 0.0
                    return VadEvent("start", energy, int(self._utterance_ms), int(self._voiced_ms))
            else:
                self._speech_run_ms = 0.0
            return VadEvent("frame", energy)

        # In speech.
        self._utterance_ms += duration
        if voiced:
            self._voiced_ms += duration
            self._silence_run_ms = 0.0
        else:
            self._silence_run_ms += duration
            if self._silence_run_ms >= self.silence_ms:
                self.state = VadState.SILENCE
                event = VadEvent("end", energy, int(self._utterance_ms), int(self._voiced_ms))
                self._speech_run_ms = 0.0
                self._utterance_ms = 0.0
                self._voiced_ms = 0.0
                return event

        if self._utterance_ms >= self.max_utterance_ms:
            self.state = VadState.SILENCE
            event = VadEvent("end", energy, int(self._utterance_ms), int(self._voiced_ms))
            self._speech_run_ms = 0.0
            self._utterance_ms = 0.0
            self._voiced_ms = 0.0
            return event

        return VadEvent("frame", energy, int(self._utterance_ms), int(self._voiced_ms))

    def feed_all(self, frames: Iterable[np.ndarray]) -> list[VadEvent]:
        return [self.feed(frame) for frame in frames]


@dataclass(slots=True)
class Utterance:
    """A captured stretch of speech."""

    samples: Any  # np.ndarray float32 mono
    sample_rate: int
    started_at: float = 0.0
    duration_ms: int = 0
    peak: float = 0.0

    def to_wav_bytes(self) -> bytes:
        import io
        import wave

        if np is None:
            raise RuntimeError("numpy is required for audio conversion")
        pcm = np.clip(self.samples, -1.0, 1.0)
        pcm16 = (pcm * 32767.0).astype("<i2")
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(self.sample_rate)
            handle.writeframes(pcm16.tobytes())
        return buffer.getvalue()


def trim_silence(samples: np.ndarray, *, sample_rate: int, threshold: float = 0.01, pad_ms: int = 120) -> np.ndarray:
    """Drop leading/trailing near-silence so the recogniser sees less dead air."""
    if np is None or samples is None or len(samples) == 0:
        return samples
    envelope = np.abs(samples)
    window = max(1, int(sample_rate * 0.01))
    if len(envelope) > window:
        kernel = np.ones(window, dtype=np.float32) / window
        envelope = np.convolve(envelope, kernel, mode="same")
    above = np.nonzero(envelope >= threshold)[0]
    if above.size == 0:
        return samples[:0]
    pad = int(sample_rate * pad_ms / 1000)
    start = max(0, int(above[0]) - pad)
    end = min(len(samples), int(above[-1]) + pad)
    return samples[start:end]


__all__ = [
    "VadState",
    "VadEvent",
    "EndpointDetector",
    "Utterance",
    "rms_energy",
    "frame_duration_ms",
    "trim_silence",
]