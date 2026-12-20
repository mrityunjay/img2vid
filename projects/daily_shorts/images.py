"""Fetch freely licensed photos from Wikimedia Commons, or generate illustrations with FLUX (img2vid imagine)."""
from __future__ import annotations

import json
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://commons.wikimedia.org/w/api.php"
UA = "daily-shorts/1.1 (personal YouTube Shorts tool; https://commons.wikimedia.org/wiki/Commons:Reusing_content_outside_Wikimedia)"
REPO = Path(__file__).resolve().parents[2]
IMG2VID = REPO / ".venv" / "bin" / "img2vid"
# Licenses that allow commercial reuse with modification (text overlays). NC/ND are rejected.
FREE = re.compile(r"^(public domain|pd|cc0|cc by(-sa)? [\d.]+)", re.I)


def _fetch(url: str, timeout: int = 60) -> bytes:
    """GET with Wikimedia-friendly pacing: 1 s between requests, back off on HTTP 429/503."""
    for attempt, wait in enumerate((0, 5, 15, 40)):
        time.sleep(max(wait, 1.0))
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code not in (429, 503) or attempt == 3:
                raise
            print(f"wikimedia rate limit ({e.code}); retrying")
    raise RuntimeError("unreachable")


def _get(params: dict) -> dict:
    return json.loads(_fetch(f"{API}?{urllib.parse.urlencode(params)}", 30))


def _plain(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html or "")).strip()


def commons(query: str, dest: Path, exclude: set | None = None) -> dict | None:
    """Best freely licensed photo for `query`; retries with a shorter query when nothing qualifies."""
    words = query.split()
    if len(words) <= 3 and all(re.sub(r"[^\w]", "", w).isalpha() for w in words):
        # names: never shorten "A B C" to "A B" (another person). Commons often files Indian names surname-first
        # ("Dommaraju Gukesh"), so try the reversed name, but only for files named after it or filed in a category containing it.
        info = _commons_once(query, dest, exclude or set())
        if not info and len(words) == 2:
            info = _commons_once(f"{words[1]} {words[0]}", dest, exclude or set(), need_category=True)
        return info
    for n in range(len(words), 0, -1):
        if n < len(words) and n < 2 and len(words) > 1:
            break  # one leftover word ("Stadium") is too vague to be useful
        info = _commons_once(" ".join(words[:n]), dest, exclude or set())
        if info:
            return info
    return None


STOP = {"the", "and", "for", "with", "from", "india", "indian", "new", "photo", "image", "view"}
# Never use files whose title/description/categories mention these, whatever the query.
BLOCK = re.compile(r"\b(nude|nudity|naked|porn|pornographic|erotic|adult film|adult actress|lingerie|topless|"
                   r"sex|sexual|fetish|playboy|penthouse|xxx|corpse|dead body|execution|gore)\b", re.I)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", s.lower())


