import os
"""FROK Server Wrapper.
Commercial Pro Edition.
Preserves program/ as 100% read-only.
Enables GPU hardware acceleration (AMD AMF / NVENC / QSV).
Guarantees 100% exact mathematical Decoy Audio injection on every patch.
Integrates TikTok Studio Chrome auto-uploader.
"""
import sys
import shutil
import json
import subprocess
from pathlib import Path
from urllib.parse import urlparse

BASE_DIR = Path(__file__).resolve().parent
PROGRAM_DIR = BASE_DIR.parent / "program"
WORKSPACE_DIR = BASE_DIR / "workspace"
UI_DIR = BASE_DIR / "ui"

# Prepend bundled tools/bin to PATH so FFmpeg & FFprobe are always found anywhere
tools_bin = BASE_DIR / "tools" / "bin"
if tools_bin.exists() and str(tools_bin) not in os.environ.get("PATH", ""):
    os.environ["PATH"] = str(tools_bin) + os.pathsep + os.environ.get("PATH", "")

WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)

if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

if str(PROGRAM_DIR) not in sys.path:
    sys.path.insert(0, str(PROGRAM_DIR))

import oqm.server as oqm_server
import oqm.export as oqm_export
import oqm.patches as oqm_patches
import oqm.verify as oqm_verify
from dataclasses import asdict
import frok_upscaler
import frok_cc
import frok_flow
import frok_shield
import frok_cloud_license

# Override UI_DIR to serve the FROK UI
oqm_server.UI_DIR = UI_DIR

# Monitor disk space and surface warnings in state
orig_state = oqm_server.App.state
def patched_state(self):
    st = orig_state(self)
    try:
        total, used, free = shutil.disk_usage(self.ws)
        st["free_disk_gb"] = round(free / (1024**3), 2)
        if st["free_disk_gb"] < 3.0:
            st["disk_warning"] = (
                f"تنبيه مساحة القرص: تتوفر فقط {st['free_disk_gb']} جيجابايت على القرص C:."
            )
        else:
            st["disk_warning"] = None
    except Exception:
        st["free_disk_gb"] = None
        st["disk_warning"] = None
        
    st["gpu_encoder"] = getattr(oqm_export, "_ACTIVE_GPU", "CPU")
    return st

oqm_server.App.state = patched_state

# =========================================================
# GPU Hardware Acceleration (AMD AMF, NVIDIA NVENC, Intel QSV)
# =========================================================
def setup_gpu_encoder():
    candidates = [
        ("h264_amf", ["-c:v", "h264_amf", "-quality", "quality", "-profile:v", "high", "-pix_fmt", "yuv420p"]),
        ("h264_nvenc", ["-c:v", "h264_nvenc", "-preset", "p5", "-profile:v", "high", "-pix_fmt", "yuv420p"]),
        ("h264_qsv", ["-c:v", "h264_qsv", "-preset", "veryfast", "-profile:v", "high", "-pix_fmt", "yuv420p"]),
    ]
    for name, args in candidates:
        try:
            cmd = ["ffmpeg", "-f", "lavfi", "-i", "color=c=blue:s=320x240:d=0.1", *args[:2], "-f", "null", "-"]
            res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
            if res.returncode == 0:
                print(f"[frok GPU] Hardware acceleration active: {name}")
                oqm_export._VARGS["h264"] = args
                oqm_export._ACTIVE_GPU = name
                return name
        except Exception:
            pass
    print("[frok] GPU not detected, falling back to CPU (faster preset)")
    oqm_export._VARGS["h264"] = ["-c:v", "libx264", "-preset", "faster", "-profile:v", "high", "-level:v", "4.2", "-pix_fmt", "yuv420p"]
    oqm_export._ACTIVE_GPU = "libx264 (CPU)"
    return "libx264"

setup_gpu_encoder()

