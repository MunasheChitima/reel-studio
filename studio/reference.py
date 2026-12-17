#!/usr/bin/env python3
"""Analyze a reference reel MP4 or audio track -> workspace/music.wav + workspace/music_meta.json."""
import argparse
import json
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKSPACE = Path(os.environ.get("STUDIO_DATA_DIR") or (ROOT / "workspace")).resolve()


def extract_audio(src: Path, out_wav: Path, max_sec: float | None = None) -> float:
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src)]
    if max_sec:
        cmd += ["-t", f"{max_sec:.3f}"]
    cmd += ["-vn", "-ac", "2", "-ar", "44100", str(out_wav)]
    subprocess.run(cmd, check=True)
    pr = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(out_wav)],
        capture_output=True, text=True, check=True,
    )
    return float(pr.stdout.strip() or 0.0)


def detect_scene_cuts(video_path: Path, threshold: float = 0.28) -> list[float]:
    cmd = [
        "ffmpeg", "-hide_banner", "-i", str(video_path),
        "-vf", f"select='gt(scene,{threshold})',showinfo",
        "-f", "null", "-",
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    cuts = []
    for m in re.finditer(r"pts_time:([0-9.]+)", r.stderr):
        t = round(float(m.group(1)), 3)
        if not cuts or t - cuts[-1] >= 0.25:
            cuts.append(t)
    return cuts


def analyze_reference(src_path: Path, max_sec: float | None = None) -> dict:
    src_path = src_path.expanduser().resolve()
    if not src_path.is_file():
        raise FileNotFoundError(f"Reference/audio file not found: {src_path}")

    WORKSPACE.mkdir(parents=True, exist_ok=True)
    out_wav = WORKSPACE / "music.wav"
    dur = extract_audio(src_path, out_wav, max_sec=max_sec)

    beats: list[float] = []
    downbeats: list[float] = []
    peaks: list[float] = []
    bpm = 120.0

    try:
        import librosa
        import numpy as np

        y, sr = librosa.load(str(out_wav), sr=22050, mono=True)
        dur = float(len(y) / sr)
        tempo, beat_frames = librosa.beat.beat_track(y=y, sr=sr)
        bpm = round(float(np.asarray(tempo).reshape(-1)[0]), 1)
        beats = [round(float(t), 3) for t in librosa.frames_to_time(beat_frames, sr=sr)]
        downbeats = beats[::4]

        n_bars = 240
        chunk = max(1, len(y) // n_bars)
        raw_peaks = [float(np.sqrt(np.mean(y[i * chunk:(i + 1) * chunk] ** 2))) for i in range(n_bars)]
        mx = max(raw_peaks) or 1.0
        peaks = [round(p / mx, 3) for p in raw_peaks]
    except Exception:
        # Pure-stdlib fallback grid (120 BPM)
        step = 0.5
        t = 0.0
        while t < dur:
            beats.append(round(t, 3))
            t += step
        downbeats = beats[::4]
        peaks = [0.5] * 240

    is_video = src_path.suffix.lower() in {".mp4", ".mov", ".m4v", ".mkv", ".webm"}
    ref_cuts = detect_scene_cuts(src_path) if is_video else []

    q = dur / 4.0
    sections = [
        {"name": "Act I · Hook", "t_in": 0.0, "t_out": round(q, 2)},
        {"name": "Act II · Build", "t_in": round(q, 2), "t_out": round(2 * q, 2)},
        {"name": "Act III · Peak", "t_in": round(2 * q, 2), "t_out": round(3 * q, 2)},
        {"name": "Act IV · Finale", "t_in": round(3 * q, 2), "t_out": round(dur, 2)},
    ]

    meta = {
        "source": str(src_path),
        "duration": round(dur, 3),
        "bpm": bpm,
        "beats": beats,
        "downbeats": downbeats,
        "peaks": peaks,
        "reference_cuts": ref_cuts,
        "sections": sections,
    }
    (WORKSPACE / "music_meta.json").write_text(json.dumps(meta, indent=2))
    return meta


def main():
    ap = argparse.ArgumentParser(description="Analyze reference MP4 or audio track for Reel Studio")
    ap.add_argument("path", help="Path to reference .mp4 or music .wav/.mp3")
    ap.add_argument("--max-seconds", type=float, default=None)
    args = ap.parse_args()
    meta = analyze_reference(Path(args.path), max_sec=args.max_seconds)
    print(json.dumps({"ok": True, "duration": meta["duration"], "bpm": meta["bpm"], "beats": len(meta["beats"]), "reference_cuts": len(meta["reference_cuts"])}))


if __name__ == "__main__":
    main()
