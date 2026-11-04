"""



FROK Studio — Color Correction (CC) Engine for TikTok Creators



Provides 16+ popular TikTok / Alight Motion / Hollywood Color Grading Presets



Powered by FFmpeg AMF GPU streaming (zero disk consumption, high performance)



"""







import os



import sys



import time



import uuid



import re



import shutil



import subprocess



import threading



from pathlib import Path







# Workspace & Export Paths



BASE_DIR = Path(__file__).resolve().parent



WORKSPACE_DIR = BASE_DIR / "workspace"



CC_EXPORT_DIR = WORKSPACE_DIR / "cc_export"



CC_EXPORT_DIR.mkdir(parents=True, exist_ok=True)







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







ACTIVE_CC_TASKS = {}







# ═══════════════════════════════════════════════════════════════

# PROFESSIONAL COLOR CORRECTION PRESETS

# Real CC — not filters. Based on professional color grading techniques.

# ═══════════════════════════════════════════════════════════════

CC_PRESETS = {



    # ─── سيسيات احترافية (Professional CC) ───────────────────────



    "pro_sharp_clean": {

        "id": "pro_sharp_clean",

        "name": "كريستال برو",

        "tag": "نقاء احترافي",

        "category": "professional",

        "desc": "سيسي احترافي — نقاء عالي + تباين متوازن + حواف حادة + ألوان طبيعية مشبعة بدون مبالغة.",

        "colors": ["#fe2c55", "#25f4ee", "#ffffff"],

        "filter": "curves=all=0/0 0.15/0.2 0.5/0.55 0.85/0.82 1/1,eq=contrast=1.18:brightness=0.01:saturation=1.2:gamma=1.0,colorbalance=rs=0.01:gs=0.0:bs=-0.01:rm=0.01:gm=0.0:bm=-0.01:rh=0.02:gh=0.0:bh=-0.02,cas=strength=0.65,unsharp=5:5:0.6:5:5:0.0"

    },



    "pro_warm_cinematic": {

        "id": "pro_warm_cinematic",

        "name": "سينما وارم",

        "tag": "دفء سينمائي",

        "category": "professional",

        "desc": "تدرين لوني سينمائي دافئ — بشرة طبيعية مع إبراز الإضاءة الذهبية وظلال دافئة متوازنة.",

        "colors": ["#e8a87c", "#c38d9e", "#41b3a3"],

        "filter": "curves=all=0/0 0.1/0.16 0.5/0.52 0.9/0.88 1/1,curves=r=0/0 0.5/0.54 1/1.02:curves=b=0/0.01 0.5/0.48 1/0.95,colorbalance=rs=0.03:gs=0.01:bs=-0.05:rm=0.05:gm=0.02:bm=-0.03:rh=0.06:gh=0.03:bh=-0.04,eq=contrast=1.16:saturation=1.18:brightness=0.015,cas=strength=0.5"

    },



    "pro_cool_clean": {

        "id": "pro_cool_clean",

        "name": "كول كلين",

        "tag": "برودة نقية",

        "category": "professional",

        "desc": "سيسي بارد نظيف — يزيل الصفار ويعطي مظهر احترافي بارد مناسب للبثوث والمحتوى التقني.",

        "colors": ["#a8d8ea", "#aa96da", "#fcbad3"],

        "filter": "curves=all=0/0 0.12/0.18 0.5/0.53 0.88/0.85 1/1,curves=b=0/0 0.5/0.52 1/1.03:curves=r=0/0 0.5/0.48 1/0.97,colorbalance=rs=-0.04:gs=0.0:bs=0.04:rm=-0.02:gm=0.0:bm=0.03:rh=-0.03:gh=0.0:bh=0.05,eq=contrast=1.2:saturation=1.14,cas=strength=0.55"

    },



    "pro_neutral_balanced": {

        "id": "pro_neutral_balanced",

        "name": "نيوترال بلنس",

        "tag": "توازن محايد",

        "category": "professional",

        "desc": "سيسي محايد متوازن — يحافظ على الألوان الأصلية ويحسّن التباين والنقاء فقط بدون تلوين إضافي.",

        "colors": ["#8895a3", "#b0bec5", "#eceff1"],

        "filter": "curves=all=0/0 0.1/0.14 0.5/0.52 0.9/0.88 1/1,eq=contrast=1.12:saturation=1.08:brightness=0.01:gamma=1.0,cas=strength=0.5,unsharp=5:5:0.45:5:5:0.0"

    },



    # ─── إصلاح الألوان (Color Fix) ─────────────────────────────



    "fix_white_balance": {

        "id": "fix_white_balance",

        "name": "إصلاح توازن الأبيض",

        "tag": "إصلاح لوني",

        "category": "fix",

        "desc": "يصحح توازن الأبيض تلقائياً — يزيل الصفار أو الزرقة الزائدة ويوازن درجة حرارة اللون.",

        "colors": ["#fff8e7", "#cfefff", "#ffffff"],

        "filter": "grayworld,colorbalance=rs=-0.02:gs=0.0:bs=0.02:rm=-0.01:gm=0.0:bm=0.01,eq=contrast=1.1:saturation=1.08,cas=strength=0.4"

    },



    "fix_exposure": {

        "id": "fix_exposure",

        "name": "إصلاح التعريض",

        "tag": "إصلاح لوني",

        "category": "fix",

        "desc": "يصحح الفيديوهات الغامقة جداً أو الفاتحة جداً — يوازن الإضاءة ويستعيد التفاصيل في الظلال والإضاءات.",

        "colors": ["#2d2d2d", "#808080", "#f5f5f5"],

        "filter": "normalize,eq=contrast=1.14:saturation=1.1,cas=strength=0.45"

    },



    "fix_faded_washout": {

        "id": "fix_faded_washout",

        "name": "إصلاح الألوان الباهتة",

        "tag": "إصلاح لوني",

        "category": "fix",

        "desc": "يصلح الفيديوهات الباهتة والغسيلة — يعيد التباين والحدة والتشبع اللوني للحياة.",

        "colors": ["#c0a880", "#80a0c0", "#404040"],

        "filter": "curves=all=0.05/0 0.25/0.22 0.5/0.5 0.75/0.78 0.95/1,eq=contrast=1.3:saturation=1.25:brightness=-0.01,cas=strength=0.6,unsharp=5:5:0.5:5:5:0.0"

    },



    "fix_low_light": {

        "id": "fix_low_light",

        "name": "إصلاح الإضاءة الضعيفة",

        "tag": "إصلاح لوني",

        "category": "fix",

        "desc": "يفتح الفيديوهات المظلمة — يرفع الإضاءة في الظلال بدون حرق الإضاءات ويقلل التشويش.",

        "colors": ["#1a1a2e", "#16213e", "#e94560"],

        "filter": "curves=all=0/0.02 0.2/0.18 0.5/0.52 0.85/0.85 1/1,eq=brightness=0.06:contrast=1.15:saturation=1.12,gamma_r=0.95:gamma_g=1.0:gamma_b=1.05,hqdn3d=1.5:1.5:3:3,cas=strength=0.55"

    },



    # ─── تدرينات لونية (Color Grading) ──────────────────────────



    "grade_teal_orange": {

        "id": "grade_teal_orange",

        "name": "تيل أورانج برو",

        "tag": "تدرين سينمائي",

        "category": "grade",

        "desc": "تدرين سينمائي احترافي — ظلال تركوازية مع إضاءات برتقالية وبشرة طبيعية محمية. درجة لونية بلوكباستر.",

        "colors": ["#00897b", "#ff6f00", "#263238"],

        "filter": "curves=all=0/0 0.12/0.16 0.5/0.53 0.88/0.86 1/1,curves=r=0/0 0.3/0.32 0.7/0.72 1/1:curves=b=0/0.02 0.3/0.34 0.7/0.68 1/0.96,colorbalance=rs=-0.06:gs=0.01:bs=0.08:rm=0.04:gm=0.0:bm=-0.04:rh=0.08:gh=0.02:bh=-0.06,eq=contrast=1.2:saturation=1.2,cas=strength=0.5"

    },



    "grade_golden_hour": {

        "id": "grade_golden_hour",

        "name": "قولدن آور برو",

        "tag": "تدرين سينمائي",

        "category": "grade",

        "desc": "تدرين ساعة ذهبية احترافي — إضاءة دافئة ناعمة تبرز البشرة وتعطي إحساس الغروب بدون مبالغة.",

        "colors": ["#ff9966", "#ff5e62", "#fec89f"],

        "filter": "curves=all=0/0 0.1/0.14 0.5/0.52 0.85/0.85 1/1,curves=r=0/0 0.5/0.54 1/1.04:curves=g=0/0 0.5/0.51 1/1.0:curves=b=0/0.01 0.5/0.46 1/0.92,colorbalance=rs=0.04:gs=0.02:bs=-0.06:rm=0.06:gm=0.03:bm=-0.05:rh=0.08:gh=0.04:bh=-0.08,eq=contrast=1.14:saturation=1.22:brightness=0.015,cas=strength=0.4"

    },



    "grade_moody_film": {

        "id": "grade_moody_film",

        "name": "مودي فيلم",

        "tag": "تدرين سينمائي",

        "category": "grade",

        "desc": "طابع سينمائي غامق — ظلال عميقة وألوان باردة مع إحتفاظ بتفاصيل البشرة. مناسب للقطات الفخمة.",

        "colors": ["#1a1a2e", "#16213e", "#e94560"],

        "filter": "curves=all=0/0 0.15/0.18 0.5/0.5 0.85/0.82 1/1,curves=r=0/0 0.5/0.49 1/1:curves=b=0/0 0.5/0.52 1/1.02,colorbalance=rs=-0.04:gs=-0.02:bs=0.06:rm=-0.02:gm=-0.01:bm=0.04:rh=-0.03:gh=0.0:bh=0.03,eq=contrast=1.3:saturation=0.88:brightness=-0.02,cas=strength=0.55"

    },



    "grade_blooming": {

        "id": "grade_blooming",

        "name": "بلوم سفت",

        "tag": "تدرين سينمائي",

        "category": "grade",

        "desc": "تدرين لوني ناعم ومشرق — ألوان باستيل دافئة مع إضاءة حالمة تمنح إحساس أحلامي.",

        "colors": ["#ffdde1", "#ee9ca7", "#a18cd1"],

        "filter": "curves=all=0/0.03 0.2/0.24 0.5/0.55 0.8/0.8 1/0.97,curves=r=0/0 0.5/0.52 1/1.02:curves=b=0/0.01 0.5/0.51 1/1.0,colorbalance=rs=0.03:gs=0.01:bs=0.02:rh=0.04:gh=0.02:bh=0.01,eq=contrast=1.08:saturation=1.15:brightness=0.025,cas=strength=0.35"

    },



    "grade_vintage_film": {

        "id": "grade_vintage_film",

        "name": "فينتاج فيلم",

        "tag": "تدرين سينمائي",

        "category": "grade",

        "desc": "محاكاة فيلم سينمائي قديم — دفء كوداك مع تباين ناعم وحبيبات خفيفة تعطي طابع نوستالجي.",

        "colors": ["#d4a373", "#e9c46a", "#a98467"],

        "filter": "curves=all=0/0.02 0.15/0.18 0.5/0.52 0.85/0.84 1/0.98,curves=r=0/0 0.5/0.53 1/1.03:curves=b=0/0.02 0.5/0.47 1/0.93,colorbalance=rs=0.03:gs=0.01:bs=-0.03:rm=0.04:gm=0.01:bm=-0.03:rh=0.05:gh=0.02:bh=-0.04,eq=contrast=1.12:saturation=1.12,noise=alls=4:allf=t+u,cas=strength=0.35"

    },



    # ─── تيك توك (TikTok Optimized) ─────────────────────────────



    "tiktok_pop": {

        "id": "tiktok_pop",

        "name": "تيك توك بوب",

        "tag": "تيك توك",

        "category": "tiktok",

        "desc": "سيسي مخصص لتيك توك — ألوان نابضة مع تباين قوي يلفت الانتباه في أول ثانية من الفيديو.",

        "colors": ["#fe2c55", "#25f4ee", "#ffffff"],

        "filter": "curves=all=0/0 0.12/0.18 0.5/0.55 0.85/0.85 1/1,eq=contrast=1.22:saturation=1.3:brightness=0.02:gamma=0.98,colorbalance=rs=0.02:gs=0.0:bs=-0.02:rh=0.03:gh=0.0:bh=-0.02,cas=strength=0.7,unsharp=5:5:0.7:5:5:0.0"

    },



    "tiktok_natural_glow": {

        "id": "tiktok_natural_glow",

        "name": "ناتشورال قلو",

        "tag": "تيك توك",

        "category": "tiktok",

        "desc": "إضاءة طبيعية ناعمة — تبرز البشرة بلمعة صحية دون تغيير الألوان الأصلية بشكل جذري.",

        "colors": ["#f8b500", "#fcdab7", "#fceabb"],

        "filter": "curves=all=0/0 0.08/0.12 0.5/0.53 0.88/0.86 1/1,eq=contrast=1.1:saturation=1.15:brightness=0.025:gamma=1.02,colorbalance=rs=0.02:gs=0.01:bs=-0.02:rh=0.03:gh=0.01:bh=-0.01,cas=strength=0.5"

    },



    "tiktok_dark_aesthetic": {

        "id": "tiktok_dark_aesthetic",

        "name": "دارك إستتيك",

        "tag": "تيك توك",

        "category": "tiktok",

        "desc": "جمالية مظلمة عصرية — ظلال قوية وألوان غامقة مع إبقاء الإضاءات نقية. مناسب للمحتوى الجمالي.",

        "colors": ["#0f0f0f", "#1a1a2e", "#e94560"],

        "filter": "curves=all=0/0 0.18/0.2 0.5/0.48 0.85/0.8 1/1,colorbalance=rs=-0.03:gs=-0.01:bs=0.04:rh=-0.02:gh=0.0:bh=0.02,eq=contrast=1.35:saturation=0.95:brightness=-0.03,cas=strength=0.6"

    },

}













