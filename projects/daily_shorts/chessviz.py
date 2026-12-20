"""Chess board shots for Shorts: real game positions from a PGN, pieces sliding move by move, arrows for the
mistake (red) and the better move (green), an evaluation bar and a move label.

Layout (1080x1920): label y 170-260, sub-label y 300, board 840x840 at y 350-1190 (spoken captions start
below it), eval bar on the left.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import chess
import chess.pgn
from PIL import Image, ImageDraw, ImageFont

from cards import BLACK, IMPACT, background, clean

W, H = 1080, 1920
BX, BY, SQ = 120, 350, 105
LIGHT, DARK = (238, 216, 178), (178, 134, 98)
LAST = (246, 214, 94, 110)
COLORS = {"red": (235, 64, 52), "green": (60, 200, 90), "yellow": (250, 200, 40), "blue": (70, 160, 255)}
GLYPH = {"k": "\u265a", "q": "\u265b", "r": "\u265c", "b": "\u265d", "n": "\u265e", "p": "\u265f"}
SYMBOLS = "/System/Library/Fonts/Apple Symbols.ttf"
FPS = 30


def load_game(pgn_path: str, round_: str | None = None) -> chess.pgn.Game:
    with open(pgn_path) as f:
        while (g := chess.pgn.read_game(f)):
            if round_ is None or g.headers.get("Round") == round_:
                return g
    raise ValueError(f"round {round_} not found in {pgn_path}")


def position(game: chess.pgn.Game, ply: int) -> chess.Board:
    b = game.board()
    for m in list(game.mainline_moves())[:ply]:
        b.push(m)
    return b


def _xy(sq: int, flip: bool) -> tuple[float, float]:
    f, r = chess.square_file(sq), chess.square_rank(sq)
    if flip:
        f, r = 7 - f, 7 - r
    return BX + f * SQ, BY + (7 - r) * SQ


def _piece(d: ImageDraw.ImageDraw, piece: chess.Piece, x: float, y: float, font) -> None:
    g = GLYPH[piece.symbol().lower()]
    fill, edge = ((255, 255, 255), (20, 20, 20)) if piece.color == chess.WHITE else ((25, 25, 25), (235, 235, 235))
    d.text((x + SQ / 2, y + SQ / 2 + 4), g, font=font, fill=fill, anchor="mm", stroke_width=3, stroke_fill=edge)


def _arrow(layer: Image.Image, a: int, b: int, color, flip: bool, alpha: float) -> None:
    d = ImageDraw.Draw(layer)
    (x0, y0), (x1, y1) = _xy(a, flip), _xy(b, flip)
    x0, y0, x1, y1 = x0 + SQ / 2, y0 + SQ / 2, x1 + SQ / 2, y1 + SQ / 2
    import math
    ang = math.atan2(y1 - y0, x1 - x0)
    head = 38
    xe, ye = x1 - head * 0.8 * math.cos(ang), y1 - head * 0.8 * math.sin(ang)
    rgba = (*color, int(215 * alpha))
    d.line([(x0, y0), (xe, ye)], fill=rgba, width=22)
    left = (x1 - head * math.cos(ang - 0.5), y1 - head * math.sin(ang - 0.5))
    right = (x1 - head * math.cos(ang + 0.5), y1 - head * math.sin(ang + 0.5))
    d.polygon([(x1, y1), left, right], fill=rgba)


def _eval_bar(d: ImageDraw.ImageDraw, ev: float | None, flip: bool) -> None:
    if ev is None:
        return
    x0, x1, top, bot = 48, 92, BY, BY + 8 * SQ
    frac = 0.5 + max(-5.0, min(5.0, ev)) / 10.0  # white's share of the bar
    split = bot - (bot - top) * frac if not flip else top + (bot - top) * frac
    d.rectangle([x0, top, x1, bot], fill=(30, 30, 30))
    if not flip:
        d.rectangle([x0, split, x1, bot], fill=(240, 240, 240))
    else:
        d.rectangle([x0, top, x1, split], fill=(240, 240, 240))
    txt = f"{ev:+.1f}"
    d.text(((x0 + x1) / 2, bot + 28), txt, font=ImageFont.truetype(BLACK, 30), fill=(255, 255, 255), anchor="mm")


def frame(board: chess.Board, *, moving=None, arrows=(), highlight=(), last=None, label="", label_color="yellow",
          sub="", ev=None, flip=False, arrow_alpha=1.0) -> Image.Image:
    """moving = (piece, from_sq, to_sq, t in 0..1): draw that piece in flight and leave from_sq empty."""
    img = background()
    d = ImageDraw.Draw(img)
    font = ImageFont.truetype(SYMBOLS, int(SQ * 0.86))
    coord = ImageFont.truetype(BLACK, 20)
    for sq in chess.SQUARES:
        x, y = _xy(sq, flip)
        light = (chess.square_file(sq) + chess.square_rank(sq)) % 2 == 1
        d.rectangle([x, y, x + SQ, y + SQ], fill=LIGHT if light else DARK)
    over = Image.new("RGBA", img.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(over)
    for sq in ([last.from_square, last.to_square] if last else []):
        x, y = _xy(sq, flip)
        od.rectangle([x, y, x + SQ, y + SQ], fill=LAST)
    for sq, col in highlight:
        x, y = _xy(chess.parse_square(sq), flip)
        od.rectangle([x + 4, y + 4, x + SQ - 4, y + SQ - 4], outline=(*COLORS[col], 255), width=8)
    img.paste(over, (0, 0), over)
    d = ImageDraw.Draw(img)
    for i in range(8):  # file and rank letters
        f = "abcdefgh"[7 - i if flip else i]
        r = str(i + 1 if flip else 8 - i)
        d.text((BX + i * SQ + SQ - 14, BY + 8 * SQ - 22), f, font=coord, fill=(60, 40, 20))
        d.text((BX + 5, BY + i * SQ + 3), r, font=coord, fill=(60, 40, 20))
    skip = moving[1] if moving else None
    for sq, piece in board.piece_map().items():
        if sq != skip:
            _piece(d, piece, *_xy(sq, flip), font)
    if moving:
        piece, a, b, t = moving
        (xa, ya), (xb, yb) = _xy(a, flip), _xy(b, flip)
        e = t * t * (3 - 2 * t)
        _piece(d, piece, xa + (xb - xa) * e, ya + (yb - ya) * e, font)
    if arrows:
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        for a, b, col in arrows:
            _arrow(layer, chess.parse_square(a), chess.parse_square(b), COLORS[col], flip, arrow_alpha)
        img.paste(layer, (0, 0), layer)
        d = ImageDraw.Draw(img)
    _eval_bar(d, ev, flip)
    if label:
        lf = ImageFont.truetype(IMPACT, 80)
        text = clean(label, IMPACT)
        tw = d.textlength(text, font=lf)
        d.rounded_rectangle([(W - tw) / 2 - 30, 170, (W + tw) / 2 + 30, 262], radius=22, fill=COLORS[label_color])
        d.text((W / 2, 216), text, font=lf, fill=(255, 255, 255) if label_color in ("red", "green", "blue") else (15, 15, 15),
               anchor="mm", stroke_width=0)
    if sub:
        d.text((W / 2, 304), clean(sub, BLACK), font=ImageFont.truetype(BLACK, 38), fill=(255, 255, 255), anchor="mm")
    return img


def make_clip(spec: dict, seconds: float, out_mp4: Path, pgn_path: str) -> Path:
    """spec: {"round": "12.1", "ply": N, "moves": ["Kd2", ...], "arrows": [["d2","c1","green"]], "highlight": [["d2","red"]],
    "label": "26. Kd2??", "label_color": "red", "sub": "...", "eval": -2.7, "eval_after": ..., "flip": false}
    Moves animate first (each ~0.45 s), then arrows and highlights fade in and hold until `seconds`."""
    game = load_game(pgn_path, spec.get("round"))
    board = position(game, int(spec.get("ply", 0)))
    flip = bool(spec.get("flip"))
    n_total = max(int(seconds * FPS), FPS)
    common = dict(label=spec.get("label", ""), label_color=spec.get("label_color", "yellow"), sub=spec.get("sub", ""),
                  flip=flip)
    ev = spec.get("eval")
    frames: list[Image.Image] = []
    last = None
    for _ in range(int(0.35 * FPS)):
        frames.append(frame(board, last=last, ev=ev, **common))
    for san in spec.get("moves", []):
        mv = board.parse_san(san)
        piece = board.piece_at(mv.from_square)
        slide = int(0.35 * FPS)
        for k in range(slide):
            frames.append(frame(board, moving=(piece, mv.from_square, mv.to_square, (k + 1) / slide), last=last, ev=ev,
                                **common))
        board.push(mv)
        last = mv
        if spec.get("eval_after") is not None:
            ev = spec["eval_after"]
        for _ in range(int(0.12 * FPS)):
            frames.append(frame(board, last=last, ev=ev, **common))
    arrows = [tuple(a) for a in spec.get("arrows", [])]
    highlight = [tuple(h) for h in spec.get("highlight", [])]
    fade = int(0.3 * FPS)
    k, img = 0, None
    while len(frames) < n_total:
        if k <= fade:  # arrows fade in, then the final picture is held
            alpha = min(1.0, (k + 1) / fade)
            img = frame(board, arrows=arrows, highlight=highlight if alpha >= 1 else (), last=last, ev=ev,
                        arrow_alpha=alpha, **common)
        frames.append(img)
        k += 1
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    enc = subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
                            "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "16",
                            str(out_mp4)], stdin=subprocess.PIPE)
    for im in frames:
        enc.stdin.write(im.tobytes())
    enc.stdin.close()
    if enc.wait():
        raise RuntimeError(f"ffmpeg failed writing {out_mp4}")
    frames[-1].save(out_mp4.with_suffix(".png"))
    return out_mp4


def still(spec: dict, out_png: Path, pgn_path: str) -> Path:
    """The final position of a board shot (with arrows), used as the shot's still image."""
    game = load_game(pgn_path, spec.get("round"))
    board = position(game, int(spec.get("ply", 0)))
    last = None
    for san in spec.get("moves", []):
        last = board.parse_san(san)
        board.push(last)
    ev = spec.get("eval_after", spec.get("eval"))
    frame(board, arrows=[tuple(a) for a in spec.get("arrows", [])], highlight=[tuple(h) for h in spec.get("highlight", [])],
          last=last, ev=ev, label=spec.get("label", ""), label_color=spec.get("label_color", "yellow"),
          sub=spec.get("sub", ""), flip=bool(spec.get("flip"))).save(out_png)
    return out_png
