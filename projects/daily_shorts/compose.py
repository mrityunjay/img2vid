"""Final compositing: word-by-word captions and pop-in overlays on top of the motion video, plus audio.

The ffmpeg build here has no libass, so captions are drawn per frame with Pillow (cached per caption
state) and alpha-blended in NumPy only inside their bounding boxes.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

from cards import BLACK, H, W, clean, font

CAPTION_Y = 1330          # vertical centre of the caption block
CAPTION_MAX_W = 960
WORD_COLOR = (255, 255, 255)
ACTIVE_COLOR = (255, 214, 10)
SPEAKER_COLORS = {"F": (255, 214, 10), "M": (80, 220, 255)}  # highlight colour tells viewers who is speaking
POP = 0.2                 # seconds for overlays/captions to fade in


# ---- word timing ----------------------------------------------------------------------------------

def word_times(text: str, start: float, end: float) -> list[tuple[str, float, float]]:
    """Spread a spoken segment's duration over its words, weighting long words and punctuation pauses."""
    words = text.split()
    if not words:
        return []
    weights = []
    for w in words:
        core = re.sub(r"[^\w']", "", w)
        wt = 1.2 + len(core) * 0.55 + (1.6 if re.search(r"[,;:]$", w) else 0) + (2.2 if re.search(r"[.!?]$", w) else 0)
        weights.append(wt)
    total = sum(weights)
    out, t = [], start
    for w, wt in zip(words, weights):
        d = (end - start) * wt / total
        out.append((w, t, t + d))
        t += d
    return out


def chunk(words: list[tuple[str, float, float]], max_words: int = 4, max_chars: int = 24) -> list[list]:
    """Group one sentence's words into caption lines of a few words, breaking after punctuation; a short tail
    is merged into the previous line so no line is a stranded word."""
    chunks, cur = [], []
    for w in words:
        cur.append(w)
        text = " ".join(x[0] for x in cur)
        if len(cur) >= max_words or len(text) >= max_chars or re.search(r"[.,!?;:]$", w[0]):
            chunks.append(cur)
            cur = []
    if cur:
        if chunks and len(cur) == 1 and len(chunks[-1]) <= 4:
            chunks[-1] += cur
        else:
            chunks.append(cur)
    return chunks


# ---- drawing --------------------------------------------------------------------------------------

class _Sprite:
    """An RGBA image positioned on the frame, stored as float arrays cropped to its bounding box."""

    def __init__(self, rgba: Image.Image):
        arr = np.asarray(rgba).astype(np.float32) / 255.0
        ys, xs = np.nonzero(arr[..., 3] > 0.004)
        if len(ys) == 0:
            self.empty = True
            return
        self.empty = False
        self.y0, self.y1, self.x0, self.x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
        crop = arr[self.y0:self.y1, self.x0:self.x1]
        self.rgb, self.a = crop[..., :3], crop[..., 3:4]

    def draw(self, frame: np.ndarray, scale: float = 1.0, alpha: float = 1.0) -> None:
        if self.empty or alpha <= 0:
            return
        rgb, a = self.rgb, self.a
        y0, x0 = self.y0, self.x0
        if abs(scale - 1) > 0.005:
            h, w = rgb.shape[:2]
            nh, nw = max(1, int(h * scale)), max(1, int(w * scale))
            rgb = cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_LINEAR)
            a = cv2.resize(a, (nw, nh), interpolation=cv2.INTER_LINEAR)[..., None]
            y0, x0 = y0 + (h - nh) // 2, x0 + (w - nw) // 2
        h, w = rgb.shape[:2]
        fy0, fx0 = max(0, y0), max(0, x0)
        fy1, fx1 = min(frame.shape[0], y0 + h), min(frame.shape[1], x0 + w)
        if fy1 <= fy0 or fx1 <= fx0:
            return
        sub_rgb = rgb[fy0 - y0:fy1 - y0, fx0 - x0:fx1 - x0]
        sub_a = a[fy0 - y0:fy1 - y0, fx0 - x0:fx1 - x0] * alpha
        region = frame[fy0:fy1, fx0:fx1].astype(np.float32) / 255.0
        frame[fy0:fy1, fx0:fx1] = ((region * (1 - sub_a) + sub_rgb * sub_a) * 255).astype(np.uint8)