def get_video_info(path):



    cmd = [



        str(FFPROBE_EXE),



        "-v", "error",



        "-select_streams", "v:0",



        "-show_entries", "stream=width,height,r_frame_rate,nb_frames,duration",



        "-show_entries", "format=duration",



        "-of", "json",



        str(path)



    ]



    try:



        import json



        out = subprocess.check_output(cmd, stderr=subprocess.DEVNULL)



        data = json.loads(out.decode("utf-8", errors="ignore"))



        streams = data.get("streams", [])



        fmt = data.get("format", {})



        if not streams:



            return {"width": 1920, "height": 1080, "fps": 30.0, "duration": 10.0, "total_frames": 300}







        st = streams[0]



        w = int(st.get("width", 1920))



        h = int(st.get("height", 1080))







        fps_str = st.get("r_frame_rate", "30/1")



        if "/" in fps_str:



            num, den = fps_str.split("/")



            fps = float(num) / float(den) if float(den) != 0 else 30.0



        else:



            fps = float(fps_str)







        duration = float(st.get("duration") or fmt.get("duration") or 0.0)







        nb_frames = st.get("nb_frames")



        if nb_frames and str(nb_frames).isdigit() and int(nb_frames) > 0:



            total_frames = int(nb_frames)



        elif duration > 0:



            total_frames = int(duration * fps)



        else:



            total_frames = 300







        return {"width": w, "height": h, "fps": fps, "duration": duration, "total_frames": total_frames}



    except Exception as e:



        return {"width": 1920, "height": 1080, "fps": 30.0, "duration": 10.0, "total_frames": 300}











