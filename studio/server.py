#!/usr/bin/env python3
"""
Director Shot-Selection Web UI Server (127.0.0.1:4105)
Stdlib-only ThreadingHTTPServer with HTTP Range video streaming,
live selection persistence, live raw-drive rescrubbing, /api/clone,
on-demand missing clip rendering, and export.
"""
import json
import os
import re
import subprocess
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import sys
from pathlib import Path

HOST = os.environ.get("STUDIO_HOST", "0.0.0.0")
PORT = int(os.environ.get("STUDIO_PORT", "4106"))

STUDIO_DIR = Path(__file__).resolve().parent
REPO_ROOT = STUDIO_DIR.parent
BASE_DIR = str(Path(os.environ.get("STUDIO_DATA_DIR") or (REPO_ROOT / "workspace")).resolve())
CLIPS_DIR = os.path.join(BASE_DIR, "clips")
RENDERS_DIR = os.path.join(BASE_DIR, "renders")
CATALOG_PATH = os.path.join(BASE_DIR, "catalog.json")
SELECTIONS_PATH = os.path.join(BASE_DIR, "selections.json")
EXPORT_PATH = os.path.join(BASE_DIR, "approved_cuts.json")
TIMELINE_PATH = os.path.join(BASE_DIR, "timeline_state.json")
MUSIC_META_PATH = os.path.join(BASE_DIR, "music_meta.json")
MUSIC_WAV_PATH = os.path.join(BASE_DIR, "music.wav")
RENDER_SCRIPT = str(STUDIO_DIR / "render.py")
DAAAM_PY = sys.executable
INDEX_PATH = str(STUDIO_DIR / "index.html")

DATA_LOCK = threading.Lock()
RESCRUB_LOCK = threading.Lock()
RENDER_LOCK = threading.Lock()
RENDER_STATE = {
    "status": "idle",
    "started_at": None,
    "finished_at": None,
    "error": None,
    "result": None,
    "rev": 0,
}

