# AGENTS.md — Reel Studio Operating Manual & Hard-Won Lessons

Read this file before setting up, scouting footage, or editing a reel for the user.

---

## 1. How Reel Studio Works

Reel Studio is a local-first web studio (`http://localhost:4106`) designed for **human + agent co-editing** of vertical (`9:16`, `1080×1920`) cinematic reels.

### Repo & Workspace Layout
- `studio/scan.py` — Scans a footage folder, probes clips with `ffprobe`, builds fast 720p H.264 scrub proxies (`workspace/proxies/`), 3s preview cards (`workspace/clips/`), and `workspace/catalog.json`.
- `studio/reference.py` — Extracts `workspace/music.wav` from any reference `.mp4` or audio file and computes BPM, beats, downbeats, 240-bar waveform peaks, and scene cut timestamps (`workspace/music_meta.json`).
- `studio/server.py` + `studio/index.html` — Stdlib HTTP server serving:
  - **Shot Library** (`/`, `/api/catalog`, `/api/save`, `/api/rescrub`, `/api/clone`, `/api/export`)
  - **Full-Clip Scrubber & Multi-Moment Hero Tagger** (`/full/<clip_id>` with HTTP Range `206` streaming, `/api/tag_moment`)
  - **Beat-Synced Timeline Editor** (`/api/timeline`, `/api/timeline/save`, `/media/music.wav`)
  - **Background 1080×1920 Renderer** (`/api/render`, `/api/render/status`, `/renders/reel_studio_cut.mp4`)
- `studio/render.py` — Standalone pure-`ffmpeg` vertical renderer (handles `src_in`, `dur`, `speed`, `x_focus`, `zoom`, `xfade` transitions, optional `luts/film.cube`, optional 35mm grain, fade-out, and balanced `-14 LUFS` audio leveling).
- `workspace/` (gitignored) — All generated proxies, previews, `catalog.json`, `selections.json`, `timeline_state.json`, `approved_cuts.json`, and rendered MP4s.

### Standard Workflow
1. **Install prerequisites (macOS):** `brew install ffmpeg`, then `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`.
2. **Scan footage:** `.venv/bin/python studio/scan.py "/path/to/footage"`
3. **Analyze reference reel or music track:** `.venv/bin/python studio/reference.py "/path/to/ref_or_music"` (optional `--max-seconds 30`).
4. **Launch Studio:** `./start.sh` (runs in background on `http://localhost:4106`).
5. **Collaborate with the user:**
   - Have the user open `http://localhost:4106`, click **🔍 Scrub Full** on promising clips to scan at `1× / 2× / 4×`, set **9:16 Crop X**, and click **★ Tag Hero Moment** or **★ Tag Hero + Add to Timeline**.
   - In **Timeline Editor**, arrange shots on the beat grid, snap cuts to **Beats / Downbeats**, preview live in the synced **9:16 Program Monitor**, and click **🎬 Render 9:16 MP4**.
   - Alternatively, once the user clicks **Export Approved Cuts** (`workspace/approved_cuts.json`), you can assemble `workspace/timeline_state.json` locked to `workspace/music_meta.json` beats and run `.venv/bin/python studio/render.py`.

---

## 2. Hard-Won Filmmaking & Technical Lessons (Do Not Relearn)

### Shot Selection & Framing
- **Never trust a clip's opening frame or filename.** Long drone and GoPro takes often start with takeoff/setup, parking lots, power lines, or people standing around — the real cinematic gold is frequently 30–180 seconds in. Always scrub the full take (or let the user use **🔍 Scrub Full**).
- **Let the human pick hero moments when taste matters.** An agent can narrow a folder down and align cuts to beats, but taste is personal. Give the user the visual Scrubber + Hero Tagger early rather than guessing through 5 blind re-renders.
- **Frame in 9:16, not 16:9.** Cropping landscape 16:9 footage to 9:16 throws away ~68% of the frame width. Always verify `x_focus` (horizontal pan) and `zoom` inside the 9:16 viewport before rendering.
- **Watch for edge distractions.** Power lines across a sunset sky, a stray car/building in a nature shot, or a random person walking into the edge of frame will ruin an awe-inspiring shot. Fix by starting slightly later in the take (`src_in`), shifting `x_focus`, or swapping the clip entirely.
- **No filler, no repetition, high contrast.** Every shot must earn its place. Contrast scale (tight texture vs. vast horizon), motion (stillness vs. momentum), and color temperature (cool twilight vs. warm golden hour). Never reuse the same clip twice in one reel.

### Music, Pacing & Volume Consistency
- **Let the music dictate pacing.** Measure BPM, beats, downbeats, and energy first (`studio/reference.py`). Hold longer (2.5–4s+) in quiet/hush sections, accelerate to beat/half-bar cuts (0.7–1.2s) on the drop, and earn a long unbroken finale hold as the track resolves.
- **Fix dynamic-range volume swings.** Cinematic tracks often have a 20–25 dB jump between a quiet intro and the main drop, which sounds inconsistent on phones. Keep `audio_mode: "balanced"` (gentle `acompressor` + `alimiter` + `loudnorm` to `-14 LUFS`) as the default unless the user specifically asks for untouched dynamics.

### Engineering & Platform Gotchas
- **Cloudflare Tunnel `404` trap:** If you expose `http://127.0.0.1:4106` over the web using `cloudflared` so the user can edit from their phone, **always** pass `--config /dev/null`:
  ```bash
  cloudflared tunnel --config /dev/null --url http://127.0.0.1:4106
  ```
  Without `--config /dev/null`, `cloudflared` silently loads `~/.cloudflared/config.yml` (if one exists) and returns `404` for every request.
- **Verify every render visually before delivering.** After running `studio/render.py`, check the output with `ffprobe` (`1080x1920`, expected duration) and extract a quick QC frame strip (`ffmpeg`) to confirm zero black frames, zero power-line/edge artifacts, and clean 9:16 framing.
- **Apple Silicon acceleration:** `studio/scan.py` and `studio/render.py` automatically detect macOS `h264_videotoolbox` for fast encoding and fall back cleanly to `libx264` if unavailable.