def format_eta(seconds):



    if seconds <= 0:



        return "ثوانٍ معدودة..."



    m, s = divmod(int(seconds), 60)



    if m > 0:



        return f"{m} دقيقة و {s} ثانية"
def generate_user_frame_preview(video_path, preset_id="pro_sharp_clean", options=None, timestamp: float = 1.0):


    return f"{s} ثانية"











def build_filter_chain(preset_id, options=None):



    options = options or {}



    preset = CC_PRESETS.get(preset_id, CC_PRESETS["pro_sharp_clean"])



    base_filter = preset["filter"]



    intensity = float(options.get("intensity", 100)) / 100.0



    sharpen_boost = bool(options.get("sharpen_boost", True))



    filters = [base_filter]



    if intensity != 1.0:



        sat_mult = round(0.7 + (intensity * 0.3), 2)



        filters.append(f"eq=saturation={sat_mult}")



    if sharpen_boost and "cas=" not in base_filter:



        filters.append("cas=strength=0.5")



    # Manual color adjustments (applied after preset)



    temp = int(options.get("temperature", 0))

    if temp != 0:

        r_shift = round(temp * 0.002, 3)

        b_shift = round(-temp * 0.002, 3)

        filters.append(f"colorbalance=rs={r_shift}:bs={b_shift}")



    exposure = int(options.get("exposure", 0))

    if exposure != 0:

        b_val = round(exposure * 0.003, 3)

        filters.append(f"eq=brightness={b_val}")



    contrast_adj = int(options.get("contrast", 0))

    if contrast_adj != 0:

        c_val = round(1.0 + contrast_adj * 0.005, 3)

        filters.append(f"eq=contrast={c_val}")



    sat_adj = int(options.get("saturation", 0))

    if sat_adj != 0:

        s_val = round(1.0 + sat_adj * 0.005, 3)

        filters.append(f"eq=saturation={s_val}")



    gamma_adj = int(options.get("gamma", 0))

    if gamma_adj != 0:

        g_val = round(1.0 + gamma_adj * 0.005, 3)

        filters.append(f"eq=gamma={g_val}")



    tint = int(options.get("tint", 0))

    if tint != 0:

        g_shift = round(-tint * 0.0015, 3)

        r_shift = round(tint * 0.0015, 3)

        filters.append(f"colorbalance=gs={g_shift}:rs={r_shift}")



    return ",".join(filters)











