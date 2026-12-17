#!/usr/bin/env python3
"""Scan a folder of videos and build 720p H.264 scrub proxies, 3s preview cards, and catalog.json."""
import argparse
import concurrent.futures
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".mkv"}
ROOT = Path(__file__).resolve().parent.parent
WORKSPACE = Path(os.environ.get("STUDIO_DATA_DIR") or (ROOT / "workspace")).resolve()


def _detect_encoder() -> list[str]:
    if platform.system() == "Darwin":
        r = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True)
        if "h264_videotoolbox" in r.stdout:
            return ["-c:v", "h264_videotoolbox", "-b:v", "3500k"]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "26"]


def probe_video(path: Path) -> dict | None:
    cmd = [
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height:format=duration",
        "-of", "json", str(path),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        return None
    try:
        data = json.loads(r.stdout)
        st = (data.get("streams") or [{}])[0]
        dur = float((data.get("format") or {}).get("duration") or 0)
        w = int(st.get("width") or 0)
        h = int(st.get("height") or 0)
        if w <= 0 or h <= 0 or dur < 1.5:
            return None
        return {"width": w, "height": h, "dur": round(dur, 2)}
    except Exception:
        return None


def guess_camera(name: str) -> str:
    u = name.upper()
    if u.startswith("DJI_"):
        return "drone"
    if u.startswith(("GH", "GX", "GOPR")):
        return "gopro"
    if u.startswith(("IMG_", "RPReplay")) or "IPHONE" in u:
        return "iphone"
    if u.startswith(("P10", "P11", "P12")):
        return "lumix"
    return "camera"


def guess_category(path: Path) -> str:
    parent = path.parent.name.lower()
    if any(k in parent for k in ("drone", "aerial", "dji")):
        return "aerial"
    if any(k in parent for k in ("snow", "alpine", "mountain")):
        return "mountains"
    if any(k in parent for k in ("ocean", "beach", "coast", "sea")):
        return "ocean"
    if any(k in parent for k in ("road", "drive", "car")):
        return "road"
    if any(k in parent for k in ("sunset", "dusk", "night")):
        return "sunset"
    return "footage"


def build_proxy_and_preview(clip: dict, proxies_dir: Path, clips_dir: Path, enc: list[str]) -> tuple[str, bool]:
    src = clip["path"]
    proxy_out = proxies_dir / f"{clip['id']}_proxy.mp4"
    prev_out = clips_dir / clip["preview_file"]

    if not (proxy_out.exists() and proxy_out.stat().st_size > 10000):
        tmp = proxy_out.with_suffix(".tmp.mp4")
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-i", src, "-an",
            "-vf", "scale='if(gt(iw,ih),1280,-2)':'if(gt(iw,ih),-2,1280)',fps=24",
            *enc, "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            str(tmp),
        ]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 5000:
            tmp.replace(proxy_out)
        elif tmp.exists():
            tmp.unlink(missing_ok=True)

    clip["proxy_path"] = str(proxy_out) if proxy_out.exists() else src

    if not (prev_out.exists() and prev_out.stat().st_size > 5000):
        tmp = prev_out.with_suffix(".tmp.mp4")
        prev_src = clip["proxy_path"]
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-ss", f"{clip['t0']:.1f}", "-i", prev_src, "-t", "3.0", "-an",
            "-vf", "scale='if(gt(iw,ih),640,-2)':'if(gt(iw,ih),-2,640)',fps=24",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            str(tmp),
        ]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 3000:
            tmp.replace(prev_out)
        elif tmp.exists():
            tmp.unlink(missing_ok=True)

    return clip["id"], prev_out.exists()


def scan_folder(folder: Path, limit: int = 120, workers: int = 4) -> dict:
    folder = folder.expanduser().resolve()
    if not folder.exists():
        raise FileNotFoundError(f"Folder not found: {folder}")

    WORKSPACE.mkdir(parents=True, exist_ok=True)
    clips_dir = WORKSPACE / "clips"
    proxies_dir = WORKSPACE / "proxies"
    clips_dir.mkdir(parents=True, exist_ok=True)
    proxies_dir.mkdir(parents=True, exist_ok=True)

    files = []
    for p in sorted(folder.rglob("*")):
        if p.is_file() and p.suffix.lower() in VIDEO_EXTS and not p.name.startswith("._"):
            files.append(p)
            if len(files) >= limit:
                break

    catalog = []
    for idx, p in enumerate(files, 1):
        info = probe_video(p)
        if not info:
            continue
        cid = f"C{idx:03d}"
        t0 = round(min(max(0.0, info["dur"] * 0.2), max(0.0, info["dur"] - 3.2)), 1)
        catalog.append({
            "id": cid,
            "key": f"{p.stem.upper()}",
            "filename": p.name,
            "path": str(p),
            "proxy_path": "",
            "category": guess_category(p),
            "t0": t0,
            "src_dur": info["dur"],
            "width": info["width"],
            "height": info["height"],
            "is_vertical": info["height"] > info["width"],
            "x_focus": 0.5,
            "speed": 1.0,
            "desc": f"{p.parent.name} / {p.name} ({info['width']}x{info['height']}, {info['dur']:.1f}s)",
            "in_v8": False,
            "v8_acts": [],
            "preview_file": f"{cid}.mp4",
            "rev": 1,
            "curated": True,
            "camera": guess_camera(p.name),
            "ai_tags": p.parent.name,
        })

    enc = _detect_encoder()
    print(f"Found {len(catalog)} videos in {folder}. Building proxies & 3s previews ({workers} workers)...", flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        results = list(ex.map(lambda c: build_proxy_and_preview(c, proxies_dir, clips_dir, enc), catalog))

    ok = sum(1 for _, s in results if s)
    (WORKSPACE / "catalog.json").write_text(json.dumps(catalog, indent=2))
    print(f"Done: {ok}/{len(catalog)} clips ready in {WORKSPACE}", flush=True)
    return {"ok": True, "count": len(catalog), "ready": ok, "folder": str(folder)}


def main():
    ap = argparse.ArgumentParser(description="Scan a video folder into Reel Studio")
    ap.add_argument("folder", help="Path to your footage folder")
    ap.add_argument("--limit", type=int, default=120)
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()
    res = scan_folder(Path(args.folder), limit=args.limit, workers=args.workers)
    print(json.dumps(res))


if __name__ == "__main__":
    main()
