"""Transparent 1080x1920 text overlays (drawn over moving video) and thumbnails for daily Shorts.

Layout zones (Shorts UI covers the very top and the bottom ~20%):
    overlays  y 170-1000   (top half, above the subject's face only when the photo is framed low)
    captions  y 1180-1480  (drawn by compose.py)
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

W, H = 1080, 1920
GOLD, WHITE, GREY, RED, GREEN = (245, 197, 66), (255, 255, 255), (200, 206, 216), (235, 87, 87), (80, 200, 120)
SLATE, INK = (120, 140, 180), (10, 12, 20)
TONE = {"good": GREEN, "bad": RED, "neutral": GOLD}
IMPACT = "/System/Library/Fonts/Supplemental/Impact.ttf"
BLACK = "/System/Library/Fonts/Supplemental/Arial Black.ttf"
BOLD = "/System/Library/Fonts/Supplemental/Arial Bold.ttf"
MAX_W = 940
TOP = 190

SUBSTITUTE = {"\u20b9": "Rs ", "\u2014": "-", "\u2013": "-", "\u2018": "'", "\u2019": "'"}
_glyph_cache: dict[tuple[str, str], bool] = {}


def font(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size)


def _has_glyph(path: str, ch: str) -> bool:
    key = (path, ch)
    if key not in _glyph_cache:
        missing = font(path, 48).getmask("\uffff")
        m = font(path, 48).getmask(ch)
        _glyph_cache[key] = ch.isspace() or not (m.size == missing.size and bytes(m) == bytes(missing))
    return _glyph_cache[key]


def clean(text: str, path: str) -> str:
    """Replace characters the font cannot draw (e.g. the rupee sign in Impact) so no tofu boxes appear."""
    out = []
    for ch in str(text):
        if _has_glyph(path, ch):
            out.append(ch)
        elif ch in SUBSTITUTE:
            out.append(SUBSTITUTE[ch])
    return " ".join("".join(out).split())


def background(w: int = W, h: int = H) -> Image.Image:
    img = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(img)
    for y in range(h):
        t = y / h
        d.line([(0, y), (w, y)], fill=(int(8 + 14 * t), int(12 + 16 * t), int(24 + 26 * t)))
    return img


def _wrap(d, text, f, max_w):
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if line and d.textlength(trial, font=f) > max_w:
            lines.append(line)
            line = word
        else:
            line = trial
    return lines + [line] if line else lines


def fit(d, text, path, size, max_w=MAX_W, max_lines=2, min_size=34):
    """Largest font <= size whose wrapped lines fit max_w and max_lines."""
    text = clean(text, path)
    while True:
        f = font(path, size)
        lines = _wrap(d, text, f, max_w)
        if size <= min_size or (len(lines) <= max_lines and all(d.textlength(l, font=f) <= max_w for l in lines)):
            return f, lines
        size -= 4


def block(d, y, text, path, size, fill=WHITE, max_lines=2, max_w=MAX_W, stroke=0, gap=1.1, x=None):
    """Draw centred (or left-aligned at x) wrapped text; return the y below it."""
    if not text:
        return y
    f, lines = fit(d, str(text), path, size, max_w, max_lines)
    for line in lines:
        lx = x if x is not None else (W - d.textlength(line, font=f)) / 2
        d.text((lx, y), line, font=f, fill=fill, stroke_width=stroke, stroke_fill=(0, 0, 0))
        y += int(f.size * gap)
    return y


def pill(d, y, text, size=48, bg=GOLD, fg=INK, max_w=900):
    if not text:
        return y
    text = clean(str(text).upper(), BLACK)
    f, _ = fit(d, text, BLACK, size, max_w - 56, 1)
    w = d.textlength(text, font=f)
    x0 = (W - w) / 2 - 28
    d.rounded_rectangle([x0, y, x0 + w + 56, y + f.size + 34], radius=22, fill=bg)
    d.text((x0 + 28, y + 12), text, font=f, fill=fg)
    return y + f.size + 34


def _layer():
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    return img, ImageDraw.Draw(img)


def _shadow(img: Image.Image, radius: int = 14, opacity: float = 0.75) -> Image.Image:
    """Soft dark halo behind everything drawn, so text reads on any photo."""
    alpha = img.getchannel("A").filter(ImageFilter.GaussianBlur(radius)).point(lambda a: int(min(255, a * 1.6) * opacity))
    halo = Image.new("RGBA", img.size, (0, 0, 0, 0))
    halo.putalpha(alpha)
    return Image.alpha_composite(halo, img)


# ---- overlay types ------------------------------------------------------------------------------

def headline(o):
    img, d = _layer()
    y = TOP
    if o.get("badge"):
        y = pill(d, y, o["badge"], 46, bg=RED, fg=WHITE) + 24
    y = block(d, y, str(o.get("text", "")).upper(), IMPACT, 150, GOLD, 3, stroke=6, gap=1.05)
    if o.get("sub"):
        pill(d, y + 20, o["sub"], 50, bg=(255, 255, 255), fg=INK)
    return img


def number(o):
    img, d = _layer()
    y = TOP
    if o.get("pre"):
        y = pill(d, y, o["pre"], 48) + 10
    y = block(d, y, o.get("value"), IMPACT, 260, GOLD, 1, stroke=8, gap=1.02)
    block(d, y, str(o.get("post", "")).upper(), BLACK, 64, WHITE, 2, stroke=5)
    return img


def list_card(o):
    img, d = _layer()
    y = block(d, TOP, str(o.get("title", "")).upper(), IMPACT, 120, GOLD, 1, stroke=6) + 20
    for it in (o.get("items") or [])[:4]:
        col = TONE.get(it.get("tone"), GOLD)
        d.rounded_rectangle([90, y, 990, y + 130], radius=26, fill=(12, 16, 28, 215))
        d.rounded_rectangle([90, y, 112, y + 130], radius=8, fill=col)
        block(d, y + 14, str(it.get("label", "")).upper(), BLACK, 50, col, 1, max_w=830, x=140)
        block(d, y + 74, it.get("detail"), BOLD, 42, WHITE, 1, max_w=830, x=140)
        y += 150
    return img


def bars(o):
    img, d = _layer()
    rows = [r for r in (o.get("rows") or [])[:4] if isinstance(r.get("value"), (int, float))]
    y = block(d, TOP, str(o.get("title", "")).upper(), IMPACT, 120, GOLD, 1, stroke=6) + 20
    d.rounded_rectangle([70, y, 1010, y + 30 + 150 * len(rows)], radius=30, fill=(12, 16, 28, 210))
    y += 25
    top = max((r["value"] for r in rows), default=1) or 1
    for r in rows:
        block(d, y, r.get("label"), BLACK, 46, WHITE, 1, max_w=840, x=110)
        y += 62
        bw = max(40, int(840 * r["value"] / top))
        d.rounded_rectangle([110, y, 110 + bw, y + 62], radius=14, fill=GOLD if r["value"] == top else SLATE)
        label = clean(str(r.get("display") or r["value"]), BLACK)
        lf = font(BLACK, 42)
        inside = bw > d.textlength(label, font=lf) + 60
        lx = 110 + bw - d.textlength(label, font=lf) - 20 if inside else 110 + bw + 16
        d.text((lx, y + 8), label, font=lf, fill=INK if inside else WHITE)
        y += 88
    return img


RENDERERS = {"headline": headline, "number": number, "list": list_card, "bars": bars}


MIDDLE_BOTTOM = 1160  # lowest y for an overlay moved off a face: just above the captions


def render_overlay(overlay: dict, out: Path, avoid_face: bool = False) -> Path:
    """Draw an overlay at the top; with avoid_face, slide it down so it ends just above the captions
    (faces in portraits sit in the top third, so the band above the captions is usually clear)."""
    img = RENDERERS[overlay["type"]](overlay)
    if avoid_face:
        box = img.getchannel("A").getbbox()
        if box:
            shift = max(0, MIDDLE_BOTTOM - box[3])
            moved = Image.new("RGBA", img.size, (0, 0, 0, 0))
            moved.paste(img, (0, shift))
            img = moved
    _shadow(img).save(out)
    return out


# ---- thumbnails ---------------------------------------------------------------------------------

def _photo(path, size, centering=(0.5, 0.3)):
    img = ImageOps.fit(ImageOps.exif_transpose(Image.open(path)).convert("RGB"), size, centering=centering)
    return ImageEnhance.Contrast(img).enhance(1.08)


def _outlined(d, xy, text, f, fill, stroke=8, anchor="mm"):
    d.text(xy, text, font=f, fill=fill, stroke_width=stroke, stroke_fill=(0, 0, 0), anchor=anchor)


def thumbnails(t: dict, photo: str | None, out_dir: Path, focus=(0.5, 0.25)) -> tuple[Path, Path]:
    line1, line2 = clean(str(t.get("line1", "")).upper(), IMPACT), clean(str(t.get("line2", "")).upper(), IMPACT)
    banner, badge = clean(str(t.get("banner", "")).upper(), IMPACT), clean(str(t.get("badge", "")).upper(), BLACK)

    # vertical 1080x1920
    img = background()
    if photo:
        img.paste(_photo(photo, (W, 1300), focus), (0, 0))
        mask = Image.new("L", (W, 1300), 0)
        md = ImageDraw.Draw(mask)
        for y in range(700, 1300):
            md.line([(0, y), (W, y)], fill=int(255 * ((y - 700) / 600) ** 1.4))
        img.paste(background(W, 1300), (0, 0), mask)
    d = ImageDraw.Draw(img)
    if badge:
        f, _ = fit(d, badge, BLACK, 54, 600, 1)
        bw = d.textlength(badge, font=f) + 60
        d.rounded_rectangle([60, 120, 60 + bw, 220], radius=20, fill=RED)
        d.text((60 + bw / 2, 170), badge, font=f, fill=WHITE, anchor="mm")
    f1, _ = fit(d, line1, IMPACT, 170, 960, 1)
    _outlined(d, (W / 2, 1060), line1, f1, WHITE)
    f2, _ = fit(d, line2, IMPACT, 190, 940, 1)
    _outlined(d, (W / 2, 1270), line2, f2, GOLD, 10)
    if banner:
        fb, _ = fit(d, banner, IMPACT, 120, 760, 1)
        bw = d.textlength(banner, font=fb) + 80
        d.rounded_rectangle([(W - bw) / 2, 1430, (W + bw) / 2, 1580], radius=28, fill=RED)
        d.text((W / 2, 1505), banner, font=fb, fill=WHITE, anchor="mm")
    vert = out_dir / "thumbnail_vertical.jpg"
    img.save(vert, quality=95)

    # landscape 1280x720
    LW, LH = 1280, 720
    img = background(LW, LH)
    if photo:
        img.paste(_photo(photo, (620, LH), focus), (LW - 620, 0))
        mask = Image.new("L", (620, LH), 0)
        md = ImageDraw.Draw(mask)
        for x in range(260):
            md.line([(x, 0), (x, LH)], fill=int(255 * (1 - x / 260) ** 1.4))
        img.paste(background(620, LH), (LW - 620, 0), mask)
    d = ImageDraw.Draw(img)
    if badge:
        f, _ = fit(d, badge, BLACK, 38, 500, 1)
        bw = d.textlength(badge, font=f) + 50
        d.rounded_rectangle([50, 50, 50 + bw, 120], radius=16, fill=RED)
        d.text((50 + bw / 2, 85), badge, font=f, fill=WHITE, anchor="mm")
    f1, _ = fit(d, line1, IMPACT, 130, 700, 1)
    _outlined(d, (50, 150), line1, f1, WHITE, 6, anchor="la")
    f2, _ = fit(d, line2, IMPACT, 210, 720, 1)
    _outlined(d, (50, 300), line2, f2, GOLD, 8, anchor="la")
    if banner:
        fb, _ = fit(d, banner, IMPACT, 88, 640, 1)
        bw = d.textlength(banner, font=fb) + 60
        d.rounded_rectangle([50, 560, 50 + bw, 670], radius=22, fill=RED)
        d.text((50 + bw / 2, 615), banner, font=fb, fill=WHITE, anchor="mm")
    land = out_dir / "thumbnail_landscape.jpg"
    img.save(land, quality=95)
    return vert, land
