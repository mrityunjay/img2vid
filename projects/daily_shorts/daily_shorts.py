"""Daily viral Shorts: research 5 trending topics, then build a ~55 s Short for the top one.

    .venv/bin/python projects/daily_shorts/daily_shorts.py              # today's run
    .venv/bin/python projects/daily_shorts/daily_shorts.py --reuse-spec # rebuild video from saved spec.json

Edit style: 14-18 shots of full-screen photos (slow, steady zooms and pans; no bounce or parallax wobble) and
AI-animated b-roll, word-by-word captions, fade-in overlays, a soft ducked music bed with whooshes on cuts,
loudness-normalised for YouTube.

Output: projects/daily_shorts/out/<date>/ with TOPICS.md, spec.json, photos/, and english/ + hindi/ (each with short.mp4,
thumbnail_*.jpg, UPLOAD.md, preview.jpg). Finished videos are also copied to ~/Desktop/Shorts/.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import subprocess
import sys
import traceback
from datetime import date, datetime, timedelta
from pathlib import Path

from PIL import Image

HERE = Path(__file__).parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))
import cards  # noqa: E402
import compose  # noqa: E402
import images  # noqa: E402
import research  # noqa: E402
import sound  # noqa: E402

IMG2VID = REPO / ".venv" / "bin" / "img2vid"
MAX_SECONDS = 58.5  # default; --seconds overrides (Shorts allow up to 3 minutes)
SHOT_PAUSE = 0.12
FPS = 30


def sh(cmd: list, log: Path, timeout: int = 3600) -> None:
    with log.open("a") as f:
        f.write(f"\n$ {' '.join(map(str, cmd))}\n")
        f.flush()
        proc = subprocess.run(list(map(str, cmd)), stdout=f, stderr=subprocess.STDOUT, timeout=timeout)
    if proc.returncode:
        raise RuntimeError(f"command failed ({proc.returncode}): {cmd[1] if len(cmd) > 1 else cmd[0]}; see {log}")


def notify(title: str, message: str) -> None:
    msg = message.replace('"', "'")
    subprocess.run(["osascript", "-e", f'display notification "{msg}" with title "{title}" sound name "Glass"'],
                   capture_output=True)


def recent_topics(today: date, days: int = 7) -> list[str]:
    """Video topics from the last `days` days, including earlier runs today (out/<date>-runN)."""
    out = []
    for n in range(0, days + 1):
        day = (today - timedelta(days=n)).isoformat()
        for spec in sorted((HERE / "out").glob(f"{day}*/spec.json")):
            if spec.parent.name != today.isoformat():
                out.append(json.loads(spec.read_text())["video"]["topic"])
    return out


def write_topics(spec: dict, out: Path, today: date) -> None:
    lines = [f"# Viral topic suggestions: {today:%d %b %Y}", ""]
    for t in spec["topics"]:
        star = "  **(video built)**" if t.get("rank") == 1 else ""
        lines += [f"## {t.get('rank')}. {t.get('topic')}{star}", "",
                  f"- Why it can go viral: {t.get('why_viral', '')}",
                  f"- Hook for a Short: {t.get('angle', '')}",
                  "- Sources: " + ", ".join(t.get("sources") or []), ""]
    (out / "TOPICS.md").write_text("\n".join(lines))


def _speak(items: list[dict], voice: str, speed: float, dest: Path, log: Path) -> dict:
    script = dest.with_suffix(".json")
    script.write_text(json.dumps(items, indent=2, ensure_ascii=False))
    sh([IMG2VID, "speak", "-f", script, "--voice", voice, "--speed", f"{speed:.2f}", "--force", "-o", dest], log, 1800)
    return json.loads(dest.with_suffix(".timeline.json").read_text())


def _splice(shots: list[dict], takes: dict, out: Path) -> dict:
    """Join each shot's speech (cut from its anchor's take) in shot order; a slightly longer gap when the
    speaker changes, like a real hand-over. Writes narration.wav (48 kHz mono) and its timeline."""
    import wave
    import numpy as np
    audio = {k: sound.load_mono(path) for k, (path, _) in takes.items()}
    spans = {}
    for k, (_, tl) in takes.items():
        for seg in tl["segments"]:
            if seg["type"] == "speech":
                a = spans.setdefault(seg["section"], [seg["start"], seg["end"]])
                a[0], a[1] = min(a[0], seg["start"]), max(a[1], seg["end"])
    parts, segments, t, prev = [], [], 0.0, None
    for i, sh_ in enumerate(shots):
        who = sh_.get("speaker", "F")
        if prev is not None:
            gap = 0.28 if who != prev else SHOT_PAUSE
            parts.append(np.zeros(int(gap * sound.SR), np.float32))
            t += gap
        a, b = spans[f"s{i}"]
        clip = audio[who][int(a * sound.SR):int(b * sound.SR) + int(0.04 * sound.SR)]
        parts.append(clip)
        segments.append({"type": "speech", "section": f"s{i}", "speaker": who, "text": sh_["narration"],
                         "start": round(t, 4), "end": round(t + len(clip) / sound.SR, 4)})
        t += len(clip) / sound.SR
        prev = who
    pcm = (np.clip(np.concatenate(parts), -1, 1) * 32767).astype(np.int16)
    with wave.open(str(out / "narration.wav"), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(sound.SR)
        f.writeframes(pcm.tobytes())
    tl = {"duration": round(t, 4), "segments": segments}
    (out / "narration.timeline.json").write_text(json.dumps(tl, indent=2, ensure_ascii=False))
    return tl


def narrate(shots: list[dict], out: Path, voices: dict, log: Path, max_seconds: float = MAX_SECONDS) -> dict:
    """voices: {"F": voice, "M": voice}. Each anchor's lines are synthesised in one take (consistent tone),
    then spliced into shot order."""
    speakers = sorted({s.get("speaker", "F") for s in shots} & set(voices)) or ["F"]
    for s in shots:
        if s.get("speaker") not in speakers:
            s["speaker"] = speakers[0]
    speed = 1.12 if voices[speakers[0]].startswith(("hf_", "hm_")) else 1.18
    for _ in range(3):
        takes = {}
        for who in speakers:
            items = []
            for i, s in enumerate(shots):
                if s["speaker"] == who:
                    items += [{"section": f"s{i}", "text": s["narration"].strip()}, {"pause": 0.3, "section": f"s{i}"}]
            dest = out / f"voice_{who}.wav"
            takes[who] = (dest, _speak(items, voices[who], speed, dest, log))
        tl = _splice(shots, takes, out)
        if tl["duration"] <= max_seconds or speed >= 1.32:
            break
        speed = min(1.32, speed * tl["duration"] / (max_seconds - 1))
        print(f"narration {tl['duration']:.1f}s too long; retrying at speed {speed:.2f}")
    if tl["duration"] > max_seconds + 1:
        raise RuntimeError(f"narration is {tl['duration']:.1f}s even at max speed; shorten the script")
    return tl


def shot_times(tl: dict, n: int) -> tuple[list[float], list[float], list[tuple[float, float]], float]:
    """Cut points, shot ends, (speech start, speech end) per shot, and total length."""
    speech = {}
    for seg in tl["segments"]:
        if seg["type"] == "speech":
            a = speech.setdefault(seg["section"], [seg["start"], seg["end"]])
            a[0], a[1] = min(a[0], seg["start"]), max(a[1], seg["end"])
    spans = [tuple(speech[f"s{i}"]) for i in range(n)]
    total = tl["duration"] + 0.5
    starts = [0.0] + [spans[i][0] for i in range(1, n)]
    ends = starts[1:] + [total]
    return starts, ends, spans, total


def plan_motion(path: str, prev: str | None, cache: dict, seconds: float) -> dict:
    """Calm camera for a still: a slow, gentle zoom toward faces (or the focus point); a slow pan only across
    wide scenes held long enough to read. No depth parallax and no beat bounce: they read as shaking."""
    from img2vid.analyze import analyze
    if path not in cache:
        cache[path] = analyze(path)
    info = cache[path]
    wide = info.width / info.height > 1.25
    if wide and not info.faces and seconds >= 3.5:
        motion, zoom = "pan", 1.03
    else:
        motion, zoom = ("zoom_out" if prev == "zoom_in" else "zoom_in"), (1.12 if info.faces else 1.08)
    return {"motion": motion, "zoom": zoom, "focus": [round(info.focus[0], 4), round(info.focus[1], 4)],
            "faces": len(info.faces), "fit": "cover", "depth": False, "animate": False}


def storyboard(shots, photos, ai_meta, starts, ends, out: Path, clips: dict | None = None) -> tuple[Path, list[int]]:
    scenes, ai_scenes, cache, prev, seen_ai = [], [], {}, None, set()
    for i, s in enumerate(shots):
        path = photos[s["image"]]
        sc = {"image": path, "duration": round(ends[i] - starts[i], 3), "transition": "cut"}
        if clips and i in clips:  # a rendered board animation: play it as is, no camera move
            sc.update({"motion": "zoom_in", "zoom": 1.0, "focus": [0.5, 0.5], "fit": "cover", "depth": False,
                       "animate": False, "clip": str(clips[i]), "video_speed": 1.0})
        elif s["image"] in ai_meta:
            first = s["image"] not in seen_ai  # each AI image is animated once; repeats reuse that clip
            seen_ai.add(s["image"])
            sc.update({"motion": "zoom_in" if first else "zoom_out", "zoom": 1.04, "focus": [0.5, 0.5],
                       "fit": "cover", "depth": False, "animate": first,
                       "motion_prompt": ai_meta[s["image"]] or "Slow cinematic camera push in."})
            if first:
                ai_scenes.append(i + 1)
        else:
            sc.update(plan_motion(path, prev, cache, ends[i] - starts[i]))
        prev = sc["motion"]
        scenes.append(sc)
    sb = {"version": 1, "aspect": "9:16", "fps": FPS, "music": None, "title": None, "transition_duration": 0.0,
          "fade_in": 0.0, "fade_out": 0.35, "scenes": scenes}
    path = out / "storyboard.json"
    path.write_text(json.dumps(sb, indent=2))
    return path, ai_scenes


def share_clips(sb: Path) -> None:
    """Scenes that repeat an AI image play the clip made for its first scene, starting later in the clip."""
    board = json.loads(sb.read_text())
    clips = {}
    for sc in board["scenes"]:
        if sc.get("clip"):
            clips.setdefault(sc["image"], sc)
        elif sc["image"] in clips:
            src = clips[sc["image"]]
            sc.update({k: src[k] for k in ("clip", "clip_loop") if k in src})
            sc["clip_start"] = 1.5
    sb.write_text(json.dumps(board, indent=2))


def fill_missing(shots: list[dict], photos: dict) -> None:
    """Shots whose image failed to download borrow another image, avoiding the neighbouring shots' images."""
    have = list(photos)
    if not have:
        raise RuntimeError("no images could be fetched or generated")
    for i, s in enumerate(shots):
        if s["image"] in photos:
            continue
        near = {shots[j]["image"] for j in (i - 1, i + 1) if 0 <= j < len(shots)}
        s["image"] = next((h for h in have[i % len(have):] + have if h not in near), have[0])
        print(f"shot {i + 1}: image missing, using {s['image']}")


