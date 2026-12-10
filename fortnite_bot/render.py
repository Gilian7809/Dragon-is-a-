"""Maakt locker- en shopafbeeldingen met Pillow."""
from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .models import Cosmetic
from .prices import Price

FONT_DIR = Path(__file__).resolve().parent.parent / "fonts"

BG = (18, 20, 33)
HEADER_TEXT = (255, 255, 255)
SUBTLE_TEXT = (170, 178, 200)
VBUCKS_BLUE = (52, 152, 235)

# (licht, donker) per zeldzaamheid
RARITY_COLORS: dict[str, tuple[tuple[int, int, int], tuple[int, int, int]]] = {
    "common": ((150, 150, 150), (60, 60, 60)),
    "uncommon": ((105, 187, 30), (23, 81, 23)),
    "rare": ((44, 193, 255), (20, 57, 119)),
    "epic": ((195, 89, 255), (75, 36, 131)),
    "legendary": ((234, 141, 35), (120, 55, 29)),
    "mythic": ((255, 214, 61), (161, 115, 15)),
    "exotic": ((124, 246, 255), (26, 127, 140)),
    "transcendent": ((255, 76, 123), (110, 20, 60)),
}

TYPE_ORDER = [
    "outfit", "backpack", "pickaxe", "glider", "contrail", "emote", "wrap",
    "music", "loadingscreen", "spray", "emoji", "toy", "pet", "petcarrier", "banner",
]
RARITY_ORDER = ["mythic", "legendary", "epic", "rare", "uncommon", "common"]


@dataclass
class Tile:
    cosmetic: Cosmetic
    price: Price | None = None
    icon: Image.Image | None = None


@lru_cache(maxsize=32)
def font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    """Gebruikt fonts/bold.ttf of fonts/regular.ttf als die bestaan, anders Pillow's eigen font."""
    custom = FONT_DIR / ("bold.ttf" if bold else "regular.ttf")
    if custom.exists():
        return ImageFont.truetype(str(custom), size)
    return ImageFont.load_default(size=size)


def _hex(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))


def tile_colors(c: Cosmetic) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    if c.series_colors and len(c.series_colors) >= 2:
        try:
            return _hex(c.series_colors[0]), _hex(c.series_colors[-1])
        except ValueError:
            pass
    return RARITY_COLORS.get(c.rarity, RARITY_COLORS["common"])


def sort_key(c: Cosmetic) -> tuple:
    t = TYPE_ORDER.index(c.type) if c.type in TYPE_ORDER else len(TYPE_ORDER)
    # Series (Icon, Marvel, ...) tussen legendary en epic
    if c.rarity in RARITY_ORDER:
        r = RARITY_ORDER.index(c.rarity)
    else:
        r = 1.5
    return (t, r, c.name.lower())


def _gradient(size: int, top: tuple, bottom: tuple) -> Image.Image:
    """Radiale gloed: licht in het midden, donker aan de rand."""
    small = 64
    img = Image.new("RGB", (small, small))
    px = img.load()
    cx, cy = small / 2, small * 0.42
    maxd = math.hypot(small / 2, small * 0.58)
    for y in range(small):
        for x in range(small):
            t = min(1.0, math.hypot(x - cx, y - cy) / maxd)
            px[x, y] = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
    return img.resize((size, size), Image.BILINEAR)


def _fit_text(draw: ImageDraw.ImageDraw, text: str, max_w: int, size: int, min_size: int = 10):
    while size > min_size:
        f = font(size)
        if draw.textlength(text, font=f) <= max_w:
            return text, f
        size -= 1
    f = font(min_size)
    while text and draw.textlength(text + "…", font=f) > max_w:
        text = text[:-1]
    return text + "…", f


