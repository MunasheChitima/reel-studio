# Reel Studio

A local-first, browser-based **Shot Scrubber, 9:16 Framing Tool, and Beat-Synced Timeline Editor** for cutting vertical (1080×1920) cinematic reels on macOS (Apple Silicon hardware-accelerated) and Linux.

## Features
- **Shot Library & Triage:** Fast 3s looping previews for every clip in your folder (`★ Hero` / `✓ Keep` / `✕ Kill`), camera & category filters, and notes.
- **Full-Clip Scrubber (`1× / 2× / 4×`) + Multi-Moment Hero Tagger:** Scrub smoothly across entire long GoPro/drone takes via 720p H.264 proxies and tag as many Hero moments as you want from a single clip.
- **Live 9:16 Vertical Framing:** Pan horizontal framing (`Crop X`) and punch-in `Zoom` live in a 9:16 viewport.
- **Reference Reel & Beat-Grid Importer:** Drop any reference MP4 or music track to extract BPM, beats, downbeats, waveform, and scene cuts.
- **Interactive Timeline Editor:** Drag-and-drop V1 track, **Snap to Beat / Downbeat**, speed, crossfade/slide transitions, and a **live 9:16 Program Monitor** synced to the real music track.
- **One-Click 1080×1920 Render:** Pure `ffmpeg` renderer (`h264_videotoolbox` on Mac, `libx264` fallback) with **Balanced `-14 LUFS`** audio leveling, optional film LUT (`luts/film.cube`), and subtle 35mm grain.

## Quick Start (macOS)

```bash
# 1. Install ffmpeg if you don't have it
brew install ffmpeg

# 2. Clone and set up
git clone https://github.com/MunasheChitima/reel-studio.git
cd reel-studio

# 3. Create venv & install audio analysis deps
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 4. Scan a folder of your videos
.venv/bin/python studio/scan.py ~/Desktop/MyTripFootage

# 5. (Optional) Analyze a reference reel MP4 or music track
.venv/bin/python studio/reference.py ~/Downloads/reference_reel.mp4

# 6. Launch Reel Studio -> http://localhost:4106
./start.sh
```

## Using with Antigravity
See [`ANTIGRAVITY_PROMPT.md`](ANTIGRAVITY_PROMPT.md) for a one-paste setup prompt you can send directly to Antigravity, and [`skills/copy-reel/SKILL.md`](skills/copy-reel/SKILL.md) for the agent skill.
