# Agent notes

- Tool usage: see README.md "Notes for LLM agents". Use `.venv/bin/img2vid`; Kokoro voices and FLUX/LTX models are already cached locally.
- Daily Shorts pipeline: `projects/daily_shorts/`
  - Full run: `.venv/bin/python projects/daily_shorts/daily_shorts.py` (Google Trends IN -> headless `devin -p` research -> spec.json with 14-18 `shots` -> Commons photos + FLUX b-roll -> Kokoro narration -> img2vid storyboard (3D depth, face zooms, pans, beat pulse) -> `animate-hq` on AI shots -> base.mp4 -> compose.py (word captions, overlays) + sound.py (beat, whooshes) -> short.mp4)
  - Extra run on the same day: `--out <date>-run2` (recent-topic exclusion covers same-day runs)
  - Modules: research.py (prompt.md), images.py (Commons with relevance/NSFW filter + 429 backoff), cards.py (overlays, thumbnails), sound.py, compose.py
  - Languages: default `--lang both`: one bilingual spec (shots have `en`, `hi` (Devanagari), `hi_caption` (Roman Hinglish); `meta.en`/`meta.hi` for titles/description/thumbnail text) -> out/<name>/english/ and out/<name>/hindi/, photos shared in out/<name>/photos, finished videos copied to ~/Desktop/Shorts/. `--lang english|hindi` builds one. `research.localize(spec, lang)` gives the single-language view build() uses.
  - Voices: `--anchors duo` (default) F lead + M co-anchor: hindi hf_alpha + hm_omega, english af_heart + am_michael. `--anchors solo`, `--voice/--male-voice` override. Calm motion only (no beat pulse, no depth parallax).
  - Chess explainers: image kind `board` ({"id","kind":"board","pgn":path,"board":{round, ply, moves[SAN], arrows[[from,to,color]], highlight[[sq,color]], label, label_color, sub, eval, eval_after}}) -> chessviz.py renders the real position and animates the moves, one clip per shot timed to its narration. Game PGNs: Lichess broadcast API (`/api/broadcast/top`, `/api/broadcast/<id>.pgn`); verify mistakes with `stockfish` (brew) + python-chess.
  - This ffmpeg has no libass/subtitles filter: captions are drawn in Python (compose.py)
  - Rebuild video from a saved spec without re-researching: add `--reuse-spec [--date YYYY-MM-DD]`
  - Preflight check (tools + Devin sign-in): `--check`
  - Schedule (launchd checks every 30 min + on wake; builds once per day after 10:30 IST, max 2 attempts): `projects/daily_shorts/schedule.sh install|uninstall|status|run-now|test`
  - Output per day: `projects/daily_shorts/out/<date>/` (short.mp4, UPLOAD.md, TOPICS.md, thumbnails, preview.jpg, run.log, ERROR.txt on failure)
  - Devin output must be JSON between `<json>` tags; it is parsed with `json.loads(strict=False)`.
- Shorts constraints: 9:16, at most 60 s for this channel; keep card text between y=150 and y=1600 (Shorts UI covers the rest).
