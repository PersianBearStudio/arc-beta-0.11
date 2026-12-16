"""Generate a synthetic dialog image for vision testing.

Deliberately synthetic: it exercises the vision pipeline (encoding, upload,
understanding, OCR) without sending any part of the user's actual desktop to a
remote service.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent.parent / "data" / "artifacts" / "vision-test.png"


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (900, 520), (18, 22, 30))
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf", 22)
        small = ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf", 17)
    except Exception:  # noqa: BLE001
        font = small = ImageFont.load_default()

    draw.rounded_rectangle([40, 40, 860, 480], radius=18, fill=(28, 34, 45), outline=(46, 230, 214), width=2)
    draw.text((70, 70), "A.R.C - Save Document", font=font, fill=(230, 243, 244))
    draw.text((70, 120), "Do you want to save changes to report.txt?", font=small, fill=(169, 188, 194))
    draw.rounded_rectangle([70, 170, 470, 235], radius=8, fill=(10, 14, 20), outline=(90, 110, 125))
    draw.text((86, 192), "report.txt", font=small, fill=(200, 215, 220))
    draw.rounded_rectangle([520, 400, 640, 445], radius=10, fill=(46, 230, 214))
    draw.text((556, 412), "Save", font=small, fill=(4, 16, 19))
    draw.rounded_rectangle([660, 400, 800, 445], radius=10, fill=(60, 40, 60), outline=(251, 92, 125))
    draw.text((700, 412), "Cancel", font=small, fill=(255, 200, 210))
    draw.ellipse([90, 300, 130, 340], fill=(245, 181, 68))
    draw.text((150, 306), "Warning: 3 unsaved changes", font=small, fill=(245, 181, 68))
    image.save(OUT)
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main()