def _relevant(query: str, haystack: str) -> bool:
    """The file's title/description/categories must match the query:
    - 1-2 words, or a 3-word name with no digits (a person): every word must appear;
    - longer queries: at least two thirds of the words;
    - and the matched words of a short query must appear side by side, in order, so "Faisal Malik"
      does not match "Al-Malik Faisal Hall"."""
    core = re.sub(r"\(.*?\)", " ", query)  # "Jitendra Kumar (actor)" -> name part only
    tokens = [t for t in _norm(core).split() if len(t) > 2 and t not in STOP] or _norm(core).split()
    hay = " " + " ".join(_norm(haystack).split()) + " "
    present = [t for t in tokens if f" {t} " in hay or (len(t) > 5 and t in hay)]
    strict = len(tokens) <= 2 or (len(tokens) == 3 and all(t.isalpha() for t in tokens))
    need = len(tokens) if strict else -(-2 * len(tokens) // 3)
    if len(present) < need:
        return False
    if len(tokens) <= 3 and len(present) >= 2:
        return f" {' '.join(present)} " in hay
    return True


def _commons_once(query: str, dest: Path, exclude: set, need_category: bool = False) -> dict | None:
    # Full-screen 9:16 crops of landscape photos need a tall source, so ask for a large rendition.
    data = _get({"action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
                 "gsrsearch": f"{query} filetype:bitmap", "gsrlimit": 25, "prop": "imageinfo",
                 "iiprop": "url|size|extmetadata", "iiurlwidth": 2400,
                 "iiextmetadatafilter": "LicenseShortName|Artist|ObjectName|ImageDescription|Categories"})
    pages = sorted((data.get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 99))
    words = [w.lower() for w in query.split() if len(w) > 2]
    best, best_score = None, -1e9
    for p in pages:
        ii = (p.get("imageinfo") or [{}])[0]
        meta = ii.get("extmetadata", {})
        lic = _plain(meta.get("LicenseShortName", {}).get("value", ""))
        if not FREE.match(lic) or ii.get("height", 0) < 700 or ii.get("width", 0) < 500 or p["title"] in exclude:
            continue
        text = " ".join([p["title"], _plain(meta.get("ImageDescription", {}).get("value", "")),
                         _plain(meta.get("Categories", {}).get("value", "")).replace("|", " "),
                         _plain(meta.get("ObjectName", {}).get("value", ""))])
        if BLOCK.search(text) or not _relevant(query, text):
            continue
        if need_category:  # reversed-name retry: the file must be named after that person, or filed under them
            phrase = " ".join(_norm(query).split())
            cats = [" ".join(_norm(c).split()) for c in _plain(meta.get("Categories", {}).get("value", "")).split("|")]
            title_n = " ".join(_norm(p["title"].removeprefix("File:")).split())
            whole = re.compile(rf"^(d )?{re.escape(phrase)}( (in|at|with|during|on|and|playing|portrait|jpg|png)\b| \d|$)")
            if not (whole.match(title_n) or any(whole.match(c) for c in cats)):  # "Malik Faisal Awan" is someone else
                continue
        title = p["title"].lower()
        aspect = ii["height"] / ii["width"]
        score = -p.get("index", 20) + 6 * sum(w in title for w in words) + (4 if aspect >= 0.9 else 0) \
            + min(ii["height"], 1600) / 400 - (10 if any(k in title for k in ("logo", "map", "signature", ".svg")) else 0)
        if score > best_score:
            best, best_score = (p, ii, lic, meta), score
    if not best:
        return None
    p, ii, lic, meta = best
    dest.write_bytes(_fetch(ii.get("thumburl") or ii["url"]))
    return {"file": str(dest), "title": p["title"].removeprefix("File:"), "page": p["title"], "license": lic,
            "author": _plain(meta.get("Artist", {}).get("value", "")) or "unknown", "url": ii.get("descriptionurl", "")}


def ai(prompt: str, dest: Path, seed: int = 0) -> dict | None:
    proc = subprocess.run([str(IMG2VID), "imagine", prompt, "-o", str(dest), "--aspect", "9:16", "--seed", str(seed)],
                          capture_output=True, text=True, timeout=1800)
    if proc.returncode != 0 or not dest.exists():
        print(f"warning: imagine failed: {proc.stderr[-500:]}")
        return None
    return {"file": str(dest), "title": "AI-generated illustration", "license": "generated (FLUX.1-schnell)",
            "author": "AI", "url": "", "ai": True}


def fetch_all(images: list[dict], out_dir: Path, allow_ai: bool = True, used: set | None = None) -> tuple[dict, list[dict]]:
    """Returns ({id: path}, [credit]). Images not in `used` are skipped; finished images are reused."""
    out_dir.mkdir(parents=True, exist_ok=True)
    paths, credits, taken = {}, [], set()  # taken: Commons files already used, so two ids never get the same photo
    for i, im in enumerate(images):
        iid = im.get("id") or f"img{i}"
        if used is not None and iid not in used:
            print(f"image {iid}: not used by any card, skipped")
            continue
        sidecar = out_dir / f"{iid}.json"
        info = None
        try:
            if sidecar.exists() and Path(json.loads(sidecar.read_text())["file"]).exists():
                info = json.loads(sidecar.read_text())
            elif im.get("kind") == "board":  # chess position from a PGN, rendered locally (see chessviz.py)
                import chessviz
                png = chessviz.still(im["board"], out_dir / f"{iid}.png", im["pgn"])
                info = {"file": str(png), "title": "Chess board (game PGN)", "license": "generated", "author": "",
                        "url": "", "generated": True}
            elif im.get("kind") == "ai":
                info = ai(im["prompt"], out_dir / f"{iid}.png", seed=i) if allow_ai else None
            else:
                info = commons(im["query"], out_dir / f"{iid}.jpg", taken)
            if info:
                sidecar.write_text(json.dumps(info, ensure_ascii=False))
                taken.add(info.get("page", ""))
        except Exception as e:
            print(f"warning: image {iid} failed: {e}")
        if info:
            paths[iid] = info["file"]
            credits.append(info)
        print(f"image {iid}: {info['title'] + ' (' + info['license'] + ')' if info else 'none, card uses plain background'}")
    return paths, credits
