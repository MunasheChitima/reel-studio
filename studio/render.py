#!/usr/bin/env python3
"""Standalone pure-ffmpeg 1080x1920 vertical renderer for Reel Studio (macOS + Linux)."""
import json
import os
import platform
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKSPACE = Path(os.environ.get("STUDIO_DATA_DIR") or (ROOT / "workspace")).resolve()
DEFAULT_LUT = ROOT / "luts" / "film.cube"


def _video_encoder() -> list[str]:
    if platform.system() == "Darwin":
        r = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True)
        if "h264_videotoolbox" in r.stdout:
            return ["-c:v", "h264_videotoolbox", "-b:v", "14M"]
    return ["-c:v", "libx264", "-preset", "fast", "-crf", "18"]


def prepare_audio(music_wav: Path, mode: str, total: float, fade_out: float, out_wav: Path) -> str | None:
    if not music_wav.is_file():
        return None
    if mode == "balanced":
        af = (
            f"atrim=0:{total:.3f},asetpts=PTS-STARTPTS,"
            "acompressor=threshold=-26dB:ratio=3.5:attack=15:release=250:makeup=3,"
            "alimiter=limit=-1.5dB:attack=5:release=50,"
            "loudnorm=I=-14:TP=-1.5:LRA=6,"
            f"afade=t=out:st={max(0.0, total - fade_out):.3f}:d={fade_out:.3f}"
        )
    else:
        af = (
            f"atrim=0:{total:.3f},asetpts=PTS-STARTPTS,"
            "loudnorm=I=-14:TP=-1.5:LRA=11,"
            f"afade=t=out:st={max(0.0, total - fade_out):.3f}:d={fade_out:.3f}"
        )
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(music_wav), "-af", af, "-ar", "48000", "-ac", "2", str(out_wav)],
        check=True,
    )
    return str(out_wav)


def render_clip_segment(it: dict, out_mp4: Path, w: int, h: int, fps: int, use_lut: bool, lut_path: Path) -> float:
    dur = max(0.3, float(it.get("dur") or 1.5))
    spd = max(0.5, min(2.5, float(it.get("speed") or 1.0)))
    src_dur = float(it.get("src_dur") or 60.0)
    s_in = max(0.0, float(it.get("src_in") or 0.0))
    need_src = dur * spd
    if s_in + need_src > src_dur - 0.15:
        s_in = max(0.0, src_dur - need_src - 0.15)
    cx = max(0.0, min(1.0, float(it.get("x_focus") if it.get("x_focus") is not None else 0.5)))
    zoom = max(1.0, min(2.0, float(it.get("zoom") or 1.0)))

    # Scale to cover target * zoom, then crop exact w x h at horizontal focus cx
    sw = int(round(w * zoom))
    sh = int(round(h * zoom))
    vf_parts = [
        f"setpts=(PTS-STARTPTS)/{spd:.4f}",
        f"fps={fps}",
        f"scale={sw}:{sh}:force_original_aspect_ratio=increase:flags=lanczos",
        f"crop={w}:{h}:x='(iw-{w})*{cx:.3f}':y='(ih-{h})*0.5'",
        "setsar=1",
    ]
    if use_lut and lut_path.is_file():
        esc = str(lut_path).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
        vf_parts.append(f"lut3d='{esc}'")

    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{s_in:.3f}", "-i", str(it["path"]),
        "-t", f"{need_src + 0.15:.3f}", "-an",
        "-vf", ",".join(vf_parts),
        "-t", f"{dur:.3f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p",
        str(out_mp4),
    ]
    subprocess.run(cmd, check=True)
    return dur


