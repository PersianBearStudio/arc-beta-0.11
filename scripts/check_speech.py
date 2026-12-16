"""Speech round-trip check: synthesise with SAPI, transcribe with the local engine.

This proves the voice pipeline on the actual machine without needing a microphone:
TTS produces a WAV, the WAV goes through the same code path the UI uses, and we
compare what came back.

Run:  .\\venv\\Scripts\\python.exe scripts\\check_speech.py --text "..." --lang en
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from arc.voice.stt import make_stt, _local_model_size
from arc.voice.tts import SapiTTS
from arc.config import get_settings


def synthesize(text: str, target: Path, rate: int = 165) -> Path:
    """Render speech to a WAV file using Windows SAPI, synchronously."""
    import pyttsx3

    target.parent.mkdir(parents=True, exist_ok=True)
    engine = pyttsx3.init()
    engine.setProperty("rate", rate)
    engine.save_to_file(text, str(target))
    engine.runAndWait()
    try:
        engine.stop()
    except Exception:  # noqa: BLE001
        pass
    if not target.exists() or target.stat().st_size < 1000:
        raise RuntimeError("SAPI produced no audio file")
    return target


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--text", default="Hello. This is a test of the speech recognition pipeline.")
    parser.add_argument("--lang", default="en")
    parser.add_argument("--file", default=None)
    args = parser.parse_args()

    settings = get_settings()
    target = Path(args.file) if args.file else ROOT / "data" / "artifacts" / "speech-test.wav"

    print(f"local model size : {_local_model_size(settings.voice)}")
    if not args.file:
        print("synthesising …")
        synthesize(args.text, target)
    print(f"audio            : {target} ({target.stat().st_size} bytes)")

    engine = make_stt(settings)
    print(f"engine           : {type(engine).__name__}")

    started = time.perf_counter()
    result = await engine.transcribe(target.read_bytes(), language=args.lang)
    elapsed = time.perf_counter() - started
    print(f"transcribed in   : {elapsed:.2f}s")
    print(f"detected language: {result.language} (confidence {result.confidence:.2f})")
    print(f"text             : {result.text!r}")

    if not result.text.strip():
        print("\nFAIL: empty transcript")
        return 1
    print("\nOK: speech pipeline produced text")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))