# =========================================================
# Exact Mathematical Decoy Audio Guarantee ("بالملي")
# Output named: [name]_frok.mp4
# =========================================================
def frok_do_patch(self, p):
    src = self.src(p["input"])
    clean_stem = src.stem
    if clean_stem.endswith("_master"):
        clean_stem = clean_stem[:-7]
    
    out_name = p.get("output_name") or f"{clean_stem}_frok.mp4"
    out = self.unique_path(out_name)
    
    # Always include decoy-audio and faststart
    req_patches = set(p.get("patches", []))
    if not req_patches:
        req_patches = set(oqm_patches.PROFILES.get("reference", oqm_patches.PATCH_IDS))
    else:
        req_patches.add("decoy-audio")
        req_patches.add("faststart")
        
    opts = oqm_patches.PatchOptions(
        enabled=req_patches,
        inflate=int(p.get("inflate", 10)),
        dummy_size=int(p["dummy_size"]) if p.get("dummy_size") else None,
        encoder_tag=p.get("encoder_tag", "Lavf59.27.100"),
        trailing_bytes=int(p.get("trailing_bytes", 184_100)),
    )
    report = oqm_patches.patch_file(src, out, opts)
    checks = oqm_verify.verify(src, out)
    return {
        "output": self.rel(out),
        "applied": report.applied,
        "skipped": report.skipped,
        "notes": report.notes,
        "checks": [asdict(c) for c in checks],
        "ok": all(c.ok or c.warn for c in checks),
    }

oqm_server.App.do_patch = frok_do_patch

# =========================================================
# f0e/blur Motion Blur Algorithm Implementation
# =========================================================
oqm_server.App.ACTIONS.add("blur")