def main():
    t0 = time.time()
    state_path = WORKSPACE / "timeline_state.json"
    if not state_path.is_file():
        raise RuntimeError("No timeline_state.json found")
    state = json.loads(state_path.read_text())
    items = state.get("items") or []
    if not items:
        raise RuntimeError("Timeline has no clips")

    fps = int(state.get("fps") or 30)
    w = int(state.get("width") or 1080)
    h = int(state.get("height") or 1920)
    use_lut = bool(state.get("use_lut", True))
    use_grain = bool(state.get("use_grain", True))
    audio_mode = str(state.get("audio_mode") or "balanced")
    fade_out = float(state.get("fade_out_sec") if state.get("fade_out_sec") is not None else 1.5)

    renders_dir = WORKSPACE / "renders"
    renders_dir.mkdir(parents=True, exist_ok=True)
    out_name = "reel_studio_cut.mp4"
    final_mp4 = renders_dir / out_name
    tmp_final = renders_dir / f".{out_name}.tmp.mp4"

    with tempfile.TemporaryDirectory(prefix="reel_render_") as td:
        tdir = Path(td)
        seg_paths: list[Path] = []
        seg_durs: list[float] = []
        seg_trans: list[tuple[str, float]] = []

        for idx, it in enumerate(items):
            sp = tdir / f"seg_{idx:03d}.mp4"
            tr = str(it.get("transition") or "cut")
            trd = float(it.get("transition_dur") or 0.0) if (idx > 0 and tr != "cut") else 0.0
            d = float(it.get("dur") or 1.5)
            if trd >= d * 0.55:
                trd = round(d * 0.4, 2)
            # Add overlap padding to previous clip if xfade
            render_it = dict(it)
            render_it["dur"] = d + trd
            actual_d = render_clip_segment(render_it, sp, w, h, fps, use_lut, DEFAULT_LUT)
            seg_paths.append(sp)
            seg_durs.append(actual_d)
            seg_trans.append((tr, trd))

        # Assemble filter_complex with xfade or concat
        inputs = []
        for p in seg_paths:
            inputs += ["-i", str(p)]

        fc_parts = []
        cur_label = "[0:v]"
        cur_len = seg_durs[0]

        for idx in range(1, len(seg_paths)):
            tr, trd = seg_trans[idx]
            nxt = f"[{idx}:v]"
            out_lbl = f"[v{idx}]"
            if tr != "cut" and trd > 0.04:
                xf_name = tr.split(":", 1)[1] if tr.startswith("xfade:") else ("fadeblack" if tr == "dip_black" else "fade")
                offset = max(0.0, cur_len - trd)
                fc_parts.append(f"{cur_label}{nxt}xfade=transition={xf_name}:duration={trd:.3f}:offset={offset:.3f}{out_lbl}")
                cur_len = offset + seg_durs[idx]
            else:
                fc_parts.append(f"{cur_label}{nxt}concat=n=2:v=1:a=0{out_lbl}")
                cur_len += seg_durs[idx]
            cur_label = out_lbl

        post_v = []
        if fade_out > 0.05:
            post_v.append(f"fade=t=out:st={max(0.0, cur_len - fade_out):.2f}:d={fade_out:.2f}")
        if use_grain:
            post_v.append("noise=alls=3:allf=t")
        if post_v:
            fc_parts.append(f"{cur_label}{','.join(post_v)}[vout]")
            v_map = "[vout]"
        else:
            v_map = cur_label

        music_wav = WORKSPACE / "music.wav"
        leveled = prepare_audio(music_wav, audio_mode, cur_len, fade_out, tdir / "audio_leveled.wav")

        enc = _video_encoder()
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *inputs]
        if leveled:
            cmd += ["-i", leveled]
        if fc_parts:
            cmd += ["-filter_complex", ";".join(fc_parts), "-map", v_map]
        else:
            cmd += ["-map", "0:v:0"]
        if leveled:
            cmd += ["-map", f"{len(seg_paths)}:a:0", "-c:a", "aac", "-b:a", "192k", "-shortest"]
        cmd += [*enc, "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(tmp_final)]
        subprocess.run(cmd, check=True)

    tmp_final.replace(final_mp4)
    elapsed = round(time.time() - t0, 1)
    print(json.dumps({
        "ok": True,
        "file": out_name,
        "path": str(final_mp4),
        "duration": round(cur_len, 2),
        "clips": len(items),
        "size_mb": round(final_mp4.stat().st_size / (1024 * 1024), 2),
        "elapsed": elapsed,
        "audio_mode": audio_mode,
        "encoder": enc[1],
    }), flush=True)


if __name__ == "__main__":
    main()
