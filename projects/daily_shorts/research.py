"""Daily topic research: Google Trends RSS seeds + headless Devin web research -> spec.json."""
from __future__ import annotations

import json
import re
import subprocess
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

HERE = Path(__file__).parent
TRENDS_URL = "https://trends.google.com/trending/rss?geo={geo}"
HT = "{https://trends.google.com/trending/rss}"
OVERLAY_TYPES = {"headline", "number", "list", "bars"}


def fetch_trends(geo: str, limit: int = 25) -> list[dict]:
    req = urllib.request.Request(TRENDS_URL.format(geo=geo), headers={"User-Agent": "daily-shorts/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        root = ET.fromstring(r.read())
    out = []
    for item in root.iter("item"):
        news = [n.findtext(f"{HT}news_item_title", "") for n in item.findall(f"{HT}news_item")]
        out.append({"query": item.findtext("title", ""), "traffic": item.findtext(f"{HT}approx_traffic", ""),
                    "news": [n for n in news if n][:2]})
    return out[:limit]


def budget(seconds: int, lang: str = "english") -> dict:
    """Script size for a target length. Kokoro English at ~1.2x speaks about 2.7 words per second; the Hindi
    voices are slower (about 2.1 caption words per second at 1.12x), so Hinglish scripts are shorter."""
    rate = (1.75, 2.1) if lang == "hinglish" else (2.35, 2.8)
    words = (round(seconds * rate[0]), round(seconds * rate[1]))
    shots = (max(10, round(seconds / 3.8)), round(seconds / 2.6))
    return {"seconds": seconds, "words": words, "shots": shots,
            "photos": (8, 12) if seconds <= 70 else (12, 18), "ai": (2, 3) if seconds <= 70 else (3, 4)}


ANCHOR_RULES = {
    "solo": '- One narrator: set "speaker" to "F" on every shot.',
    "duo": """- Two news anchors present it together, like a TV news desk: "F" is the lead female anchor and "M" is the
  male co-anchor. Set "speaker" on every shot. F opens with the hook. Hand over every 1-3 shots, with natural
  hand-offs (M asks the question the viewer is thinking and F answers it, or M brings the numbers). Both speak in the
  same confident news style, and neither says the other's name or greets the viewer.""",
}


LANGS = ("english", "hindi")


def build_prompt(trends: list[dict], geo: str, today: date, recent: list[str], seconds: int = 55,
                 topic: str | None = None, anchors: str = "duo") -> str:
    template = (HERE / "prompt.md").read_text()
    trend_lines = "\n".join(
        f"- {t['query']} ({t['traffic']} searches)" + (f" | headlines: {' / '.join(t['news'])}" if t["news"] else "")
        for t in trends) or "- (Google Trends unavailable today; find trending topics with web search)"
    en, hi = budget(seconds, "english"), budget(seconds, "hinglish")
    rule = (f"The user has chosen topic #1, so it must be this one, researched in depth: {topic}\n"
            "Still list 4 other viral topics as #2-#5." if topic else "")
    reps = {"{{SECONDS}}": str(seconds), "{{WORDS_EN}}": "%d-%d" % en["words"], "{{WORDS_HI}}": "%d-%d" % hi["words"],
            "{{SHOTS}}": "%d-%d" % en["shots"], "{{PHOTO_COUNT}}": "%d-%d" % en["photos"],
            "{{AI_COUNT}}": "%d-%d" % en["ai"], "{{TOPIC_RULE}}": rule, "{{ANCHOR_RULES}}": ANCHOR_RULES[anchors],
            "{{DATE}}": today.strftime("%A, %d %B %Y"), "{{GEO}}": geo, "{{TRENDS}}": trend_lines,
            "{{RECENT}}": "\n".join(f"- {r}" for r in recent) or "- (none)"}
    for k, val in reps.items():
        template = template.replace(k, val)
    return template


def localize(spec: dict, lang: str) -> dict:
    """One language's view of a bilingual spec, in the single-language shape build() uses:
    shots get narration/caption, and video gets that language's titles, description, tags and thumbnail text."""
    v = spec["video"]
    if "meta" not in v:  # older single-language spec: use as is
        return spec
    key = "en" if lang == "english" else "hi"
    meta = v["meta"][key]
    shots = []
    for s in v["shots"]:
        narration = s[key]
        caption = s.get("hi_caption") if key == "hi" else narration
        shots.append({**{k: s[k] for k in ("speaker", "image", "overlay") if k in s},
                      "narration": narration, "caption": caption or narration})
    video = {k: v[k] for k in v if k not in ("meta", "shots", "thumbnail_photo")}
    video.update(meta)
    video["thumbnail"] = {**meta.get("thumbnail", {}), "photo": v.get("thumbnail_photo")}
    video["shots"] = shots
    return {"topics": spec["topics"], "video": video}


def run_devin(prompt: str, log: Path, timeout: int = 2700) -> str:
    proc = subprocess.run(
        ["devin", "--permission-mode", "normal", "--respect-workspace-trust=false", "-p"],
        input=prompt, capture_output=True, text=True, timeout=timeout, cwd=HERE)
    log.write_text(f"--- stdout ---\n{proc.stdout}\n--- stderr ---\n{proc.stderr}")
    if proc.returncode != 0:
        raise RuntimeError(f"devin exited {proc.returncode}; see {log}")
    return proc.stdout


def parse_spec(text: str, seconds: int = 55, anchors: str = "duo") -> dict:
    blocks = re.findall(r"<json>\s*(.*?)\s*</json>", text, re.S)
    if not blocks:
        raise ValueError("no <json>...</json> block in Devin output")
    spec = json.loads(blocks[-1], strict=False)  # tolerate raw newlines/tabs inside strings
    validate(spec, seconds, anchors)
    return spec


def _sentence(text: str) -> bool:
    t = (text or "").strip()
    return bool(re.search(r"[।.?!]$", t)) and not t.endswith("..")


def validate(spec: dict, seconds: int = 55, anchors: str = "duo") -> None:
    topics = spec.get("topics") or []
    if len(topics) < 5:
        raise ValueError(f"expected 5 topics, got {len(topics)}")
    v = spec.get("video") or {}
    for key in ("topic", "meta", "images", "shots", "sources"):
        if not v.get(key):
            raise ValueError(f"video.{key} missing")
    for key in ("en", "hi"):
        for field in ("titles", "description", "tags", "thumbnail"):
            if not (v["meta"].get(key) or {}).get(field):
                raise ValueError(f"video.meta.{key}.{field} missing")
    ids = {im.get("id") for im in v["images"]}
    shots = v["shots"]
    b = budget(seconds, "english")
    if not b["shots"][0] - 3 <= len(shots) <= b["shots"][1] + 4:
        raise ValueError(f"expected {b['shots'][0]}-{b['shots'][1]} shots, got {len(shots)}")
    for i, s in enumerate(shots, 1):
        for key in ("en", "hi", "hi_caption"):
            if not _sentence(s.get(key)):
                raise ValueError(f"shot {i}: '{key}' must be one complete sentence ending in । . ? or ! (no '...')")
        if re.search(r"[A-Za-z0-9]", s["hi"]):
            raise ValueError(f"shot {i}: 'hi' must be all Devanagari (no Latin letters or digits)")
        if anchors == "duo" and s.get("speaker") not in ("F", "M"):
            raise ValueError(f"shot {i}: speaker must be F or M")
        if s.get("image") not in ids:
            raise ValueError(f"shot {i}: image {s.get('image')!r} is not listed in video.images")
        ov = s.get("overlay")
        if ov and ov.get("type") not in OVERLAY_TYPES:
            raise ValueError(f"shot {i}: overlay type must be one of {sorted(OVERLAY_TYPES)} or null")
    if anchors == "duo" and {s.get("speaker") for s in shots} != {"F", "M"}:
        raise ValueError("both anchors (F and M) must speak")
    for lang, field in (("english", "en"), ("hinglish", "hi_caption")):
        lo, hi_ = budget(seconds, lang)["words"]
        words = sum(len(s[field].split()) for s in shots)
        if not lo * 0.85 <= words <= hi_ * 1.12:
            raise ValueError(f"{field} is {words} words; need {lo}-{hi_} for ~{seconds} s")


def research(out_dir: Path, geo: str, today: date, recent: list[str], attempts: int = 2, seconds: int = 55,
             topic: str | None = None, anchors: str = "duo") -> dict:
    try:
        trends = fetch_trends(geo)
    except Exception as e:  # trends are only a seed; Devin can still search
        print(f"warning: Google Trends fetch failed: {e}")
        trends = []
    (out_dir / "trends.json").write_text(json.dumps(trends, indent=2, ensure_ascii=False))
    prompt = build_prompt(trends, geo, today, recent, seconds, topic, anchors)
    (out_dir / "prompt.txt").write_text(prompt)
    error = None
    for n in range(1, attempts + 1):
        text = run_devin(prompt if error is None else
                         f"{prompt}\n\nYour previous answer was rejected: {error}. Fix it and answer again.",
                         out_dir / f"devin_attempt{n}.log")
        try:
            spec = parse_spec(text, seconds, anchors)
            (out_dir / "spec.json").write_text(json.dumps(spec, indent=2, ensure_ascii=False))
            return spec
        except (ValueError, json.JSONDecodeError) as e:
            error = str(e)
            print(f"attempt {n}: invalid spec: {error}")
    raise RuntimeError(f"Devin did not return a valid spec after {attempts} attempts: {error}")