def run_cc_streaming(task_id, input_path, preset_id, options):



    task = ACTIVE_CC_TASKS.get(task_id)



    if not task:



        return







    try:



        task["status"] = "processing"



        task["step"] = "قراءة مواصفات الفيديو وتجهيز كرت الشاشة..."







        info = get_video_info(input_path)



        total_frames = max(1, info["total_frames"])



        duration = info["duration"]



        task["total_frames"] = total_frames







        preset = CC_PRESETS.get(preset_id, CC_PRESETS["pro_sharp_clean"])



        stem = Path(input_path).stem



        out_filename = f"CC_{preset_id}_{stem}_{int(time.time())}.mp4"



        out_filepath = CC_EXPORT_DIR / out_filename







        filter_chain = build_filter_chain(preset_id, options)



        task["step"] = f"جاري تطبيق سيسي {preset['name']} وتسريع كرت الشاشة (AMD AMF GPU)..."



        task["percent"] = 5







        start_time = time.time()







        cmd = [



            str(FFMPEG_EXE), "-y",



            "-i", str(input_path),



            "-vf", filter_chain,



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



        ]







        proc = subprocess.Popen(



            cmd,



            stdout=subprocess.PIPE,



            stderr=subprocess.DEVNULL,



            text=True,



            errors="ignore",



            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0



        )







        time_pattern = re.compile(r"out_time_ms=(\d+)")



        frame_pattern = re.compile(r"frame=(\d+)")







        while proc.poll() is None:



            line = proc.stdout.readline() if proc.stdout else ""



            if not line:



                time.sleep(0.05)



                continue







            m_time = time_pattern.search(line)



            if m_time and duration > 0:



                curr_dur = float(m_time.group(1)) / 1000000.0



                ratio = min(0.98, curr_dur / duration)



                task["percent"] = max(5, int(ratio * 100))







                elapsed = time.time() - start_time



                if ratio > 0.05 and elapsed > 0.5:



                    total_est = elapsed / ratio



                    eta_sec = max(0, total_est - elapsed)



                    task["eta_formatted"] = format_eta(eta_sec)







            m_frame = frame_pattern.search(line)



            if m_frame:



                cur_f = int(m_frame.group(1))



                task["current_frame"] = cur_f



                elapsed = time.time() - start_time



                if elapsed > 0.5 and cur_f > 0:



                    task["speed_fps"] = f"{cur_f / elapsed:.1f} إطار/ثانية"







        proc.wait()







        # Fallback to libx264 if AMF output was invalid



        if proc.returncode != 0 or not out_filepath.exists() or out_filepath.stat().st_size < 1000:



            task["step"] = "إعادة المحاولة عبر المعالج CPU..."



            cpu_cmd = [



                str(FFMPEG_EXE), "-y",



                "-i", str(input_path),



                "-vf", filter_chain,



                "-c:v", "libx264",



                "-preset", "faster",



                "-crf", "18",



                "-pix_fmt", "yuv420p",



                "-c:a", "copy",



                "-movflags", "+faststart",



                str(out_filepath)



            ]



            subprocess.run(cpu_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)







        size_mb = round(out_filepath.stat().st_size / (1024 * 1024), 2)



        task["status"] = "completed"



        task["percent"] = 100



        task["step"] = "اكتمل تطبيق السيسي بنجاح!"



        task["output_filename"] = out_filename



        task["output_url"] = f"/api/cc/download?file={out_filename}"



        task["output_size_mb"] = size_mb







        try:



            win_downloads = Path.home() / "Downloads"



            if win_downloads.exists():



                shutil.copy2(str(out_filepath), str(win_downloads / out_filename))



        except Exception as e:



            pass







    except Exception as e:



        task["status"] = "error"



        task["error"] = str(e)











def start_cc_task(input_path, preset_id="pro_sharp_clean", options=None):



    task_id = str(uuid.uuid4())[:8]



    ACTIVE_CC_TASKS[task_id] = {



        "id": task_id,



        "preset_id": preset_id,



        "status": "pending",



        "percent": 0,



        "step": "جاري تجهيز السيسي...",



        "current_frame": 0,



        "total_frames": 0,



        "speed_fps": "جاري البدء...",



        "eta_formatted": "جاري الحساب...",



        "error": None,



        "output_url": None,



        "output_filename": None,



        "output_size_mb": None,



        "created_at": time.time()



    }







    t = threading.Thread(



        target=run_cc_streaming,



        args=(task_id, input_path, preset_id, options),



        daemon=True



    )



    t.start()



    return task_id











def generate_user_frame_preview(video_path, preset_id="pro_sharp_clean", options=None, timestamp: float = 1.0):p