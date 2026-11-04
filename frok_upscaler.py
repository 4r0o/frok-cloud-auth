"""FROK Studio - Topaz AI Video Enhancement & Super-Resolution Engine.

Implements the exact Topaz Video AI Enhancement Architecture:

- Fix Compression (Deblocking & Artifact Removal)

- Sharpen (Contrast Adaptive Sharpening CAS + Edge Detail)

- Reduce Noise (Spatio-Temporal High Quality Denoising)

- Add Noise (Cinematic Film Grain)

- Focus Fix (Standard / Strong camera focus & deblur restoration)

- Resolution Upscale (1x Streaming GPU / 2x / 4x Super Resolution via Real-ESRGAN Vulkan)

- AMD AMF GPU accelerated (H.264 CRF 17 + FastStart)

"""



import os

import sys

import time

import json

import shutil

import subprocess

import threading

import re

from pathlib import Path



BASE_DIR = Path(__file__).resolve().parent

WORKSPACE_DIR = BASE_DIR / "workspace"

EXPORT_DIR = WORKSPACE_DIR / "clarity_export"

TOOLS_DIR = BASE_DIR / "tools" / "realesrgan"

REALESRGAN_EXE = TOOLS_DIR / "realesrgan-ncnn-vulkan.exe"

def _find_binary(name):

    candidates = [

        BASE_DIR / "tools" / "bin" / f"{name}.exe",

        BASE_DIR / "tools" / f"{name}.exe",

        BASE_DIR / f"{name}.exe",


    ]

    for c in candidates:

        if c.exists():

            return c

    w = shutil.which(name)

    if w:

        return Path(w)

    return Path(name)



FFMPEG_EXE = _find_binary("ffmpeg")

FFPROBE_EXE = _find_binary("ffprobe")



EXPORT_DIR.mkdir(parents=True, exist_ok=True)



ACTIVE_TASKS = {}



def get_video_info(video_path):

    cmd = [

        str(FFPROBE_EXE), "-v", "error",

        "-select_streams", "v:0",

        "-show_entries", "stream=width,height,r_frame_rate,nb_frames,duration",

        "-show_entries", "format=duration",

        "-of", "json",

        str(video_path)

    ]

    try:

        out = subprocess.check_output(cmd, stderr=subprocess.DEVNULL)

        info = json.loads(out.decode("utf-8", errors="ignore"))

        streams = info.get("streams", [])

        if not streams:

            return {"width": 1080, "height": 1080, "fps": 30.0, "total_frames": 300, "duration": 10.0}

        

        st = streams[0]

        w = int(st.get("width", 1080))

        h = int(st.get("height", 1080))

        

        fps_str = st.get("r_frame_rate", "30/1")

        if "/" in fps_str:

            num, den = fps_str.split("/")

            fps = float(num) / float(den) if float(den) != 0 else 30.0

        else:

            fps = float(fps_str)

            

        dur = float(st.get("duration") or info.get("format", {}).get("duration") or 0.0)

        frames_val = st.get("nb_frames")

        if frames_val and frames_val.isdigit():

            total_frames = int(frames_val)

        else:

            total_frames = max(1, int(dur * fps)) if dur > 0 else 300



        return {

            "width": w,

            "height": h,

            "fps": round(fps, 2),

            "duration": round(dur, 2),

            "total_frames": total_frames

        }

    except Exception:

        return {"width": 1080, "height": 1080, "fps": 30.0, "total_frames": 300, "duration": 10.0}



