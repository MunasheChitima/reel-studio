---
name: copy-reel
description: Clone the rhythm, beat grid, and vibe of any reference reel (MP4 or music track) using your own local footage in Reel Studio (Shot Library, Full-Clip Scrubber, Multi-Moment Hero Tagger, 9:16 Framing, Beat-Grid Timeline Editor, and 1080x1920 MP4 Renderer).
---

# Copy Reel — Antigravity Skill

Use this skill when the user wants to:
- Build a vertical (9:16, 1080x1920) cinematic reel from a local folder of videos
- Match the pacing, BPM, beat grid, or music of a reference reel MP4 or audio track
- Open the visual **Reel Studio** UI to scrub full clips, tag Hero moments, adjust 9:16 framing, arrange a timeline, and render a final MP4 with balanced audio leveling

## Workflow

### 1. Ensure prerequisites (macOS / Linux)
- Verify `ffmpeg` and `ffprobe` are installed (`brew install ffmpeg` on macOS).
- Ensure `.venv` exists with `librosa` and `numpy`:
  ```bash
  python3 -m venv .venv
  .venv/bin/pip install -r requirements.txt
  ```

### 2. Scan the user's footage folder
Run `studio/scan.py` on the folder containing their videos (builds fast 720p H.264 scrub proxies + 3s preview cards + `workspace/catalog.json`):
```bash
.venv/bin/python studio/scan.py "/path/to/footage/folder"
```

### 3. Analyze the reference reel or music track
Run `studio/reference.py` on any reference `.mp4` or audio file (`.wav`, `.mp3`, `.m4a`). This extracts `workspace/music.wav` and generates `workspace/music_meta.json` (BPM, beats, downbeats, 240-bar waveform, and scene cut timestamps if given a video):
```bash
.venv/bin/python studio/reference.py "/path/to/reference.mp4"
```
*(Optional: pass `--max-seconds 30` to trim the audio/timeline to 30 seconds.)*

### 4. Launch Reel Studio UI
Start the local web studio (default `http://localhost:4106`):
```bash
./start.sh
```
Tell the user to open `http://localhost:4106`:
- **Shot Library tab:** Click **🔍 Scrub Full** on any clip to scrub the entire take at `1× / 2× / 4×`, adjust **9:16 Crop X**, and click **★ Tag Hero Moment** (or **★ Tag Hero + Add to Timeline**) as many times as they want.
- **Timeline Editor tab:** Drag clips to reorder, snap clip ends to musical **Beats / Downbeats**, preview live in the synced **9:16 Program Monitor**, and click **🎬 Render 9:16 MP4** (uses Balanced `-14 LUFS` audio leveling + optional Film LUT & 35mm grain).

### 5. Optional CLI render
If the user already saved their timeline in the UI (`workspace/timeline_state.json`), you can also trigger a render from the terminal:
```bash
.venv/bin/python studio/render.py
```
The finished 1080×1920 MP4 is saved at `workspace/renders/reel_studio_cut.mp4`.