def draw_vbucks(draw: ImageDraw.ImageDraw, x: int, y: int, d: int) -> None:
    """Simpel V-bucks-icoontje: blauwe munt met een V."""
    draw.ellipse((x, y, x + d, y + d), fill=VBUCKS_BLUE, outline=(200, 230, 255), width=max(1, d // 12))
    f = font(max(8, int(d * 0.7)))
    draw.text((x + d / 2, y + d / 2 + 1), "V", font=f, fill="white", anchor="mm")


def _draw_tile(tile: Tile, size: int) -> Image.Image:
    c = tile.cosmetic
    light, dark = tile_colors(c)
    name_h = int(size * 0.22)
    img = Image.new("RGBA", (size, size + name_h), BG)
    img.paste(_gradient(size, light, dark), (0, 0))

    if tile.icon is not None:
        icon = tile.icon.copy()
        icon.thumbnail((size, size), Image.LANCZOS)
        img.alpha_composite(icon, ((size - icon.width) // 2, (size - icon.height) // 2))
    else:
        d = ImageDraw.Draw(img)
        d.text((size / 2, size / 2), "?", font=font(size // 2), fill=(255, 255, 255, 160), anchor="mm")

    d = ImageDraw.Draw(img)
    # Naambalk
    d.rectangle((0, size, size, size + name_h), fill=(10, 10, 18))
    d.rectangle((0, size, size, size + max(3, size // 50)), fill=light)
    pad = max(4, size // 25)
    name, f = _fit_text(d, c.name.upper(), size - 2 * pad, int(name_h * 0.42))
    has_price = tile.price is not None
    name_y = size + name_h * (0.33 if has_price else 0.55)
    d.text((size / 2, name_y), name, font=f, fill="white", anchor="mm")

    if has_price:
        p = tile.price
        pf = font(int(name_h * 0.32))
        txt = p.text
        tw = d.textlength(txt, font=pf)
        coin = int(name_h * 0.3) if p.amount else 0
        total = tw + (coin + 4 if coin else 0)
        x0 = (size - total) / 2
        py = size + name_h * 0.73
        if coin:
            draw_vbucks(d, int(x0), int(py - coin / 2), coin)
            x0 += coin + 4
        color = (255, 255, 255) if p.amount else SUBTLE_TEXT
        d.text((x0, py), txt, font=pf, fill=color, anchor="lm")
    return img


def render_grid(
    title: str,
    tiles: list[Tile],
    subtitle: str | None = None,
    total_value: int | None = None,
    max_tiles: int = 400,
    jpeg: bool = False,
) -> tuple[BytesIO, str]:
    """Geeft (afbeelding, bestandsnaam-extensie) terug. jpeg=True: altijd JPEG (veel kleiner)."""
    tiles = tiles[:max_tiles]
    n = max(1, len(tiles))
    size = 200 if n <= 60 else 150 if n <= 150 else 120
    gap = max(6, size // 20)
    cols = max(3, min(12, math.ceil(math.sqrt(n * 16 / 9))))
    rows = math.ceil(n / cols)
    tile_h = size + int(size * 0.22)
    margin = size // 4
    header_h = int(size * 0.62) + (int(size * 0.22) if subtitle else 0)
    width = max(margin * 2 + cols * size + (cols - 1) * gap, 900)
    height = margin + header_h + rows * tile_h + (rows - 1) * gap + margin

    canvas = Image.new("RGBA", (width, height), BG)
    d = ImageDraw.Draw(canvas)

    # Header
    value_w = int(size * 1.6) if total_value is not None else 0
    title, title_f = _fit_text(d, title, width - 2 * margin - value_w, int(size * 0.32), int(size * 0.16))
    d.text((margin, margin), title, font=title_f, fill=HEADER_TEXT)
    y = margin + int(size * 0.42)
    if subtitle:
        d.text((margin, y), subtitle, font=font(int(size * 0.14), bold=False), fill=SUBTLE_TEXT)
    if total_value is not None:
        vf = font(int(size * 0.24))
        vt = f"{total_value:,}".replace(",", ".")
        tw = d.textlength(vt, font=vf)
        coin = int(size * 0.24)
        x = width - margin - tw
        d.text((x, margin + coin / 2), vt, font=vf, fill="white", anchor="lm")
        draw_vbucks(d, int(x - coin - 8), margin, coin)
        lf = font(int(size * 0.11), bold=False)
        d.text((width - margin, margin + coin + 8), "TOTALE WAARDE", font=lf, fill=SUBTLE_TEXT, anchor="ra")

    top = margin + header_h
    # Rij centreren als het raster smaller is dan de afbeelding
    grid_w = cols * size + (cols - 1) * gap
    left = (width - grid_w) // 2
    for i, tile in enumerate(tiles):
        r, col = divmod(i, cols)
        x = left + col * (size + gap)
        yy = top + r * (tile_h + gap)
        canvas.alpha_composite(_draw_tile(tile, size), (x, yy))

    out = BytesIO()
    rgb = canvas.convert("RGB")
    ext = "jpg"
    if jpeg:
        rgb.save(out, "JPEG", quality=85, optimize=True)
    else:
        rgb.save(out, "PNG", optimize=True)
        ext = "png"
        if out.tell() > 8 * 1024 * 1024:  # Discord-limiet: dan JPEG
            out = BytesIO()
            rgb.save(out, "JPEG", quality=88)
            ext = "jpg"
    out.seek(0)
    return out, ext