def frame_sheet(video: Path, times: list[float], dest: Path, cols: int = 6) -> None:
    tiles = []
    for k, t in enumerate(times):
        tmp = dest.parent / f".sheet_{k}.jpg"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1",
                        "-vf", "scale=270:480", str(tmp)], check=True)
        tiles.append(Image.open(tmp).copy())
        tmp.unlink()
    rows = (len(tiles) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * 270, rows * 480), "white")
    for k, im in enumerate(tiles):
        sheet.paste(im, ((k % cols) * 270, (k // cols) * 480))
    sheet.save(dest, quality=88)


def duration(path: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True)
    return float(r.stdout.strip() or 0)


def write_upload(v: dict, credits: list[dict], out: Path, seconds: float) -> None:
    photo_credits = [c for c in credits if not c.get("ai") and not c.get("generated")]
    has_ai_images = any(c.get("ai") for c in credits)
    credit_lines = [f'"{c["title"]}": {c["author"]}, {c["license"]} ({c["url"]})' for c in photo_credits]
    desc = v["description"].rstrip()
    if credit_lines:
        desc += "\n\nPhoto credits (Wikimedia Commons, cropped, animated, text added):\n" + "\n".join(credit_lines)
    desc += "\nNarration: AI-generated voice." + (" Some b-roll is AI-generated." if has_ai_images else "")
    hashtags = " ".join(v.get("hashtags") or [])
    if hashtags and hashtags not in desc:
        desc += f"\n\n{hashtags}"
    titles = "\n".join(f"{i}. {t}" for i, t in enumerate(v["titles"], 1))
    sources = "\n".join(f"- {s.get('title', '')}: {s.get('url', '')}" for s in v.get("sources", []))
    checks = "\n".join(f"- {c}" for c in v.get("fact_check", []))
    (out / "UPLOAD.md").write_text(f"""# YouTube Shorts upload: {v['topic']}

Video: `short.mp4` (1080x1920, {seconds:.1f} s). Thumbnails: `thumbnail_vertical.jpg`, `thumbnail_landscape.jpg`.
Frame preview: `preview.jpg`. Captions are burned in (no need to upload `narration.srt`).

## Before posting (2 minutes)

1. Watch the video once, with sound.
2. Check every claim below against its source. The script is AI-researched, so you are the final fact-checker.
3. Turn on YouTube's "Altered or synthetic content" disclosure (AI voice{', AI b-roll' if has_ai_images else ''}).
4. Post between 6 and 9 PM IST if you can (peak Shorts traffic in India), and reply to the first comments quickly.

## Titles (first is recommended)

{titles}

## Description (copy between the lines)

---
{desc}
---

## Tags

{', '.join(v['tags'])}

## Pinned comment

{v.get('pinned_comment', '')}

## Fact check

{checks}

## Sources

{sources}
""")


OUTRO = {
    "english": ("If you liked this video, please like and subscribe for more!",
                "If you liked this video, please like and subscribe for more!"),
    "hindi": ("अगर आपको यह वीडियो पसंद आया, तो लाइक और सब्सक्राइब ज़रूर करें!",
              "Agar aapko yeh video pasand aaya, to like aur subscribe zaroor karein!"),
}


def add_outro(v: dict, lang: str) -> None:
    """Every video ends with the same like-and-subscribe line, over a photo that differs from the last shot."""
    shots = v["shots"]
    if shots and shots[-1].get("outro"):
        return
    narration, caption = OUTRO[lang]
    boards = {im["id"] for im in v.get("images", []) if im.get("kind") == "board"}
    last = shots[-1]["image"] if shots else None
    pick = v.get("thumbnail", {}).get("photo")
    if pick in (None, last) or pick in boards:
        pick = next((s["image"] for s in shots if s["image"] not in boards and s["image"] != last), last)
    speaker = "M" if shots and shots[-1].get("speaker") == "F" else "F"
    shots.append({"speaker": speaker, "image": pick, "narration": narration, "caption": caption, "outro": True,
                  "overlay": {"type": "headline", "badge": "THANKS FOR WATCHING", "text": "LIKE & SUBSCRIBE"}})


def build(spec: dict, out: Path, voices: dict, allow_ai: bool, log: Path, animate: bool = True,
          max_seconds: float = MAX_SECONDS, animate_max: int | None = None, photos_dir: Path | None = None,
          lang: str = "english") -> Path:
    v = spec["video"]
    if "shots" not in v:
        raise RuntimeError("spec.json uses the old card format; re-run without --reuse-spec")
    add_outro(v, lang)
    shots = v["shots"]
    print("fetching images")
    used = {s["image"] for s in shots} | {v["thumbnail"].get("photo")}
    photos, credits = images.fetch_all(v.get("images") or [], photos_dir or out / "photos", allow_ai, used)
    (out / "credits.json").write_text(json.dumps(credits, indent=2, ensure_ascii=False))
    fill_missing(shots, photos)
    ai_meta = {im["id"]: im.get("motion", "") for im in v["images"] if im.get("kind") == "ai" and im["id"] in photos}

    print("narrating")
    tl = narrate(shots, out, voices, log, max_seconds)
    starts, ends, spans, total = shot_times(tl, len(shots))

    boards = {im["id"]: im for im in v["images"] if im.get("kind") == "board"}
    clips = {}
    if boards:
        import chessviz
        print("animating chess boards")
        for i, s in enumerate(shots):
            if s["image"] in boards:
                im = boards[s["image"]]
                clips[i] = chessviz.make_clip(im["board"], ends[i] - starts[i] + 0.2, out / "boards" / f"{i + 1:02d}.mp4",
                                              im["pgn"])

    print("planning camera moves")
    sb, ai_scenes = storyboard(shots, photos, ai_meta, starts, ends, out, clips)
    if animate_max is not None:
        ai_scenes = ai_scenes[:animate_max]  # the rest keep 3D depth motion
    if ai_scenes and animate:
        print(f"animating AI b-roll shots {ai_scenes} (LTX-Video, a few minutes each)")
        try:
            sh([IMG2VID, "animate-hq", sb, "--only", ",".join(map(str, ai_scenes)), "--seconds", "4"], log, 5400)
        except Exception as e:  # stills with 3D motion are a fine fallback
            print(f"warning: animate-hq failed, keeping 3D motion: {e}")
        share_clips(sb)

    print("rendering motion video")
    sh([IMG2VID, "render", sb, "-o", out / "base.mp4", "--resolution", "1080"], log, 3600)

    print("drawing overlays and captions")
    (out / "overlays").mkdir(exist_ok=True)
    overlays, hits = [], [0.0]
    scenes = json.loads(sb.read_text())["scenes"]
    for i, s in enumerate(shots):
        if s.get("overlay"):
            png = cards.render_overlay(s["overlay"], out / "overlays" / f"{i + 1:02d}.png",
                                       avoid_face=scenes[i].get("faces", 0) > 0)
            overlays.append((png, starts[i], ends[i]))
            if s["overlay"]["type"] == "number" and i:
                hits.append(starts[i])
    captions, colors = [], []
    for i, s in enumerate(shots):  # chunk per shot, so a caption never mixes the end of one sentence with the next
        for ch in compose.chunk(compose.word_times(s.get("caption") or s["narration"], *spans[i])):
            captions.append(ch)
            colors.append(compose.SPEAKER_COLORS.get(s.get("speaker", "F"), compose.ACTIVE_COLOR))

    print("mixing sound")
    mix = sound.mix(out / "narration.wav", out / "mix.wav", total, starts[1:], hits)

    print("compositing final video")
    compose.compose(out / "base.mp4", out / "short.mp4", mix, overlays, captions, FPS, colors)
    seconds = duration(out / "short.mp4")
    if not 20 <= seconds <= min(180, max_seconds + 1.5):
        raise RuntimeError(f"rendered video is {seconds:.1f}s; expected 20-{max_seconds + 1.5:.0f} s")
    frame_sheet(out / "short.mp4", [(a + b) / 2 for a, b in zip(starts, ends)], out / "preview.jpg")

    t = v["thumbnail"]
    thumb = photos.get(t.get("photo")) or next((photos[k] for k in photos if k not in ai_meta and k not in boards), None)
    focus = (0.5, 0.25)
    if thumb:
        from img2vid.analyze import analyze
        info = analyze(thumb)
        focus = (info.focus[0], max(0.0, info.focus[1] - 0.1))
    cards.thumbnails(t, thumb, out, focus)
    write_upload(v, credits, out, seconds)
    return out / "short.mp4"


def check() -> int:
    """Fast preflight: tools on PATH, Google Trends reachable, Devin signed in."""
    import shutil
    ok = True
    for tool in ("devin", "ffmpeg", "ffprobe"):
        print(f"{tool}: {shutil.which(tool) or 'MISSING'}")
        ok &= bool(shutil.which(tool))
    print(f"img2vid: {IMG2VID if IMG2VID.exists() else 'MISSING'}")
    try:
        print(f"google trends: {len(research.fetch_trends('IN'))} items")
    except Exception as e:
        print(f"google trends: FAILED ({e})")
    try:
        r = subprocess.run(["devin", "--permission-mode", "normal", "--respect-workspace-trust=false", "-p"],
                           input="Reply with exactly: DEVIN_OK", capture_output=True, text=True, timeout=300, cwd=HERE)
        devin_ok = "DEVIN_OK" in r.stdout
        print(f"devin: {'OK' if devin_ok else 'FAILED: ' + (r.stderr or r.stdout)[-300:]}")
    except Exception as e:
        devin_ok = False
        print(f"devin: FAILED ({e})")
    ok &= devin_ok and IMG2VID.exists()
    print("CHECK PASSED" if ok else "CHECK FAILED")
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", type=date.fromisoformat, default=date.today())
    ap.add_argument("--out", help="output folder name under out/ (default: the date)")
    ap.add_argument("--geo", default="IN", help="Google Trends region code (IN, US, GB, ...)")
    ap.add_argument("--lang", choices=["both", "english", "hindi", "hinglish"], default="both",
                    help="both (default): an English and a Hinglish video from one script; hindi = hinglish")
    ap.add_argument("--anchors", choices=["duo", "solo"], default="duo",
                    help="duo: female lead + male co-anchor news desk; solo: one narrator")
    ap.add_argument("--voice", help="female/solo Kokoro voice (default: hf_alpha for hindi, af_heart for english)")
    ap.add_argument("--male-voice", help="co-anchor voice (default: hm_omega for hinglish, am_michael for english)")
    ap.add_argument("--reuse-spec", action="store_true", help="skip research; rebuild from out/<date>/spec.json")
    ap.add_argument("--no-ai-images", action="store_true", help="never run FLUX/LTX; use Commons photos only")
    ap.add_argument("--no-animate", action="store_true", help="generate AI b-roll stills but skip LTX animation")
    ap.add_argument("--topic", help="force topic #1 (with any angle/brief), e.g. 'Panchayat season 6: when?'")
    ap.add_argument("--seconds", type=int, default=55, help="target length, 30-175 (Shorts max is 180)")
    ap.add_argument("--animate-max", type=int, help="animate at most N AI b-roll shots (each takes ~5-7 min)")
    ap.add_argument("--check", action="store_true", help="preflight only: tools, trends, Devin sign-in")
    ap.add_argument("--if-due", metavar="HH:MM",
                    help="scheduler mode: run only after HH:MM, once per day, at most 2 attempts per day")
    args = ap.parse_args()
    if args.check:
        return check()

    langs = list(research.LANGS) if args.lang == "both" else ["hindi" if args.lang in ("hindi", "hinglish") else "english"]
    out = HERE / "out" / (args.out or args.date.isoformat())
    if args.if_due:
        hh, mm = map(int, args.if_due.split(":"))
        attempts_file = out / "attempts.txt"
        attempts = int(attempts_file.read_text() or 0) if attempts_file.exists() else 0
        done = (out / "short.mp4").exists() or any(out.glob("*/short.mp4"))
        if datetime.now().time() < datetime.now().replace(hour=hh, minute=mm).time() or done or attempts >= 2:
            return 0
        out.mkdir(parents=True, exist_ok=True)
        attempts_file.write_text(str(attempts + 1))
    out.mkdir(parents=True, exist_ok=True)
    lock = open(HERE / "out" / ".lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("another daily_shorts run is in progress; exiting")
        return 1
    print(f"[{datetime.now():%H:%M:%S}] daily shorts for {args.date} -> {out} ({', '.join(langs)})")
    try:
        if args.reuse_spec:
            if not (out / "spec.json").exists():
                raise FileNotFoundError(f"--reuse-spec: {out / 'spec.json'} does not exist")
            spec = json.loads((out / "spec.json").read_text())
        else:
            print("researching topics with Devin")
            spec = research.research(out, args.geo, args.date, recent_topics(args.date),
                                     seconds=args.seconds, topic=args.topic, anchors=args.anchors)
        write_topics(spec, out, args.date)
        max_seconds = min(176.0, args.seconds + 8.0)  # +8 s: the like-and-subscribe outro
        bilingual = "meta" in spec["video"]
        if not bilingual:  # older single-language spec: one build into the folder itself
            langs = langs[:1]
        made = []
        desk = Path.home() / "Desktop" / "Shorts"
        desk.mkdir(parents=True, exist_ok=True)
        for lang in langs:
            hindi = lang == "hindi"
            voices = {"F": args.voice or ("hf_alpha" if hindi else "af_heart")}
            if args.anchors == "duo":
                voices["M"] = args.male_voice or ("hm_omega" if hindi else "am_michael")
            out_l = out / lang if bilingual else out
            out_l.mkdir(exist_ok=True)
            print(f"=== {lang} ===")
            video = build(research.localize(spec, lang), out_l, voices, not args.no_ai_images, out_l / "run.log",
                          not args.no_animate, max_seconds, args.animate_max, out / "photos", lang)
            name = f"{out.name}-{lang}"
            subprocess.run(["cp", str(video), str(desk / f"{name}.mp4")], check=True)
            subprocess.run(["cp", str(out_l / "UPLOAD.md"), str(desk / f"{name}-UPLOAD.md")], check=True)
            subprocess.run(["cp", str(out_l / "thumbnail_vertical.jpg"), str(desk / f"{name}-thumbnail.jpg")], check=True)
            made.append(desk / f"{name}.mp4")
            print(f"[{datetime.now():%H:%M:%S}] done: {video}")
        topic = spec["video"]["topic"]
        notify("Daily Short ready", f"{topic}: {len(made)} video(s) in Desktop/Shorts")
        subprocess.run(["open", "-R", str(made[-1])], capture_output=True)
        return 0
    except Exception as e:
        traceback.print_exc()
        (out / "ERROR.txt").write_text(traceback.format_exc())
        notify("Daily Short FAILED", f"{e}"[:180])
        return 1


if __name__ == "__main__":
    sys.exit(main())
