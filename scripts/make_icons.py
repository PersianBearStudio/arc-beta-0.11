"""Generate the A.R.C icon set (PNG sizes + Windows .ico) from code.

Keeping this in the repo means the visual identity is reproducible, not a binary
mystery blob. Run: python scripts/make_icons.py
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "desktop" / "src-tauri" / "icons"
SIZE = 1024


def build() -> Image.Image:
    image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    pad = int(SIZE * 0.06)
    draw.rounded_rectangle(
        [pad, pad, SIZE - pad, SIZE - pad], radius=int(SIZE * 0.22), fill=(7, 11, 17, 255)
    )
    draw.rounded_rectangle(
        [pad, pad, SIZE - pad, SIZE - pad],
        radius=int(SIZE * 0.22),
        outline=(46, 230, 214, 46),
        width=max(2, SIZE // 220),
    )

    centre = SIZE // 2

    def ring(radius: int, color: tuple[int, int, int, int], width: int, start: int, end: int) -> None:
        draw.arc(
            [centre - radius, centre - radius, centre + radius, centre + radius],
            start,
            end,
            fill=color,
            width=width,
        )

    ring(int(SIZE * 0.34), (46, 230, 214, 210), max(3, SIZE // 120), 20, 300)
    ring(int(SIZE * 0.34), (139, 92, 246, 190), max(3, SIZE // 120), 200, 110)
    ring(int(SIZE * 0.26), (79, 208, 232, 150), max(2, SIZE // 190), 120, 400)

    for radius, alpha in (
        (int(SIZE * 0.15), 30),
        (int(SIZE * 0.12), 60),
        (int(SIZE * 0.09), 110),
    ):
        draw.ellipse(
            [centre - radius, centre - radius, centre + radius, centre + radius],
            fill=(46, 230, 214, alpha),
        )
    radius = int(SIZE * 0.062)
    draw.ellipse(
        [centre - radius, centre - radius, centre + radius, centre + radius],
        fill=(150, 255, 246, 255),
    )
    inner = int(SIZE * 0.026)
    draw.ellipse(
        [centre - inner, centre - inner, centre + inner, centre + inner],
        fill=(4, 16, 19, 255),
    )
    return image


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    image = build()
    targets = {
        "32x32.png": 32,
        "128x128.png": 128,
        "128x128@2x.png": 256,
        "icon.png": 512,
        "Square310x310Logo.png": 310,
        "Square150x150Logo.png": 150,
        "StoreLogo.png": 50,
    }
    for name, size in targets.items():
        image.resize((size, size), Image.LANCZOS).save(OUT / name)
    image.save(
        OUT / "icon.ico",
        sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print("icons written to", OUT)
    for path in sorted(OUT.iterdir()):
        print(" ", path.name, path.stat().st_size, "bytes")


if __name__ == "__main__":
    main()