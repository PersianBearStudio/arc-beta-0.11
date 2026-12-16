"""Render A.R.C branding assets (banner, logo, social preview) with Pillow.

These are committed under ``docs/branding`` and referenced by the README and the
GitHub social preview. Re-run after changing the palette: ``python scripts/make_branding.py``.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "branding"

TEAL = (46, 230, 214)
VIOLET = (139, 92, 246)
BG = (6, 11, 16)

_FONTS = [
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\seguisb.ttf",
    r"C:\Windows\Fonts\segoeui.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]


def load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in _FONTS:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size)
    except TypeError:  # older Pillow
        return ImageFont.load_default()


def lerp(a: int, b: int, t: float) -> int:
    return int(a + (b - a) * t)


def mix(c0: tuple[int, int, int], c1: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return (lerp(c0[0], c1[0], t), lerp(c0[1], c1[1], t), lerp(c0[2], c1[2], t))


def linear_gradient(size: tuple[int, int], c0: tuple[int, int, int], c1: tuple[int, int, int]) -> Image.Image:
    width, height = size
    image = Image.new("RGBA", size)
    pixels = image.load()
    for x in range(width):
        t = x / max(1, width - 1)
        r, g, b = mix(c0, c1, t)
        for y in range(height):
            pixels[x, y] = (r, g, b, 255)
    return image


def backdrop(size: tuple[int, int]) -> Image.Image:
    width, height = size
    image = Image.new("RGBA", size, (*BG, 255))
    # Soft coloured glows in opposite corners.
    glow = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(glow)
    draw.ellipse(
        (-width * 0.25, -height * 0.6, width * 0.55, height * 0.9), fill=(*TEAL, 42)
    )
    draw.ellipse(
        (width * 0.6, height * 0.35, width * 1.3, height * 1.5), fill=(*VIOLET, 52)
    )
    glow = glow.filter(ImageFilter.GaussianBlur(width // 10))
    image = Image.alpha_composite(image, glow)

    # A faint technical grid.
    grid = Image.new("RGBA", size, (0, 0, 0, 0))
    gd = ImageDraw.Draw(grid)
    step = max(28, width // 40)
    for x in range(0, width, step):
        gd.line([(x, 0), (x, height)], fill=(255, 255, 255, 8))
    for y in range(0, height, step):
        gd.line([(0, y), (width, y)], fill=(255, 255, 255, 8))
    return Image.alpha_composite(image, grid)


def render_text(
    text: str,
    font: ImageFont.ImageFont,
    c0: tuple[int, int, int],
    c1: tuple[int, int, int],
    *,
    pad: int = 8,
) -> tuple[Image.Image, Image.Image]:
    probe = Image.new("L", (1, 1))
    bbox = ImageDraw.Draw(probe).textbbox((0, 0), text, font=font)
    width = bbox[2] - bbox[0] + pad * 2
    height = bbox[3] - bbox[1] + pad * 2
    mask = Image.new("L", (width, height), 0)
    ImageDraw.Draw(mask).text((pad - bbox[0], pad - bbox[1]), text, font=font, fill=255)
    gradient = linear_gradient((width, height), c0, c1)
    text_image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    text_image.paste(gradient, (0, 0), mask)
    return text_image, mask


def paste_with_glow(
    base: Image.Image,
    text_image: Image.Image,
    mask: Image.Image,
    xy: tuple[int, int],
    glow_color: tuple[int, int, int],
    glow: int = 22,
) -> None:
    halo = Image.new("RGBA", mask.size, (0, 0, 0, 0))
    halo.paste((*glow_color, 160), (0, 0), mask)
    halo = halo.filter(ImageFilter.GaussianBlur(glow))
    base.alpha_composite(halo, xy)
    base.alpha_composite(text_image, xy)


def spaced(text: str, gap: str = " ") -> str:
    return gap.join(text)


def banner() -> Image.Image:
    size = (1280, 380)
    image = backdrop(size)
    draw = ImageDraw.Draw(image)

    big = load_font(150)
    title, mask = render_text("A.R.C", big, TEAL, VIOLET)
    paste_with_glow(image, title, mask, (92, 92), VIOLET, 30)

    sub = load_font(30)
    tag = spaced("AUTONOMOUS REASONING CORE", " ")
    tag_img, tag_mask = render_text(tag, sub, (206, 214, 226), (150, 160, 182))
    image.alpha_composite(tag_img, (100, 262))

    small = load_font(24)
    line = "local-first desktop agent  ·  Windows  ·  Linux  ·  macOS"
    draw.text((100, 312), line, font=small, fill=(120, 132, 150))

    # beta pill
    pill_font = load_font(22)
    label = "beta 0.11"
    pb = draw.textbbox((0, 0), label, font=pill_font)
    pw = pb[2] - pb[0] + 34
    ph = pb[3] - pb[1] + 18
    px, py = 1058, 110
    draw.rounded_rectangle((px, py, px + pw, py + ph), radius=ph // 2, outline=(*TEAL, 180), width=2)
    draw.text((px + 17, py + 7), label, font=pill_font, fill=TEAL)

    return image.convert("RGB")


def social() -> Image.Image:
    size = (1280, 640)
    image = backdrop(size)
    draw = ImageDraw.Draw(image)

    big = load_font(196)
    title, mask = render_text("A.R.C", big, TEAL, VIOLET)
    x = (size[0] - title.width) // 2
    paste_with_glow(image, title, mask, (x, 150), VIOLET, 38)

    sub = load_font(34)
    tag = spaced("AUTONOMOUS REASONING CORE", "  ")
    tag_img, _ = render_text(tag, sub, (214, 220, 230), (150, 160, 182))
    image.alpha_composite(tag_img, ((size[0] - tag_img.width) // 2, 400))

    small = load_font(26)
    line = "local-first  ·  computer use  ·  voice  ·  proactive"
    lb = draw.textbbox((0, 0), line, font=small)
    draw.text(((size[0] - (lb[2] - lb[0])) // 2, 470), line, font=small, fill=(120, 132, 150))

    return image.convert("RGB")


def logo() -> Image.Image:
    size = 512
    image = Image.new("RGBA", (size, size), (*BG, 255))
    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse((20, 20, size - 20, size - 20), fill=(*VIOLET, 60))
    glow = glow.filter(ImageFilter.GaussianBlur(40))
    image = Image.alpha_composite(image, glow)

    big = load_font(190)
    title, mask = render_text("arc", big, TEAL, VIOLET)
    x = (size - title.width) // 2
    y = (size - title.height) // 2 - 10
    paste_with_glow(image, title, mask, (x, y), VIOLET, 18)

    # gradient ring
    ring = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(ring).rounded_rectangle(
        (26, 26, size - 26, size - 26), radius=96, outline=(*TEAL, 210), width=4
    )
    image = Image.alpha_composite(image, ring)
    return image.convert("RGB")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    banner().save(OUT / "banner.png")
    social().save(OUT / "social.png")
    logo().save(OUT / "logo.png")
    print(f"wrote {OUT / 'banner.png'}")
    print(f"wrote {OUT / 'social.png'}")
    print(f"wrote {OUT / 'logo.png'}")


if __name__ == "__main__":
    main()