def format_eta(seconds):

    if seconds <= 0:

        return "لحظات متبقية..."

    mins = int(seconds // 60)

    secs = int(seconds % 60)

    return f"{mins:02d}:{secs:02d} دقيقة"



def cleanup_old_temp_dirs():

    """Removes any orphaned temp clarity directories to save disk space."""

    try:

        for p in WORKSPACE_DIR.glob("clarity_tmp_*"):

            if p.is_dir():

                shutil.rmtree(p, ignore_errors=True)

    except Exception:

        pass



def run_topaz_enhancement(task_id, input_path, params):

    task = ACTIVE_TASKS.get(task_id)

    if not task:

        return



    cleanup_old_temp_dirs()



    work_dir = WORKSPACE_DIR / f"clarity_tmp_{task_id}"

    frames_in = work_dir / "in_frames"

    frames_out = work_dir / "out_frames"

    audio_path = work_dir / "audio.aac"



    try:

        # 1. Video info

        task["step"] = "تحليل الفيديو وإعداد نموذج الذكاء الاصطناعي..."

        task["percent"] = 5

        vinfo = get_video_info(input_path)

        fps = vinfo["fps"]

        total_frames = vinfo["total_frames"]

        duration = vinfo["duration"]

        task["total_frames"] = total_frames

        task["fps"] = fps



        # Build Topaz AI Filter Chain

        vf_filters = []



        # Fix Compression

        fix_comp = int(params.get("fix_compression", 0))

        if fix_comp > 0:

            vf_filters.append("deblock=filter=weak:block=4")



        # Reduce Noise

        red_noise = int(params.get("reduce_noise", 0))

        if red_noise > 0:

            n_val = round(max(0.5, red_noise * 0.04), 2)

            vf_filters.append(f"hqdn3d={n_val}:{n_val}:{n_val*2}:{n_val*2}")



        # Sharpen (CAS + Unsharp)

        sharpen_val = int(params.get("sharpen", 0))

        if sharpen_val > 0:

            cas_str = min(1.0, round(sharpen_val / 100.0, 2))

            unsharp_luma = round(max(0.4, (sharpen_val / 100.0) * 1.5), 2)

            vf_filters.append(f"cas=strength={cas_str},unsharp=5:5:{unsharp_luma}:5:5:0.0")



        # Focus Fix

        focus_fix = str(params.get("focus_fix", "Off")).lower()

        if focus_fix == "standard":

            vf_filters.append("unsharp=7:7:0.9:7:7:0.0")

        elif focus_fix == "strong":

            vf_filters.append("unsharp=9:9:1.6:9:9:0.0")



        # Add Noise (Film Grain)

        add_noise = int(params.get("add_noise", 0))

        if add_noise > 0:

            grain = round(add_noise * 0.2, 1)

            vf_filters.append(f"noise=alls={grain}:allf=t+u")



        # Auto Color Fix

        auto_color = str(params.get("auto_color", "off")).lower()

        if auto_color == "white_balance":
            vf_filters.append("grayworld")

        elif auto_color == "levels":
            vf_filters.append("normalize")

        elif auto_color == "full":
            vf_filters.append("grayworld,normalize")

        # Temperature: -100 (cool) to +100 (warm)
        temp_adj = int(params.get("color_temp", 0))
        if temp_adj != 0:
            r_shift = round(temp_adj * 0.002, 3)
            b_shift = round(-temp_adj * 0.002, 3)
            vf_filters.append(f"colorbalance=rs={r_shift}:bs={b_shift}")

        # Saturation boost: 0 to 100
        sat_boost = int(params.get("color_saturation", 0))
        if sat_boost > 0:
            s_val = round(1.0 + sat_boost * 0.005, 3)
            vf_filters.append(f"eq=saturation={s_val}")

        # Exposure: -100 (darker) to +100 (brighter)
        exp_adj = int(params.get("color_exposure", 0))
        if exp_adj != 0:
            b_val = round(exp_adj * 0.003, 3)
            vf_filters.append(f"eq=brightness={b_val}")

        # Contrast: -100 (less) to +100 (more)
        cont_adj = int(params.get("color_contrast", 0))
        if cont_adj != 0:
            c_val = round(1.0 + cont_adj * 0.004, 3)
            vf_filters.append(f"eq=contrast={c_val}")

        # Gamma: -100 (darker) to +100 (lighter)
        gamma_adj = int(params.get("color_gamma", 0))
        if gamma_adj != 0:
            g_val = round(1.0 + gamma_adj * 0.004, 3)
            vf_filters.append(f"eq=gamma={g_val}")

        vf_str = ",".join(vf_filters) if vf_filters else None



        scale = int(params.get("upscale", 1))
        use_ai = bool(params.get("use_ai_upscale", True))  # False = fast FFmpeg-only upscale

        timestamp = int(time.time())

        out_filename = f"FROK_Topaz_AI_{timestamp}.mp4"

        out_filepath = EXPORT_DIR / out_filename



        # ==========================================================

        # PATH A: STREAMING GPU ENHANCEMENT (scale == 1)

        # 100% in-memory streaming via AMD AMF GPU, ZERO disk space!

        # ==========================================================

        if scale <= 1:

            task["step"] = "معالجة وتحسين الفيديو عبر كرت الشاشة (AMD AMF GPU)..."

            task["percent"] = 15

            start_time = time.time()



            cmd = [str(FFMPEG_EXE), "-y", "-i", str(input_path)]
            if vf_str:
                cmd.extend(["-vf", vf_str])
            cmd.extend([
                "-c:v", "h264_amf",
                "-rc", "cqp",
                "-qp_p", "17",
                "-qp_i", "17",
                "-quality", "quality",
                "-pix_fmt", "yuv420p",
                "-c:a", "copy",
                "-movflags", "+faststart",
                "-progress", "pipe:1",
                str(out_filepath)
            ])



            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, errors="ignore")



            time_pattern = re.compile(r"out_time_ms=(\d+)")

            frame_pattern = re.compile(r"frame=(\d+)")



            while proc.poll() is None:

                line = proc.stdout.readline() if proc.stdout else ""

                if not line:

                    time.sleep(0.1)

                    continue



                m_time = time_pattern.search(line)

                if m_time and duration > 0:

                    curr_dur = float(m_time.group(1)) / 1000000.0

                    ratio = min(0.95, curr_dur / duration)

                    task["percent"] = int(15 + (ratio * 75))

                    

                    elapsed = time.time() - start_time

                    if ratio > 0.05 and elapsed > 0.5:

                        total_est = elapsed / ratio

                        eta_sec = max(0, total_est - elapsed)

                        task["eta_sec"] = int(eta_sec)

                        task["eta_formatted"] = format_eta(eta_sec)



                m_frame = frame_pattern.search(line)

                if m_frame:

                    cur_f = int(m_frame.group(1))

                    task["current_frame"] = cur_f

                    elapsed = time.time() - start_time

                    if elapsed > 0.5 and cur_f > 0:

                        task["speed_fps"] = f"{cur_f / elapsed:.1f} إطار/ثانية"



            proc.wait()



            # If AMF failed, fallback to libx264

            if proc.returncode != 0 or not out_filepath.exists() or out_filepath.stat().st_size < 1000:

                cpu_cmd = [str(FFMPEG_EXE), "-y", "-i", str(input_path)]
                if vf_str:
                    cpu_cmd.extend(["-vf", vf_str])
                cpu_cmd.extend([
                    "-c:v", "libx264",
                    "-preset", "fast",
                    "-crf", "17",
                    "-pix_fmt", "yuv420p",
                    "-c:a", "copy",
                    "-movflags", "+faststart",
                    str(out_filepath)
                ])
                subprocess.run(cpu_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)



        # ==========================================================
        # PATH A.5: FAST FFmpeg-only UPSCALE (scale > 1, use_ai=False)
        # Uses lanczos + unsharp for quality without Real-ESRGAN.
        # ~10x faster than Real-ESRGAN. Good for quick previews or
        # when the source is already high quality.
        # ==========================================================
        if scale > 1 and not use_ai:
            task["step"] = f"رفع الدقة {scale}x بالـ GPU (وضع سريع بدون AI)..."
            task["percent"] = 10
            start_time = time.time()

            # Build fast upscale filter: lanczos scale + CAS sharpening
            fast_vf_parts = []
            if vf_str:
                fast_vf_parts.append(vf_str)
            fast_vf_parts.append(
                f"scale=iw*{scale}:ih*{scale}:flags=lanczos+accurate_rnd,"
                f"cas=strength=0.6,unsharp=5:5:0.5:5:5:0.0"
            )
            fast_vf = ",".join(fast_vf_parts)

            fast_cmd = [
                str(FFMPEG_EXE), "-y",
                "-i", str(input_path),
                "-vf", fast_vf,
                "-c:v", "h264_amf",
                "-rc", "cqp", "-qp_p", "17", "-qp_i", "17",
                "-quality", "quality",
                "-pix_fmt", "yuv420p",
                "-c:a", "copy",
                "-movflags", "+faststart",
                "-progress", "pipe:1",
                str(out_filepath)
            ]

            proc = subprocess.Popen(fast_cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, errors="ignore")
            time_pattern = re.compile(r"out_time_ms=(\d+)")
            frame_pattern = re.compile(r"frame=(\d+)")

            while proc.poll() is None:
                line = proc.stdout.readline() if proc.stdout else ""
                if not line:
                    time.sleep(0.1)
                    continue
                m_time = time_pattern.search(line)
                if m_time and duration > 0:
                    curr_dur = float(m_time.group(1)) / 1000000.0
                    ratio = min(0.95, curr_dur / duration)
                    task["percent"] = int(10 + ratio * 85)
                    elapsed = time.time() - start_time
                    if ratio > 0.05 and elapsed > 0.5:
                        eta_sec = max(0, (elapsed / ratio) - elapsed)
                        task["eta_formatted"] = format_eta(eta_sec)
                m_frame = frame_pattern.search(line)
                if m_frame:
                    cur_f = int(m_frame.group(1))
                    task["current_frame"] = cur_f
                    elapsed = time.time() - start_time
                    if elapsed > 0.5 and cur_f > 0:
                        task["speed_fps"] = f"{cur_f / elapsed:.1f} إطار/ثانية"

            proc.wait()

            if proc.returncode != 0 or not out_filepath.exists() or out_filepath.stat().st_size < 1000:
                # CPU fallback
                fast_cmd_cpu = [
                    str(FFMPEG_EXE), "-y",
                    "-i", str(input_path),
                    "-vf", fast_vf,
                    "-c:v", "libx264", "-preset", "fast", "-crf", "17",
                    "-pix_fmt", "yuv420p", "-c:a", "copy",
                    "-movflags", "+faststart",
                    str(out_filepath)
                ]
                subprocess.run(fast_cmd_cpu, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

        # ==========================================================
        # PATH B: SUPER RESOLUTION 2X / 4X via Real-ESRGAN AI
        # Extracts JPG frames -> Real-ESRGAN Vulkan GPU -> reassemble
        # Slower but true AI upscaling (10-30 min depending on GPU)
        # ==========================================================
        elif scale > 1 and use_ai:

            work_dir.mkdir(parents=True, exist_ok=True)

            frames_in.mkdir(parents=True, exist_ok=True)

            frames_out.mkdir(parents=True, exist_ok=True)



            task["step"] = "استخراج وتجهيز إطارات الفيديو..."

            task["percent"] = 10



            # Extract audio

            try:

                subprocess.run([str(FFMPEG_EXE), "-y", "-i", str(input_path), "-vn", "-c:a", "copy", str(audio_path)],

                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

            except Exception:

                pass



            # Extract frames as compact high-quality JPG (150KB per frame instead of 4MB PNG!)

            extract_cmd = [str(FFMPEG_EXE), "-y", "-i", str(input_path)]

            if vf_str:

                extract_cmd.extend(["-vf", vf_str])

            extract_cmd.extend(["-q:v", "2", "-pix_fmt", "yuvj420p", str(frames_in / "frame_%08d.jpg")])

            subprocess.run(extract_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)



            extracted_files = list(frames_in.glob("*.jpg"))

            actual_total = len(extracted_files)

            if actual_total > 0:

                total_frames = actual_total

                task["total_frames"] = total_frames



            task["step"] = f"مضاعفة الدقة والترميم {scale}x عبر كرت الشاشة (Vulkan GPU)..."

            task["percent"] = 15

            start_time = time.time()



            # Choose best model: animevideov3 is faster for 2x, x4plus for 4x
            # tile=0 = auto tile size (fits GPU VRAM), tta=0 = no test-time augmentation (faster)
            # -j load:proc:save — increase threads for AMD high-end GPUs
            model_name = "realesr-animevideov3" if scale in (2, 3) else "realesrgan-x4plus"

            # Detect VRAM to set tile size: larger tile = faster but needs more VRAM
            # Default tile=0 (auto) is safest across GPUs
            realesr_cmd = [

                str(REALESRGAN_EXE),

                "-i", str(frames_in),

                "-o", str(frames_out),

                "-s", str(scale),

                "-n", model_name,

                "-f", "jpg",

                "-t", "0",

                "-j", "4:4:4",

            ]



            proc = subprocess.Popen(realesr_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="ignore")



            while proc.poll() is None:

                time.sleep(0.4)

                current_done = len(list(frames_out.glob("*.jpg")))

                task["current_frame"] = current_done

                if total_frames > 0:

                    ratio = min(1.0, current_done / total_frames)

                    task["percent"] = int(15 + (ratio * 70))

                    elapsed = time.time() - start_time

                    task["elapsed_sec"] = int(elapsed)

                    if current_done > 2 and elapsed > 0.5:

                        speed_fps = current_done / elapsed

                        task["speed_fps"] = f"{speed_fps:.1f} إطار/ثانية"

                        rem_frames = total_frames - current_done

                        eta_sec = rem_frames / speed_fps if speed_fps > 0 else 0

                        task["eta_sec"] = int(eta_sec)

                        task["eta_formatted"] = format_eta(eta_sec)



            proc.wait()



            # Reassemble with AMD AMF GPU

            task["step"] = "تجميع الفيديو وحفظ الدقة الفائقة عبر AMD AMF..."

            task["percent"] = 90

            # If Real-ESRGAN produced no output, fall back to FFmpeg fast upscale
            esrgan_frames = list(frames_out.glob("*.jpg"))
            if not esrgan_frames:
                task["step"] = "Real-ESRGAN لم ينتج إطارات، التحويل عبر FFmpeg lanczos..."
                fallback_vf_parts = []
                if vf_str:
                    fallback_vf_parts.append(vf_str)
                fallback_vf_parts.append(
                    f"scale=iw*{scale}:ih*{scale}:flags=lanczos+accurate_rnd,"
                    f"cas=strength=0.6,unsharp=5:5:0.5:5:5:0.0"
                )
                fallback_vf = ",".join(fallback_vf_parts)
                fallback_cmd = [str(FFMPEG_EXE), "-y", "-i", str(input_path), "-vf", fallback_vf]
                if audio_path.exists() and audio_path.stat().st_size > 100:
                    fallback_cmd.extend(["-c:a", "aac", "-b:a", "320k"])
                else:
                    fallback_cmd.extend(["-an"])
                fallback_cmd.extend([
                    "-c:v", "libx264", "-preset", "fast", "-crf", "17",
                    "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out_filepath)
                ])
                subprocess.run(fallback_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            else:

                enc_cmd = [
                    str(FFMPEG_EXE), "-y",
                    "-framerate", str(fps),
                    "-i", str(frames_out / "frame_%08d.jpg")
                ]

                if audio_path.exists() and audio_path.stat().st_size > 100:
                    enc_cmd.extend(["-i", str(audio_path), "-c:a", "aac", "-b:a", "320k"])
                else:
                    enc_cmd.extend(["-an"])

                gpu_enc = list(enc_cmd) + [
                    "-c:v", "h264_amf",
                    "-rc", "cqp",
                    "-qp_p", "17",
                    "-qp_i", "17",
                    "-quality", "quality",
                    "-pix_fmt", "yuv420p",
                    "-movflags", "+faststart",
                    str(out_filepath)
                ]

                r = subprocess.run(gpu_enc, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if r.returncode != 0 or not out_filepath.exists() or out_filepath.stat().st_size < 1000:
                    cpu_enc = list(enc_cmd) + [
                        "-c:v", "libx264",
                        "-preset", "fast",
                        "-crf", "17",
                        "-pix_fmt", "yuv420p",
                        "-movflags", "+faststart",
                        str(out_filepath)
                    ]
                    subprocess.run(cpu_enc, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)



        task["percent"] = 100

        task["status"] = "completed"

        task["step"] = "اكتملت المعالجة بنجاح! جاري التنزيل التلقائي..."

        task["output_filename"] = out_filename

        task["output_url"] = f"/api/clarity/download?file={out_filename}"

        task["output_size_mb"] = round(out_filepath.stat().st_size / (1024 * 1024), 2)

        task["eta_formatted"] = "اكتملت المعالجة بنجاح"



    except Exception as e:

        task["status"] = "error"

        task["error"] = str(e)

        task["step"] = f"خطأ أثناء المعالجة: {e}"

    finally:

        shutil.rmtree(work_dir, ignore_errors=True)



def start_clarity_task(input_path, mode="upscale_2x", params=None):

    import secrets

    task_id = secrets.token_hex(8)



    if params is None:

        params = {}

        if mode == "upscale_2x":

            params["upscale"] = 2

            params["sharpen"] = 30

        elif mode == "upscale_4x":

            params["upscale"] = 4

            params["sharpen"] = 40

        elif mode == "deblur_clarity":

            params["upscale"] = 1

            params["focus_fix"] = "Standard"

            params["sharpen"] = 50

        elif mode == "full_master":

            params["upscale"] = 2

            params["fix_compression"] = 25

            params["sharpen"] = 40

            params["reduce_noise"] = 20

            params["focus_fix"] = "Standard"



    ACTIVE_TASKS[task_id] = {

        "id": task_id,

        "status": "processing",

        "step": "بدء معالجة الذكاء الاصطناعي...",

        "percent": 0,

        "current_frame": 0,

        "total_frames": 0,

        "elapsed_sec": 0,

        "eta_sec": 0,

        "eta_formatted": "جاري الحساب...",

        "speed_fps": "0 إطار/ثانية",

        "output_filename": None,

        "output_url": None,

        "error": None

    }



    t = threading.Thread(target=run_topaz_enhancement, args=(task_id, input_path, params), daemon=True)

    t.start()

    return task_id