def _caption_image(words: list[str], active: int, active_color=ACTIVE_COLOR) -> Image.Image:
    texts = [clean(w.upper(), BLACK) for w in words]
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    size = 100
    while True:
        f = font(BLACK, size)
        space = d.textlength(" ", font=f)
        widths = [d.textlength(t, font=f) for t in texts]
        lines, cur, cur_w = [], [], 0.0
        for i, wd in enumerate(widths):
            add = wd + (space if cur else 0)
            if cur and cur_w + add > CAPTION_MAX_W:
                lines.append(cur)
                cur, cur_w = [], 0.0
                add = wd
            cur.append(i)
            cur_w += add
        lines.append(cur)
        if len(lines) <= 2 or size <= 56:
            break
        size -= 6
    line_h = int(size * 1.18)
    y = CAPTION_Y - line_h * len(lines) // 2
    for line in lines:
        lw = sum(widths[i] for i in line) + space * (len(line) - 1)
        x = (W - lw) / 2
        for i in line:
            col = active_color if i == active else WORD_COLOR
            d.text((x, y), texts[i], font=f, fill=col, stroke_width=11, stroke_fill=(0, 0, 0))
            x += widths[i] + space
        y += line_h
    return img


def _pop(t_since: float) -> tuple[float, float]:
    """(scale, alpha) for something that appeared t_since seconds ago: a soft fade with a slight settle, no bounce."""
    if t_since >= POP:
        return 1.0, 1.0
    u = max(0.0, t_since / POP)
    return 0.96 + 0.04 * u, u


# ---- main -----------------------------------------------------------------------------------------

def compose(base: Path, out: Path, audio: Path, overlays: list[tuple[Path, float, float]],
            captions: list[list[tuple[str, float, float]]], fps: int = 30, colors: list | None = None) -> None:
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=nb_frames:format=duration", "-of", "csv=p=0", str(base)],
                           capture_output=True, text=True).stdout.split()
    duration = float(probe[-1])
    n_frames = int(round(duration * fps))

    ov_sprites = [(_Sprite(Image.open(p).convert("RGBA")), s, e) for p, s, e in overlays]
    cap_cache: dict[tuple[int, int], _Sprite] = {}

    dec = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(base), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                           stdout=subprocess.PIPE)
    enc = subprocess.Popen(
        ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps),
         "-i", "-", "-i", str(audio), "-map", "0:v", "-map", "1:a",
         "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-ar", "48000",
         "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-t", f"{duration:.3f}", str(out)],
        stdin=subprocess.PIPE)
    frame_bytes = W * H * 3
    try:
        for f in range(n_frames):
            buf = dec.stdout.read(frame_bytes)
            if len(buf) < frame_bytes:
                break
            frame = np.frombuffer(buf, np.uint8).reshape(H, W, 3).copy()
            t = f / fps
            for sprite, s, e in ov_sprites:
                if s <= t < e:
                    scale, alpha = _pop(t - s)
                    alpha = min(alpha, max(0.0, (e - t) / 0.12))  # quick fade-out
                    sprite.draw(frame, scale, alpha)
            for ci, ch in enumerate(captions):
                nxt = captions[ci + 1][0][1] if ci + 1 < len(captions) else ch[-1][2] + 0.4
                if ch[0][1] <= t < min(nxt, ch[-1][2] + 0.35):  # hold the line briefly so it can be read
                    active = next((i for i, w in enumerate(ch) if w[1] <= t < w[2]), len(ch) - 1)
                    key = (ci, active)
                    if key not in cap_cache:
                        col = colors[ci] if colors else ACTIVE_COLOR
                        cap_cache[key] = _Sprite(_caption_image([w[0] for w in ch], active, col))
                    scale, alpha = _pop(t - ch[0][1])
                    cap_cache[key].draw(frame, 1.0, alpha)  # captions never scale: steady text is easier to read
                    break
            enc.stdin.write(frame.tobytes())
            if f % fps == 0:
                sys.stderr.write(f"\rcompositing {100 * (f + 1) // n_frames:3d}%")
                sys.stderr.flush()
    finally:
        sys.stderr.write("\n")
        enc.stdin.close()
        dec.stdout.close()
        dec.wait()
        if enc.wait() != 0:
            raise RuntimeError("ffmpeg encode failed while compositing")
