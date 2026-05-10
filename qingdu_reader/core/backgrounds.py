from __future__ import annotations

import math
from pathlib import Path


PRESET_IMAGE_BACKGROUNDS = {
    "peach": "peach.png",
    "moon": "moon.png",
    "desert": "desert.png",
    "snow": "snow.png",
    "parchment": "parchment.png",
}


def ensure_default_backgrounds(backgrounds_dir: Path) -> dict[str, Path]:
    backgrounds_dir.mkdir(parents=True, exist_ok=True)
    result = {key: backgrounds_dir / filename for key, filename in PRESET_IMAGE_BACKGROUNDS.items()}
    if all(path.exists() for path in result.values()):
        return result

    try:
        from PIL import Image, ImageDraw, ImageFilter
    except Exception:
        return result

    _make_peach(result["peach"], Image, ImageDraw, ImageFilter)
    _make_moon(result["moon"], Image, ImageDraw, ImageFilter)
    _make_desert(result["desert"], Image, ImageDraw, ImageFilter)
    _make_snow(result["snow"], Image, ImageDraw, ImageFilter)
    _make_parchment(result["parchment"], Image, ImageDraw, ImageFilter)
    return result


def _vertical_gradient(image_module, width: int, height: int, top: tuple[int, int, int], bottom: tuple[int, int, int]):
    image = image_module.new("RGB", (width, height), top)
    pixels = image.load()
    for y in range(height):
        ratio = y / max(1, height - 1)
        color = tuple(int(top[i] * (1 - ratio) + bottom[i] * ratio) for i in range(3))
        for x in range(width):
            pixels[x, y] = color
    return image


def _make_peach(path: Path, Image, ImageDraw, ImageFilter) -> None:
    width, height = 1200, 1600
    image = _vertical_gradient(Image, width, height, (255, 243, 245), (254, 234, 231))
    draw = ImageDraw.Draw(image, "RGBA")
    draw.line([(80, 210), (360, 120), (590, 145)], fill=(88, 62, 48, 110), width=8)
    draw.line([(220, 160), (280, 260)], fill=(88, 62, 48, 90), width=5)
    draw.line([(380, 135), (470, 250)], fill=(88, 62, 48, 80), width=4)
    for cx, cy, r in [(145, 190, 38), (205, 158, 34), (265, 205, 30), (348, 132, 36), (430, 184, 32), (505, 160, 26)]:
        for angle in range(0, 360, 72):
            px = cx + math.cos(math.radians(angle)) * r * 0.38
            py = cy + math.sin(math.radians(angle)) * r * 0.28
            draw.ellipse((px - r * 0.48, py - r * 0.36, px + r * 0.48, py + r * 0.36), fill=(244, 128, 160, 115))
        draw.ellipse((cx - 5, cy - 5, cx + 5, cy + 5), fill=(205, 96, 118, 130))
    image.filter(ImageFilter.GaussianBlur(0.25)).save(path)


def _make_moon(path: Path, Image, ImageDraw, ImageFilter) -> None:
    width, height = 1200, 1600
    image = _vertical_gradient(Image, width, height, (3, 8, 9), (18, 28, 28))
    draw = ImageDraw.Draw(image, "RGBA")
    draw.ellipse((780, 235, 1010, 465), fill=(210, 213, 205, 210))
    draw.ellipse((730, 210, 950, 430), fill=(3, 8, 9, 135))
    for y, alpha in [(1100, 68), (1160, 54), (1220, 38)]:
        draw.rectangle((0, y, width, y + 18), fill=(130, 150, 145, alpha))
    draw.polygon([(0, 890), (230, 720), (420, 930), (620, 780), (820, 930), (1200, 850), (1200, 1600), (0, 1600)], fill=(0, 0, 0, 150))
    image.filter(ImageFilter.GaussianBlur(0.2)).save(path)


def _make_desert(path: Path, Image, ImageDraw, ImageFilter) -> None:
    width, height = 1200, 1600
    image = _vertical_gradient(Image, width, height, (255, 224, 175), (239, 176, 103))
    draw = ImageDraw.Draw(image, "RGBA")
    for i, color in enumerate([(190, 112, 58, 95), (224, 140, 70, 120), (170, 92, 55, 80)]):
        base = 1010 + i * 90
        points = [(0, base), (250, base - 95), (520, base - 40), (780, base - 150), (1200, base - 45), (1200, 1600), (0, 1600)]
        draw.polygon(points, fill=color)
    draw.ellipse((130, 160, 310, 340), fill=(255, 236, 170, 100))
    image.filter(ImageFilter.GaussianBlur(0.35)).save(path)


def _make_snow(path: Path, Image, ImageDraw, ImageFilter) -> None:
    width, height = 1200, 1600
    image = _vertical_gradient(Image, width, height, (248, 252, 255), (226, 236, 241))
    draw = ImageDraw.Draw(image, "RGBA")
    draw.polygon([(0, 1030), (260, 720), (510, 1020), (700, 760), (1020, 1080), (1200, 860), (1200, 1600), (0, 1600)], fill=(178, 198, 208, 110))
    draw.polygon([(120, 980), (260, 720), (370, 985)], fill=(255, 255, 255, 145))
    draw.polygon([(585, 950), (700, 760), (845, 990)], fill=(255, 255, 255, 145))
    for x, y, r in [(120, 280, 3), (350, 210, 2), (920, 320, 3), (760, 180, 2), (540, 360, 2)]:
        draw.ellipse((x - r, y - r, x + r, y + r), fill=(210, 222, 230, 120))
    image.filter(ImageFilter.GaussianBlur(0.25)).save(path)


def _make_parchment(path: Path, Image, ImageDraw, ImageFilter) -> None:
    width, height = 1200, 1600
    image = _vertical_gradient(Image, width, height, (245, 232, 196), (237, 217, 172))
    draw = ImageDraw.Draw(image, "RGBA")
    for y in range(0, height, 46):
        draw.line((0, y, width, y + 14), fill=(112, 78, 43, 10), width=3)
    for x in range(0, width, 58):
        draw.line((x, 0, x + 18, height), fill=(255, 255, 255, 9), width=2)
    draw.rounded_rectangle((42, 42, width - 42, height - 42), radius=46, outline=(96, 68, 38, 42), width=4)
    image.filter(ImageFilter.GaussianBlur(0.18)).save(path)