def frok_do_blur(self, p):
    import math
    src = self.src(p["input"])
    clean_stem = src.stem
    if clean_stem.endswith("_master"):
        clean_stem = clean_stem[:-7]
    out_name = p.get("output_name") or f"{clean_stem}_motionblur.mp4"
    out = self.unique_path(out_name)
    
    blur_amount = float(p.get("blur_amount", 1.0))
    weighting = p.get("weighting", "gaussian")
    interpolate = bool(p.get("interpolate", False))
    target_fps = int(p.get("target_fps", 60))
    
    # 1. Determine frame count based on blur_amount (like f0e/blur)
    n_frames = max(3, min(17, int(round(blur_amount * 4)) | 1))
    
    # 2. Compute weights according to weighting profile
    if weighting == "gaussian":
        sigma = n_frames / 3.0
        center = (n_frames - 1) / 2.0
        raw = [math.exp(-0.5 * ((i - center) / sigma) ** 2) for i in range(n_frames)]
        min_v = min(raw)
        weights = [max(1, int(round(v / min_v))) for v in raw]
    elif weighting == "pyramid":
        center = n_frames // 2
        weights = [i + 1 if i <= center else n_frames - i for i in range(n_frames)]
    elif weighting == "ascending":
        weights = [2 ** i for i in range(n_frames)]
    elif weighting == "descending":
        weights = [2 ** (n_frames - 1 - i) for i in range(n_frames)]
    else:  # equal
        weights = [1] * n_frames
        
    weights_str = " ".join(str(w) for w in weights)
    
    # 3. Build filter chain
    filters = []
    if interpolate:
        filters.append("minterpolate=fps=120:mi_mode=mci:mc_mode=aobmc:me_mode=bidir")
    filters.append(f"tmix=frames={n_frames}:weights='{weights_str}'")
    filters.append(f"fps={target_fps}")
    vf_chain = ",".join(filters)
    
    # 4. Hardware accelerated encoder selection
    gpu = getattr(oqm_export, "_ACTIVE_GPU", "libx264")
    if "amf" in str(gpu).lower():
        enc_args = ["-c:v", "h264_amf", "-quality", "quality", "-profile:v", "high", "-pix_fmt", "yuv420p"]
    elif "nvenc" in str(gpu).lower():
        enc_args = ["-c:v", "h264_nvenc", "-preset", "p5", "-profile:v", "high", "-pix_fmt", "yuv420p"]
    elif "qsv" in str(gpu).lower():
        enc_args = ["-c:v", "h264_qsv", "-preset", "veryfast", "-profile:v", "high", "-pix_fmt", "yuv420p"]
    else:
        enc_args = ["-c:v", "libx264", "-preset", "faster", "-crf", "17", "-pix_fmt", "yuv420p"]
        
    cmd = [
        "ffmpeg", "-y",
        "-i", str(src),
        "-vf", vf_chain,
        *enc_args,
        "-c:a", "copy",
        "-movflags", "+faststart",
        str(out)
    ]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if res.returncode != 0:
        # If interpolate failed or GPU filter error, fallback to clean tmix without interpolation
        if interpolate:
            fallback_vf = f"tmix=frames={n_frames}:weights='{weights_str}',fps={target_fps}"
            cmd2 = [
                "ffmpeg", "-y",
                "-i", str(src),
                "-vf", fallback_vf,
                *enc_args,
                "-c:a", "copy",
                "-movflags", "+faststart",
                str(out)
            ]
            res2 = subprocess.run(cmd2, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if res2.returncode != 0:
                raise RuntimeError(f"FFmpeg motion blur error: {res2.stderr.decode('utf-8', errors='ignore')[-300:]}")
        else:
            raise RuntimeError(f"FFmpeg motion blur error: {res.stderr.decode('utf-8', errors='ignore')[-300:]}")
            
    return {
        "output": self.rel(out),
        "frames": n_frames,
        "weights": weights_str,
        "weighting": weighting,
        "fps": target_fps,
        "file_size": out.stat().st_size
    }

oqm_server.App.do_blur = frok_do_blur


# =========================================================
# Helper: resolve uploaded filename to absolute path
# Checks workspace root first (where /api/upload saves),
# then workspace/input/ subfolder, then as absolute path.
# =========================================================
def _resolve_file(filename):
    """Return the first existing Path for *filename* that is inside WORKSPACE_DIR, or None.

    Security: the absolute-path fallback has been removed.  Accepting an
    arbitrary absolute path would let any caller read or process any file on
    the host (e.g. /etc/shadow, C:\\Windows\\System32\\...).  All files are
    expected to live inside the workspace.
    """
    if not filename:
        return None

    # Normalise: strip leading slashes/backslashes so Path("/../../etc") can't
    # escape the workspace.
    safe_name = Path(filename).name  # only the basename — never trust directory parts

    candidates = [
        WORKSPACE_DIR / safe_name,           # standard upload location
        WORKSPACE_DIR / "input" / safe_name, # legacy sub-dir
    ]
    for c in candidates:
        try:
            resolved = c.resolve()
            # Confirm the resolved path is still inside WORKSPACE_DIR
            resolved.relative_to(WORKSPACE_DIR)
            if resolved.exists():
                return resolved
        except (ValueError, Exception):
            pass
    return None
# =========================================================
# Commercial Extended POST Handlers
# =========================================================
orig_do_post = oqm_server.Handler.do_POST
def patched_do_post(self):
    if self.headers.get("X-OQM") != "1":
        return self._json({"error": "forbidden"}, 403)
        
    url = urlparse(self.path)

    if url.path == "/api/cloud-license/activate":
        try:
            body = self._body_json()
            key_code = (body.get("key") or "").strip()
            ok, msg, data = frok_cloud_license.activate(key_code)
            if not ok:
                return self._json({"error": msg}, 400)
            return self._json({"ok": True, "message": msg, **data})
        except Exception as e:
            return self._json({"error": str(e)}, 500)

    if url.path == "/api/cloud-license/logout":
        frok_cloud_license.clear_license()
        return self._json({"ok": True, "message": "تم تسجيل الخروج"})

    if url.path == "/api/clarity/start":
        try:
            body = self._body_json()
            filename = (body.get("fileName") or "").strip()
            mode = body.get("mode", "upscale_2x")
            if not filename:
                return self._json({"error": "يرجى تحديد ملف فيديو للمعالجة"}, 400)
            
            candidate = _resolve_file(filename)
            if candidate is None:
                return self._json({"error": f"ملف الفيديو غير موجود: {filename}"}, 404)
                
            params = body.get("params", None)
            task_id = frok_upscaler.start_clarity_task(str(candidate), mode=mode, params=params)
            return self._json({"ok": True, "taskId": task_id})
        except Exception as e:
            return self._json({"error": str(e)}, 500)

    if url.path == "/api/cc/start":
        try:
            body = self._body_json()
            filename = (body.get("fileName") or "").strip()
            preset_id = (body.get("presetId") or "tiktok_4k").strip()
            options = body.get("options", {})
            if not filename:
                return self._json({"error": "يرجى تحديد ملف فيديو لتطبيق السيسي"}, 400)

            candidate = _resolve_file(filename)
            if candidate is None:
                return self._json({"error": f"ملف الفيديو غير موجود: {filename}"}, 404)

            task_id = frok_cc.start_cc_task(str(candidate), preset_id=preset_id, options=options)
            return self._json({"ok": True, "taskId": task_id})
        except Exception as e:
            return self._json({"error": str(e)}, 500)

    if url.path == "/api/cc/preview-frame":
        try:
            body = self._body_json()
            filename  = (body.get("fileName") or "").strip()
            preset_id = (body.get("presetId") or "pro_sharp_clean").strip()
            options   = body.get("options", {})
            timestamp = float(body.get("timestamp", 1.0))
            if not filename:
                return self._json({"error": "يرجى تحديد ملف فيديو"}, 400)

            candidate = _resolve_file(filename)
            if candidate is None:
                return self._json({"error": "ملف الفيديو غير موجود"}, 404)

            urls = frok_cc.generate_user_frame_preview(
                str(candidate), preset_id=preset_id, options=options, timestamp=timestamp
            )
            if not urls:
                return self._json({"error": "فشل استخراج إطار المعاينة"}, 500)

            return self._json({"ok": True, **urls})
        except Exception as e:
            return self._json({"error": str(e)}, 500)
    if url.path == "/api/flow/start":
        try:
            body = self._body_json()
            filename = (body.get("fileName") or "").strip()
            preset_id = (body.get("presetId") or "fps60").strip()
            engine = (body.get("engine") or "fast").strip()
            if not filename:
                return self._json({"error": "يرجى تحديد ملف فيديو لمعالجة سلاسة الإطارات"}, 400)

            candidate = _resolve_file(filename)
            if candidate is None:
                return self._json({"error": f"ملف الفيديو غير موجود: {filename}"}, 404)

            task_id = frok_flow.start_flow_processing(str(candidate), preset_id=preset_id, engine=engine)
            return self._json({"ok": True, "taskId": task_id})
        except Exception as e:
            return self._json({"error": str(e)}, 500)

    if url.path == "/api/shield/start":
        try:
            body = self._body_json()
            filename = (body.get("fileName") or "").strip()
            preset_id = (body.get("presetId") or "full_stealth").strip()
            options = body.get("options", {})
            if not filename:
                return self._json({"error": "يرجى تحديد ملف فيديو لتطبيق درع الحماية"}, 400)

            candidate = _resolve_file(filename)
            if candidate is None:
                return self._json({"error": f"ملف الفيديو غير موجود: {filename}"}, 404)

            task_id = frok_shield.start_shield_task(str(candidate), preset_id=preset_id, options=options)
            return self._json({"ok": True, "taskId": task_id})
        except Exception as e:
            return self._json({"error": str(e)}, 500)

    if url.path == "/api/inspect-url":
        try:
            body = self._body_json()
            target_url = (body.get("url") or "").strip()
            if not target_url:
                return self._json({"error": "يرجى وضع رابط الفيديو"}, 400)
            
            import yt_dlp
            ydl_opts = {
                "quiet": True,
                "no_warnings": True,
                "skip_download": True,
                "socket_timeout": 15,
            }
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(target_url, download=False)
            
            width = info.get("width")
            height = info.get("height")
            fps = info.get("fps")
            vcodec = info.get("vcodec") or "h264"
            acodec = info.get("acodec") or "aac"
            duration = info.get("duration") or 0
            tbr = info.get("tbr") or info.get("vbr") or 0
            
            res_str = f"{width}x{height}" if width and height else "غير محدد"
            if width and height:
                max_dim = max(width, height)
                if max_dim >= 2160 or (width >= 3840 or height >= 3840):
                    quality_label = "4K Ultra HD"
                elif max_dim >= 1440 or (width >= 2560 or height >= 2560):
                    quality_label = "2K QHD (1440p)"
                elif max_dim >= 1080 or (width >= 1080 or height >= 1080):
                    quality_label = "1080p Full HD"
                elif max_dim >= 720:
                    quality_label = "720p HD"
                else:
                    quality_label = "SD (مضغوط بشدة)"
            else:
                quality_label = "غير معروف"
                
            is_high_fps = fps is not None and fps >= 55
            is_high_bitrate = tbr is not None and tbr >= 3000
            
            if is_high_fps and is_high_bitrate:
                verdict = "أعلى جودة كاملة · محمي بدون ضغط"
                verdict_color = "#10b981"
            elif is_high_fps:
                verdict = "معدل إطارات سلس 60fps · معدل بت متوازن"
                verdict_color = "#3b82f6"
            else:
                verdict = "مضغوط من تيك توك: تم خفض الإطارات إلى 30 FPS"
                verdict_color = "#ef4444"
                
            result = {
                "ok": True,
                "title": info.get("title") or "مقطع تيك توك",
                "uploader": info.get("uploader") or info.get("creator") or "@tiktok",
                "width": width,
                "height": height,
                "resolution": res_str,
                "quality_label": quality_label,
                "fps": round(fps) if fps else 30,
                "bitrate_kbps": round(tbr) if tbr else None,
                "vcodec": vcodec,
                "acodec": acodec,
                "duration": round(duration, 1),
                "thumbnail": info.get("thumbnail"),
                "verdict": verdict,
                "verdict_color": verdict_color,
            }
            return self._json(result)
        except Exception as e:
            err_msg = str(e)
            if "Unsupported URL" in err_msg:
                err_msg = "الرابط غير صالح، تأكد من نسخ رابط مقطع تيك توك صحيح"
            return self._json({"error": f"فشل فحص الرابط: {err_msg}"}, 400)

    if url.path == "/api/tiktok-upload":
        try:
            body = self._body_json()
            rel_file = body.get("path") or body.get("name")
            if not rel_file:
                return self._json({"error": "missing file path"}, 400)

            # Use the safe resolver — no absolute-path fallback
            full_path = _resolve_file(rel_file)
            if not full_path or not full_path.exists():
                return self._json({"error": f"file not found: {Path(rel_file).name}"}, 404)

            title = body.get("title", full_path.stem)
            # Allow the client to pick a specific browser (chrome / edge / auto)
            browser = (body.get("browser") or "auto").strip().lower()
            if browser not in ("chrome", "edge", "auto"):
                browser = "auto"

            uploader_script = str(BASE_DIR / "frok_tiktok_uploader.py")
            cmd = [sys.executable, uploader_script, str(full_path), str(title), browser]
            print(f"[frok uploader] Launching uploader (browser={browser}): {full_path}")
            if sys.platform == "win32":
                DETACHED = 0x00000008
                CREATE_NEW_GROUP = 0x00000200
                subprocess.Popen(cmd, creationflags=DETACHED | CREATE_NEW_GROUP, close_fds=True)
            else:
                subprocess.Popen(cmd)
            return self._json({"ok": True, "message": f"upload started (browser: {browser})"})
        except Exception as e:
            return self._json({"error": str(e)}, 500)

    return orig_do_post(self)

oqm_server.Handler.do_POST = patched_do_post

# =========================================================
# Static Asset Server & Extended GET Handlers
# =========================================================
import mimetypes
orig_do_get = oqm_server.Handler.do_GET
def patched_do_get(self):
    url = urlparse(self.path)

    if url.path == "/api/cloud-license/status":
        return self._json(frok_cloud_license.check_status())
    if url.path == "/api/app/update-check":
        return self._json(frok_cloud_license.check_for_updates())

    if url.path == "/api/clarity/status":
        from urllib.parse import parse_qs
        qs = parse_qs(url.query)
        task_id = qs.get("id", [None])[0]
        if not task_id or task_id not in frok_upscaler.ACTIVE_TASKS:
            return self._json({"status": "not_found", "error": "المهمة غير موجودة"}, 404)
        return self._json(frok_upscaler.ACTIVE_TASKS[task_id])

    if url.path == "/api/clarity/download":
        from urllib.parse import parse_qs
        qs = parse_qs(url.query)
        fname = qs.get("file", [None])[0]
        if not fname:
            return self._json({"error": "اسم الملف غير محدد"}, 400)
        target = frok_upscaler.EXPORT_DIR / Path(fname).name
        if not target.exists():
            return self._json({"error": "الملف المطلوب غير موجود"}, 404)
        
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Disposition", f'attachment; filename="{target.name}"')
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)
        return

    if url.path == "/api/cc/status":
        from urllib.parse import parse_qs
        qs = parse_qs(url.query)
        task_id = qs.get("id", [None])[0]
        if not task_id or task_id not in frok_cc.ACTIVE_CC_TASKS:
            return self._json({"status": "not_found", "error": "المهمة غير موجودة"}, 404)
        return self._json(frok_cc.ACTIVE_CC_TASKS[task_id])

    if url.path == "/api/cc/download":
        from urllib.parse import parse_qs
        qs = parse_qs(url.query)
        fname = qs.get("file", [None])[0]
        if not fname:
            return self._json({"error": "اسم الملف غير محدد"}, 400)
        target = frok_cc.CC_EXPORT_DIR / Path(fname).name
        if not target.exists():
            return self._json({"error": "الملف المطلوب غير موجود"}, 404)
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Disposition", f'attachment; filename="{target.name}"')
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)
        return

    if url.path == "/api/cc/user-frame":
        from urllib.parse import parse_qs
        qs = parse_qs(url.query)
        frame_type = qs.get("type", ["orig"])[0]
        # Sanitize: only allow alphanumeric + underscore to prevent path traversal
        import re as _re
        frame_type = _re.sub(r'[^a-zA-Z0-9_]', '', frame_type)
        if frame_type == "orig":
            target = WORKSPACE_DIR / "cc_user_orig.jpg"
        else:
            target = WORKSPACE_DIR / f"cc_user_{frame_type}.jpg"
        if not target.exists():
            return self._json({"error": "إطار المعاينة غير متوفر"}, 404)
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)
        return

    if url.path == "/api/cc/presets":
        return self._json({"ok": True, "presets": list(frok_cc.CC_PRESETS.values())})

    if url.path == "/api/flow/presets":
        return self._json({"ok": True, "presets": list(frok_flow.FLOW_PRESETS.values())})

    if url.path == "/api/flow/status":
        from urllib.parse import parse_qs
        qs = parse_qs(url.query)
        task_id = qs.get("id", [None])[0]
        if not task_id or task_id not in frok_flow.ACTIVE_FLOW_TASKS:
            return self._json({"status": "not_found", "error": "المهمة غير موجودة"}, 404)
        return self._json(frok_flow.ACTIVE_FLOW_TASKS[task_id])

    if url.path == "/api/flow/download":
        from urllib.parse import parse_qs
        qs = parse_qs(url.query)
        task_id = qs.get("id", [None])[0]
        fname = qs.get("file", [None])[0]
        target = None
        if task_id and task_id in frok_flow.ACTIVE_FLOW_TASKS:
            target = Path(frok_flow.ACTIVE_FLOW_TASKS[task_id].get("output_filepath") or "")
        elif fname:
            target = frok_flow.FLOW_EXPORT_DIR / Path(fname).name
        
        if not target or not target.exists():
            return self._json({"error": "الملف المطلوب غير موجود"}, 404)

        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Disposition", f'attachment; filename="{target.name}"')
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)
        return

    if url.path == "/api/shield/presets":
        return self._json({"ok": True, "presets": list(frok_shield.SHIELD_PRESETS.values())})

    if url.path == "/api/shield/status":
        from urllib.parse import parse_qs
        qs = parse_qs(url.query)
        task_id = qs.get("id", [None])[0]
        if not task_id or task_id not in frok_shield.ACTIVE_SHIELD_TASKS:
            return self._json({"status": "not_found", "error": "المهمة غير موجودة"}, 404)
        return self._json(frok_shield.ACTIVE_SHIELD_TASKS[task_id])

    if url.path == "/api/shield/download":
        from urllib.parse import parse_qs
        qs = parse_qs(url.query)
        task_id = qs.get("id", [None])[0]
        fname = qs.get("file", [None])[0]
        target = None
        if task_id and task_id in frok_shield.ACTIVE_SHIELD_TASKS:
            target = Path(frok_shield.ACTIVE_SHIELD_TASKS[task_id].get("output_filepath") or "")
        elif fname:
            target = frok_shield.SHIELD_EXPORT_DIR / Path(fname).name
        
        if not target or not target.exists():
            return self._json({"error": "الملف المطلوب غير موجود"}, 404)

        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Disposition", f'attachment; filename="{target.name}"')
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)
        return

    # Serve static UI assets (images, fonts, etc.) from UI_DIR
    static_exts = {'.jpg', '.jpeg', '.png', '.gif', '.svg', '.ico', '.webp', '.woff', '.woff2'}
    p = url.path.lstrip('/')
    if p and any(p.lower().endswith(ext) for ext in static_exts):
        target = UI_DIR / p
        if target.exists() and target.is_file():
            mime = mimetypes.guess_type(str(target))[0] or 'application/octet-stream'
            self._send(200, target.read_bytes(), mime)
            return
    return orig_do_get(self)

oqm_server.Handler.do_GET = patched_do_get

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    print(f"FROK Server starting on port {port}...")
    oqm_server.serve(str(WORKSPACE_DIR), port=port, open_browser=False)