VALID_STATUSES = {"hero", "keep", "kill", "unreviewed"}


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_json(path: str, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def atomic_write_json(path: str, payload):
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    os.replace(tmp, path)


def render_clip_preview(src_path: str, t0: float, out_path: str, scale_max: int = 640, fps: int = 24, crf: int = 26) -> tuple[bool, str]:
    tmp_path = f"{out_path}.{os.getpid()}.{threading.get_ident()}.tmp.mp4"
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel", "error",
        "-ss", f"{t0:.1f}",
        "-i", src_path,
        "-t", "3.0",
        "-an",
        "-vf", f"scale='if(gt(iw,ih),{scale_max},-2)':'if(gt(iw,ih),-2,{scale_max})',fps={fps}",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", str(crf),
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
        "-y",
        tmp_path,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not os.path.exists(tmp_path) or os.path.getsize(tmp_path) < 5000:
        err = proc.stderr.strip() or f"exit={proc.returncode}"
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        return False, err
    os.replace(tmp_path, out_path)
    return True, "ok"


def compute_counts(clips: list, selections: dict) -> dict:
    counts = {
        "total": len(clips),
        "hero": 0,
        "keep": 0,
        "kill": 0,
        "unreviewed": 0,
        "approved_by_category": {},
    }
    for c in clips:
        sel = selections.get(c["id"], {})
        st = sel.get("status", "unreviewed")
        if st not in VALID_STATUSES:
            st = "unreviewed"
        counts[st] += 1
        if st in ("hero", "keep"):
            cat = c.get("category", "other")
            counts["approved_by_category"][cat] = counts["approved_by_category"].get(cat, 0) + 1
    return counts


class ReuseThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class SelectorHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        pass

    def _send_json(self, status: int, payload: dict):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0 or length > 2_000_000:
            raise ValueError("Invalid Content-Length")
        raw = self.rfile.read(length)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def do_HEAD(self):
        parsed = urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            return
        if parsed.path.startswith("/clips/"):
            self._serve_clip(parsed.path[len("/clips/"):], head_only=True)
            return
        if parsed.path.startswith("/full/"):
            self._serve_full_clip(parsed.path[len("/full/"):], head_only=True)
            return
        if parsed.path == "/media/music.wav":
            self._serve_media_file(MUSIC_WAV_PATH, "audio/wav", head_only=True)
            return
        if parsed.path.startswith("/renders/"):
            fn = parsed.path[len("/renders/"):]
            if re.fullmatch(r"[A-Za-z0-9_.-]+\.mp4", fn):
                self._serve_media_file(os.path.join(RENDERS_DIR, fn), "video/mp4", head_only=True)
                return
        self.send_error(404)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/" or path == "/index.html":
            if not os.path.exists(INDEX_PATH):
                self.send_error(404, "index.html not found")
                return
            with open(INDEX_PATH, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return

        if path == "/api/catalog":
            with DATA_LOCK:
                clips = read_json(CATALOG_PATH, [])
                selections = read_json(SELECTIONS_PATH, {})
                export_exists = os.path.exists(EXPORT_PATH)
            self._send_json(200, {
                "clips": clips,
                "selections": selections,
                "counts": compute_counts(clips, selections),
                "export_exists": export_exists,
            })
            return

        if path == "/api/timeline":
            with DATA_LOCK:
                tl = read_json(TIMELINE_PATH, {"fps": 30, "width": 1080, "height": 1920, "use_lut": True, "use_grain": True, "audio_mode": "balanced", "fade_out_sec": 1.5, "items": []})
                music = read_json(MUSIC_META_PATH, {"duration": 30.13, "bpm": 129.2, "beats": [], "downbeats": [], "peaks": [], "sections": []})
            with RENDER_LOCK:
                rstate = dict(RENDER_STATE)
            self._send_json(200, {"timeline": tl, "music": music, "render": rstate})
            return

        if path == "/api/render/status":
            with RENDER_LOCK:
                rstate = dict(RENDER_STATE)
            self._send_json(200, rstate)
            return

        if path == "/media/music.wav":
            self._serve_media_file(MUSIC_WAV_PATH, "audio/wav", head_only=False)
            return

        if path.startswith("/renders/"):
            fn = path[len("/renders/"):]
            if not re.fullmatch(r"[A-Za-z0-9_.-]+\.mp4", fn):
                self.send_error(400, "Invalid render filename")
                return
            self._serve_media_file(os.path.join(RENDERS_DIR, fn), "video/mp4", head_only=False)
            return

        if path.startswith("/clips/"):
            self._serve_clip(path[len("/clips/"):], head_only=False)
            return

        if path.startswith("/full/"):
            self._serve_full_clip(path[len("/full/"):], head_only=False)
            return

        self.send_error(404, "Not Found")

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/save":
            self._handle_save()
            return
        if path == "/api/rescrub":
            self._handle_rescrub()
            return
        if path == "/api/clone":
            self._handle_clone()
            return
        if path == "/api/export":
            self._handle_export()
            return
        if path == "/api/timeline/save":
            self._handle_timeline_save()
            return
        if path == "/api/render":
            self._handle_render()
            return
        if path == "/api/tag_moment":
            self._handle_tag_moment()
            return

        self._send_json(404, {"ok": False, "error": "Unknown endpoint"})

    def _serve_media_file(self, file_path: str, content_type: str, head_only: bool = False):
        if not os.path.isfile(file_path):
            self.send_error(404, "File not found")
            return
        size = os.path.getsize(file_path)
        range_header = self.headers.get("Range")
        start, end, status = 0, size - 1, 200
        if range_header:
            m = re.match(r"bytes=(\d*)-(\d*)", range_header.strip())
            if m and (m.group(1) or m.group(2)):
                r_start, r_end = m.group(1), m.group(2)
                if r_start == "":
                    length = int(r_end)
                    start = max(0, size - length)
                else:
                    start = int(r_start)
                    end = int(r_end) if r_end else size - 1
                end = min(end, size - 1)
                if start <= end < size:
                    status = 206
        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if head_only:
            return
        try:
            with open(file_path, "rb") as f:
                f.seek(start)
                rem = length
                while rem > 0:
                    chunk = f.read(min(65536, rem))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    rem -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _handle_timeline_save(self):
        try:
            body = self._read_json_body()
        except Exception as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
            return
        items = body.get("items")
        if not isinstance(items, list):
            self._send_json(400, {"ok": False, "error": "items must be a list"})
            return
        with DATA_LOCK:
            tl = {
                "title": str(body.get("title") or "Reel Studio Cut"),
                "fps": int(body.get("fps") or 30),
                "width": int(body.get("width") or 1080),
                "height": int(body.get("height") or 1920),
                "use_lut": bool(body.get("use_lut", True)),
                "use_grain": bool(body.get("use_grain", True)),
                "audio_mode": str(body.get("audio_mode") or "balanced"),
                "fade_out_sec": float(body.get("fade_out_sec") if body.get("fade_out_sec") is not None else 1.5),
                "items": items,
                "updated_at": now_iso(),
            }
            atomic_write_json(TIMELINE_PATH, tl)
        self._send_json(200, {"ok": True, "timeline": tl})

    def _handle_render(self):
        try:
            body = self._read_json_body()
            if isinstance(body.get("items"), list):
                with DATA_LOCK:
                    tl = {
                        "title": str(body.get("title") or "Reel Studio Cut"),
                        "fps": int(body.get("fps") or 30),
                        "width": int(body.get("width") or 1080),
                        "height": int(body.get("height") or 1920),
                        "use_lut": bool(body.get("use_lut", True)),
                        "use_grain": bool(body.get("use_grain", True)),
                        "audio_mode": str(body.get("audio_mode") or "balanced"),
                        "fade_out_sec": float(body.get("fade_out_sec") if body.get("fade_out_sec") is not None else 1.5),
                        "items": body["items"],
                        "updated_at": now_iso(),
                    }
                    atomic_write_json(TIMELINE_PATH, tl)
        except Exception:
            pass

        with RENDER_LOCK:
            if RENDER_STATE["status"] == "rendering":
                self._send_json(409, {"ok": False, "error": "Render already in progress", "render": dict(RENDER_STATE)})
                return
            RENDER_STATE["status"] = "rendering"
            RENDER_STATE["started_at"] = now_iso()
            RENDER_STATE["finished_at"] = None
            RENDER_STATE["error"] = None
            RENDER_STATE["rev"] += 1
            rev = RENDER_STATE["rev"]

        def _worker():
            try:
                proc = subprocess.run([DAAAM_PY, RENDER_SCRIPT], capture_output=True, text=True, timeout=600)
                if proc.returncode != 0:
                    err = (proc.stderr or proc.stdout or f"exit={proc.returncode}").strip()[-1200:]
                    with RENDER_LOCK:
                        RENDER_STATE["status"] = "error"
                        RENDER_STATE["finished_at"] = now_iso()
                        RENDER_STATE["error"] = err
                    return
                lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip().startswith("{")]
                res = json.loads(lines[-1]) if lines else {"ok": True, "file": "reel_studio_cut.mp4"}
                res["url"] = f"/renders/{res['file']}?v={rev}"
                with RENDER_LOCK:
                    RENDER_STATE["status"] = "done"
                    RENDER_STATE["finished_at"] = now_iso()
                    RENDER_STATE["result"] = res
                    RENDER_STATE["error"] = None
            except Exception as exc:
                with RENDER_LOCK:
                    RENDER_STATE["status"] = "error"
                    RENDER_STATE["finished_at"] = now_iso()
                    RENDER_STATE["error"] = str(exc)

        threading.Thread(target=_worker, daemon=True).start()
        with RENDER_LOCK:
            self._send_json(202, {"ok": True, "render": dict(RENDER_STATE)})

    def _serve_full_clip(self, clip_id: str, head_only: bool = False):
        if not re.fullmatch(r"[A-Za-z0-9_-]+", clip_id):
            self.send_error(400, "Invalid clip id")
            return
        with DATA_LOCK:
            clips = read_json(CATALOG_PATH, [])
            clip = next((c for c in clips if c["id"] == clip_id), None)
        if not clip:
            self.send_error(404, "Clip not found")
            return
        target = clip.get("proxy_path") or ""
        if not target or not os.path.isfile(target):
            target = clip.get("path") or ""
        if not target or not os.path.isfile(target):
            self.send_error(404, "Source/proxy video not found")
            return
        self._serve_media_file(target, "video/mp4", head_only=head_only)

    def _handle_tag_moment(self):
        try:
            body = self._read_json_body()
        except Exception as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
            return

        cid = str(body.get("id") or "").strip()
        if not cid:
            self._send_json(400, {"ok": False, "error": "Missing clip id"})
            return

        with DATA_LOCK:
            clips = read_json(CATALOG_PATH, [])
            src_clip = next((c for c in clips if c["id"] == cid), None)
            if not src_clip:
                self._send_json(404, {"ok": False, "error": f"Unknown clip id: {cid}"})
                return
            src_path = src_clip["path"]
            proxy_path = src_clip.get("proxy_path") or ""
            src_dur = float(src_clip["src_dur"])
            base_id = cid.split("_")[0]
            existing_ids = {c["id"] for c in clips}
            new_id = None
            for idx in range(1, 99):
                cand = f"{base_id}_m{idx}"
                if cand not in existing_ids:
                    new_id = cand
                    break
            if not new_id:
                self._send_json(400, {"ok": False, "error": "Too many tagged moments for this clip"})
                return

        t0 = float(body.get("t0") or 0.0)
        t0 = round(max(0.0, min(t0, max(0.0, src_dur - 1.5))), 1)
        x_focus = round(max(0.0, min(1.0, float(body.get("x_focus") if body.get("x_focus") is not None else src_clip.get("x_focus", 0.5)))), 2)
        status = str(body.get("status") or "hero").strip().lower()
        if status not in VALID_STATUSES:
            status = "hero"
        note = str(body.get("note") or "").strip()[:500]
        add_to_tl = bool(body.get("add_to_timeline", False))
        dur = max(0.5, min(10.0, float(body.get("dur") or 2.0)))

        # Render 3s preview from proxy (fast!) or raw source
        preview_src = proxy_path if (proxy_path and os.path.isfile(proxy_path)) else src_path
        preview_file = f"{new_id}.mp4"
        out_path = os.path.join(CLIPS_DIR, preview_file)
        with RESCRUB_LOCK:
            ok, msg = render_clip_preview(preview_src, t0, out_path)
            if not ok:
                self._send_json(500, {"ok": False, "error": f"preview render failed: {msg}"})
                return

        with DATA_LOCK:
            clips = read_json(CATALOG_PATH, [])
            selections = read_json(SELECTIONS_PATH, {})
            src_idx = next((i for i, c in enumerate(clips) if c["id"] == cid), len(clips) - 1)
            new_clip = dict(src_clip)
            new_clip["id"] = new_id
            new_clip["key"] = f"{src_clip['key']}_{new_id.split('_')[-1].upper()}"
            new_clip["t0"] = t0
            new_clip["x_focus"] = x_focus
            new_clip["preview_file"] = preview_file
            new_clip["rev"] = 1
            new_clip["curated"] = True
            new_clip["desc"] = note if note else f"Hero moment @ {t0:.1f}s — {src_clip['desc']}"
            clips.insert(src_idx + 1, new_clip)
            atomic_write_json(CATALOG_PATH, clips)

            sel = {
                "status": status,
                "t0": t0,
                "x_focus": x_focus,
                "speed": 1.0,
                "roles": ["hero_hold"] if status == "hero" else [],
                "note": note,
                "updated_at": now_iso(),
            }
            selections[new_id] = sel
            atomic_write_json(SELECTIONS_PATH, selections)
            counts = compute_counts(clips, selections)

            tl_out = None
            if add_to_tl:
                tl = read_json(TIMELINE_PATH, {"title": "Reel Studio Cut", "fps": 30, "width": 1080, "height": 1920, "use_lut": True, "use_grain": True, "audio_mode": "balanced", "fade_out_sec": 1.5, "items": []})
                tl.setdefault("items", []).append({
                    "uid": f"H_{new_id}",
                    "clip_id": new_id,
                    "filename": new_clip["filename"],
                    "path": new_clip["path"],
                    "desc": new_clip["desc"],
                    "dur": round(dur, 2),
                    "src_in": t0,
                    "src_dur": src_dur,
                    "x_focus": x_focus,
                    "zoom": 1.0,
                    "speed": 1.0,
                    "transition": "cut",
                    "transition_dur": 0.0,
                })
                tl["updated_at"] = now_iso()
                atomic_write_json(TIMELINE_PATH, tl)
                tl_out = tl

        self._send_json(200, {
            "ok": True,
            "clip": new_clip,
            "selection": sel,
            "counts": counts,
            "timeline": tl_out,
        })

    def _serve_clip(self, filename: str, head_only: bool = False):
        if not re.fullmatch(r"[A-Za-z0-9_-]+\.mp4", filename):
            self.send_error(400, "Invalid clip filename")
            return
        file_path = os.path.join(CLIPS_DIR, filename)

        if not os.path.isfile(file_path):
            # On-demand fallback render if valid in catalog.json
            with DATA_LOCK:
                clips = read_json(CATALOG_PATH, [])
                clip = next((c for c in clips if c.get("preview_file") == filename), None)
            if clip and os.path.exists(clip["path"]):
                with RESCRUB_LOCK:
                    if not os.path.isfile(file_path):
                        render_clip_preview(clip["path"], float(clip.get("t0", 0.0)), file_path, scale_max=480, fps=20, crf=27)

        if not os.path.isfile(file_path):
            self.send_error(404, "Clip not found")
            return

        size = os.path.getsize(file_path)
        range_header = self.headers.get("Range")
        start = 0
        end = size - 1
        status = 200

        if range_header:
            m = re.match(r"bytes=(\d*)-(\d*)", range_header.strip())
            if not m:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            r_start, r_end = m.group(1), m.group(2)
            if r_start == "" and r_end == "":
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if r_start == "":
                suffix_len = int(r_end)
                start = max(0, size - suffix_len)
                end = size - 1
            else:
                start = int(r_start)
                end = int(r_end) if r_end != "" else size - 1
            if start >= size or end < start:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            end = min(end, size - 1)
            status = 206

        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()

        if head_only:
            return

        try:
            with open(file_path, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(65536, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _handle_save(self):
        try:
            body = self._read_json_body()
        except Exception as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
            return

        cid = str(body.get("id") or "").strip()
        if not cid:
            self._send_json(400, {"ok": False, "error": "Missing clip id"})
            return

        with DATA_LOCK:
            clips = read_json(CATALOG_PATH, [])
            clip_map = {c["id"]: c for c in clips}
            if cid not in clip_map:
                self._send_json(404, {"ok": False, "error": f"Unknown clip id: {cid}"})
                return

            selections = read_json(SELECTIONS_PATH, {})
            cur = dict(selections.get(cid) or {})

            if "status" in body:
                st = str(body["status"]).strip().lower()
                if st not in VALID_STATUSES:
                    self._send_json(400, {"ok": False, "error": f"Invalid status: {st}"})
                    return
                cur["status"] = st

            if "x_focus" in body:
                xf = float(body["x_focus"])
                cur["x_focus"] = round(max(0.0, min(1.0, xf)), 2)

            if "speed" in body:
                spd = float(body["speed"])
                cur["speed"] = round(max(0.5, min(2.5, spd)), 2)

            if "roles" in body:
                roles = body["roles"]
                if isinstance(roles, list):
                    cur["roles"] = [str(r).strip() for r in roles if str(r).strip()]

            if "note" in body:
                cur["note"] = str(body["note"])[:500]

            if "t0" not in cur:
                cur["t0"] = clip_map[cid]["t0"]
            cur["updated_at"] = now_iso()

            selections[cid] = cur
            atomic_write_json(SELECTIONS_PATH, selections)
            counts = compute_counts(clips, selections)

        self._send_json(200, {"ok": True, "id": cid, "selection": cur, "counts": counts})

    def _handle_rescrub(self):
        try:
            body = self._read_json_body()
        except Exception as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
            return

        cid = str(body.get("id") or "").strip()
        if not cid:
            self._send_json(400, {"ok": False, "error": "Missing clip id"})
            return

        with DATA_LOCK:
            clips = read_json(CATALOG_PATH, [])
            clip = next((c for c in clips if c["id"] == cid), None)
            if not clip:
                self._send_json(404, {"ok": False, "error": f"Unknown clip id: {cid}"})
                return
            src_path = clip["path"]
            src_dur = float(clip.get("src_dur", 0.0))
            cur_t0 = float(clip.get("t0", 0.0))

        if not os.path.exists(src_path):
            self._send_json(400, {"ok": False, "error": f"Source drive file unavailable: {src_path}"})
            return

        if "t0" in body and body["t0"] is not None:
            target = float(body["t0"])
        else:
            delta = float(body.get("delta", 0.0))
            target = cur_t0 + delta

        max_t0 = 0.0 if src_dur < 3.5 else max(0.0, src_dur - 3.2)
        new_t0 = round(max(0.0, min(max_t0, target)), 1)
        out_path = os.path.join(CLIPS_DIR, f"{cid}.mp4")

        with RESCRUB_LOCK:
            ok, msg = render_clip_preview(src_path, new_t0, out_path, scale_max=640, fps=24, crf=26)
            if not ok:
                self._send_json(500, {"ok": False, "error": f"ffmpeg rescrub failed: {msg}"})
                return

        with DATA_LOCK:
            clips = read_json(CATALOG_PATH, [])
            clip = next((c for c in clips if c["id"] == cid), None)
            if not clip:
                self._send_json(404, {"ok": False, "error": f"Unknown clip id: {cid}"})
                return
            clip["t0"] = new_t0
            clip["rev"] = int(clip.get("rev", 1)) + 1
            new_rev = clip["rev"]
            atomic_write_json(CATALOG_PATH, clips)

            selections = read_json(SELECTIONS_PATH, {})
            cur = dict(selections.get(cid) or {})
            cur["t0"] = new_t0
            cur["updated_at"] = now_iso()
            selections[cid] = cur
            atomic_write_json(SELECTIONS_PATH, selections)

        self._send_json(200, {
            "ok": True,
            "id": cid,
            "t0": new_t0,
            "rev": new_rev,
            "preview_url": f"/clips/{cid}.mp4?v={new_rev}",
        })

    def _handle_clone(self):
        try:
            body = self._read_json_body()
        except Exception as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
            return

        src_id = str(body.get("id") or "").strip()
        if not src_id:
            self._send_json(400, {"ok": False, "error": "Missing clip id"})
            return

        with DATA_LOCK:
            clips = read_json(CATALOG_PATH, [])
            src_idx = next((i for i, c in enumerate(clips) if c["id"] == src_id), None)
            if src_idx is None:
                self._send_json(404, {"ok": False, "error": f"Unknown clip id: {src_id}"})
                return
            src_clip = clips[src_idx]
            src_path = src_clip["path"]
            src_dur = float(src_clip.get("src_dur", 0.0))
            cur_t0 = float(src_clip.get("t0", 0.0))

            max_num = 0
            for c in clips:
                m = re.match(r"C(\d+)$", c["id"])
                if m:
                    max_num = max(max_num, int(m.group(1)))
            new_id = f"C{max_num + 1:03d}"

        if not os.path.exists(src_path):
            self._send_json(400, {"ok": False, "error": f"Source drive file unavailable: {src_path}"})
            return

        if "t0" in body and body["t0"] is not None:
            target = float(body["t0"])
        elif "delta" in body and body["delta"] is not None:
            target = cur_t0 + float(body["delta"])
        else:
            target = cur_t0 + 5.0

        max_t0 = 0.0 if src_dur < 3.5 else max(0.0, src_dur - 3.2)
        new_t0 = round(max(0.0, min(max_t0, target)), 1)
        out_path = os.path.join(CLIPS_DIR, f"{new_id}.mp4")

        with RESCRUB_LOCK:
            ok, msg = render_clip_preview(src_path, new_t0, out_path, scale_max=640, fps=24, crf=26)
            if not ok:
                self._send_json(500, {"ok": False, "error": f"ffmpeg clone failed: {msg}"})
                return

        with DATA_LOCK:
            clips = read_json(CATALOG_PATH, [])
            src_idx = next((i for i, c in enumerate(clips) if c["id"] == src_id), len(clips) - 1)
            src_clip = clips[src_idx]
            new_clip = dict(src_clip)
            new_clip["id"] = new_id
            new_clip["t0"] = new_t0
            new_clip["preview_file"] = f"{new_id}.mp4"
            new_clip["rev"] = 1
            new_clip["desc"] = f"Grabbed from {src_id} @{new_t0:.1f}s — {src_clip.get('desc', '')}"
            clips.insert(src_idx + 1, new_clip)
            atomic_write_json(CATALOG_PATH, clips)

        self._send_json(200, {"ok": True, "clip": new_clip})

    def _handle_export(self):
        with DATA_LOCK:
            clips = read_json(CATALOG_PATH, [])
            selections = read_json(SELECTIONS_PATH, {})

            hero_list = []
            keep_list = []
            kill_list = []
            approved_by_cat = {}
            unreviewed = 0

            for c in clips:
                sel = selections.get(c["id"], {})
                status = sel.get("status", "unreviewed")
                if status not in VALID_STATUSES:
                    status = "unreviewed"

                merged = {
                    "id": c["id"],
                    "key": c["key"],
                    "filename": c["filename"],
                    "path": c["path"],
                    "category": c["category"],
                    "camera": c.get("camera", ""),
                    "desc": c["desc"],
                    "t0": sel.get("t0", c["t0"]),
                    "src_dur": c["src_dur"],
                    "is_vertical": c["is_vertical"],
                    "x_focus": sel.get("x_focus", c["x_focus"]),
                    "speed": sel.get("speed", c["speed"]),
                    "roles": sel.get("roles", []),
                    "note": sel.get("note", ""),
                    "in_v8": c.get("in_v8", False),
                }

                if status == "hero":
                    hero_list.append(merged)
                    approved_by_cat[c["category"]] = approved_by_cat.get(c["category"], 0) + 1
                elif status == "keep":
                    keep_list.append(merged)
                    approved_by_cat[c["category"]] = approved_by_cat.get(c["category"], 0) + 1
                elif status == "kill":
                    kill_list.append({
                        "id": c["id"],
                        "key": c["key"],
                        "filename": c["filename"],
                        "path": c["path"],
                        "t0": merged["t0"],
                        "note": merged["note"],
                    })
                else:
                    unreviewed += 1

            summary = {
                "total": len(clips),
                "hero": len(hero_list),
                "keep": len(keep_list),
                "kill": len(kill_list),
                "unreviewed": unreviewed,
                "approved_by_category": approved_by_cat,
            }
            payload = {
                "exported_at": now_iso(),
                "project": "Reel Studio — Approved Cuts",
                "summary": summary,
                "hero": hero_list,
                "keep": keep_list,
                "kill": kill_list,
            }
            atomic_write_json(EXPORT_PATH, payload)

        self._send_json(200, {
            "ok": True,
            "path": EXPORT_PATH,
            "summary": summary,
        })


def main():
    os.makedirs(BASE_DIR, exist_ok=True)
    os.makedirs(CLIPS_DIR, exist_ok=True)
    os.makedirs(RENDERS_DIR, exist_ok=True)
    server = ReuseThreadingHTTPServer((HOST, PORT), SelectorHandler)
    print(f"Shot Selector UI running at http://{HOST}:{PORT} (Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
