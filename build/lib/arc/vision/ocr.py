"""OCR and visual diffing.

OCR has two honest routes:

* **local** — Tesseract via ``pytesseract``, when both the Python package and the
  ``tesseract`` binary exist.
* **vision-model** — handled one layer up, in the ``screen_ocr`` tool, because it
  needs the model manager. That route works wherever a vision model is configured.

There is no fake third option. If neither route is available the caller is told
exactly what to install.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from arc.errors import CapabilityMissing
from arc.logging_setup import get_logger
from arc.runtime import try_import

log = get_logger(__name__)


@dataclass(slots=True)
class OcrResult:
    text: str
    engine: str
    language: str = ""
    confidence: float = 0.0
    word_count: int = 0
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "engine": self.engine,
            "language": self.language,
            "confidence": round(self.confidence, 3),
            "word_count": self.word_count,
            "extra": self.extra,
        }


def tesseract_path() -> str | None:
    return shutil.which("tesseract")


def local_available() -> bool:
    return try_import("pytesseract") is not None and tesseract_path() is not None


def engines() -> dict[str, Any]:
    pytesseract_present = try_import("pytesseract") is not None
    binary = tesseract_path()
    return {
        "local": {
            "available": bool(pytesseract_present and binary),
            "pytesseract": pytesseract_present,
            "tesseract_binary": binary,
            "hint": (
                "install the Tesseract binary and `pip install pytesseract`"
                if not (pytesseract_present and binary)
                else ""
            ),
        },
        "vision_model": {
            "available": None,  # resolved by the tool layer against actual routing
            "hint": "configure a vision-capable model to use this route",
        },
    }


def ocr_file(path: Path, *, language: str = "eng", psm: int = 6) -> OcrResult:
    """Run local OCR. Raises :class:`CapabilityMissing` when unavailable."""
    if not local_available():
        raise CapabilityMissing(
            "screen.ocr",
            "local OCR needs the Tesseract binary on PATH plus `pip install pytesseract`; "
            "otherwise configure a vision model and use the vision route",
        )
    pytesseract = try_import("pytesseract")
    from PIL import Image

    with Image.open(path) as image:
        data = pytesseract.image_to_data(
            image, lang=language, config=f"--psm {psm}", output_type=pytesseract.Output.DICT
        )
    words = [word for word in data.get("text", []) if str(word).strip()]
    confidences = [
        float(conf) for conf, word in zip(data.get("conf", []), data.get("text", []))
        if str(word).strip() and str(conf).lstrip("-").isdigit()
    ]
    average = sum(confidences) / len(confidences) / 100.0 if confidences else 0.0
    text = " ".join(str(word) for word in words)
    return OcrResult(
        text=text,
        engine="tesseract",
        language=language,
        confidence=average,
        word_count=len(words),
        extra={"psm": psm},
    )


__all__ = ["OcrResult", "ocr_file", "local_available", "engines", "tesseract_path"]