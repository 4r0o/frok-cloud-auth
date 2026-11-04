"""
frok_tiktok_uploader.py
FROK Studio TikTok Auto Uploader.
Automates opening browser to TikTok Studio with user profile persistence.

Supports:
  - browser="chrome"  → Google Chrome (separate profile per browser)
  - browser="edge"    → Microsoft Edge  (separate profile per browser)
  - browser="auto"    → tries Chrome first, then Edge, then Chromium

Each browser keeps its own persistent profile directory so the user can
be logged in to a different TikTok account in each browser.
"""
import sys
import time
import os
from pathlib import Path
from playwright.sync_api import sync_playwright

BASE_DIR = Path(__file__).resolve().parent
LOG_FILE = BASE_DIR / "workspace" / "uploader.log"

# ─── Per-browser profile directories ───────────────────────────────────────
# Separate dirs mean separate cookies / sessions → different TikTok accounts.
PROFILE_DIRS = {
    "chrome":   str(Path.home() / "AppData" / "Local" / "FROK_TikTok_Profile_Chrome"),
    "edge":     str(Path.home() / "AppData" / "Local" / "FROK_TikTok_Profile_Edge"),
    "chromium": str(Path.home() / "AppData" / "Local" / "FROK_TikTok_Profile_Chromium"),
}


def log(msg: str):
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def find_file_input(page):
    selectors = [
        'input[type="file"]',
        'input[accept*="video"]',
        'input[accept*="mp4"]',
    ]
    for sel in selectors:
        try:
            el = page.query_selector(sel)
            if el:
                return el
        except Exception:
            pass
    for frame in page.frames:
        for sel in selectors:
            try:
                el = frame.query_selector(sel)
                if el:
                    return el
            except Exception:
                pass
    return None


def _build_launch_candidates(browser: str):
    """Return ordered list of (channel, profile_dir) to try.

    browser values: "chrome", "edge", "auto"
    "auto" → tries chrome, then edge, then bundled chromium.
    """
    if browser == "chrome":
        return [("chrome", PROFILE_DIRS["chrome"])]
    if browser == "edge":
        return [("msedge", PROFILE_DIRS["edge"])]
    # "auto" or anything else → try all in order
    return [
        ("chrome",   PROFILE_DIRS["chrome"]),
        ("msedge",   PROFILE_DIRS["edge"]),
        (None,       PROFILE_DIRS["chromium"]),   # bundled Playwright Chromium
    ]


def upload_to_tiktok_studio(video_path: str, title: str = "", browser: str = "auto") -> dict:
    """Open TikTok Studio in the chosen browser and upload the video.

    Parameters
    ----------
    video_path : str
        Absolute path to the video file.
    title : str
        Optional caption/title to type in.
    browser : str
        One of "chrome", "edge", "auto".
        "auto" tries Chrome → Edge → Playwright Chromium.
    """
    video_path = str(Path(video_path).resolve())
    if not os.path.exists(video_path):
        log(f"الملف غير موجود: {video_path}")
        return {"ok": False, "error": f"الملف غير موجود: {video_path}"}

    # Normalise browser choice
    browser = (browser or "auto").strip().lower()
    if browser not in ("chrome", "edge", "auto"):
        browser = "auto"

    video_name = Path(video_path).stem
    log(f"بدء تجهيز رفع الفيديو: {video_path} | متصفح: {browser}")

    candidates = _build_launch_candidates(browser)

    with sync_playwright() as p:
        context = None
        used_channel = None

        for ch, profile_dir in candidates:
            # Remove stale Chromium lock file if present
            lock_file = Path(profile_dir) / "lockfile"
            if lock_file.exists():
                try:
                    lock_file.unlink(missing_ok=True)
                except Exception:
                    pass

            try:
                launch_opts = {
                    "user_data_dir": profile_dir,
                    "headless": False,
                    "args": [
                        "--no-first-run",
                        "--no-default-browser-check",
                        "--disable-blink-features=AutomationControlled",
                        "--window-size=1366,900",
                        "--start-maximized",
                    ],
                    "viewport": None,
                    "locale": "ar-SA",
                    "ignore_https_errors": True,
                }
                if ch:
                    launch_opts["channel"] = ch

                label = ch or "chromium (مدمج)"
                log(f"محاولة تشغيل المتصفح: {label}")
                context = p.chromium.launch_persistent_context(**launch_opts)
                used_channel = label
                log(f"تم تشغيل المتصفح بنجاح: {label}")
                break
            except Exception as e:
                log(f"فشلت المحاولة مع {ch or 'chromium'}: {e}")

        if not context:
            browsers_tried = ", ".join(c[0] or "chromium" for c in candidates)
            err_msg = f"تعذر تشغيل أي متصفح ({browsers_tried}). تأكد من تثبيت Chrome أو Edge."
            log(err_msg)
            return {"ok": False, "error": err_msg}

        page = context.pages[0] if context.pages else context.new_page()

        try:
            log(f"جاري التوجه إلى استديو تيك توك... (متصفح: {used_channel})")
            target_urls = [
                "https://www.tiktok.com/creator-center/upload?lang=ar",
                "https://www.tiktok.com/tiktokstudio/upload?lang=ar",
                "https://www.tiktok.com/upload?lang=ar",
            ]

            nav_ok = False
            for u in target_urls:
                try:
                    page.goto(u, wait_until="domcontentloaded", timeout=25000)
                    nav_ok = True
                    break
                except Exception as ex:
                    log(f"تنبيه أثناء فتح {u}: {ex}")
                    continue

            if not nav_ok:
                page.goto("https://www.tiktok.com/upload", wait_until="load", timeout=30000)

            page.wait_for_timeout(3000)

            # Check if login is required
            if any(k in page.url for k in ["login", "passport"]):
                log("تنبيه: يجب تسجيل الدخول في تيك توك. المتصفح بانتظارك (مهلة 3 دقائق)...")
                for i in range(36):
                    page.wait_for_timeout(5000)
                    if not any(k in page.url for k in ["login", "passport"]):
                        log("تم تسجيل الدخول بنجاح!")
                        break
                    if page.is_closed():
                        return {"ok": False, "error": "تم إغلاق المتصفح من قبل المستخدم."}

            log("جاري البحث عن حقل رفع الفيديو...")
            file_input = None
            for attempt in range(25):
                file_input = find_file_input(page)
                if file_input:
                    break
                page.wait_for_timeout(1000)

            if not file_input:
                log("لم يتم العثور على حقل الرفع التلقائي، الصفحة مفتوحة لتقوم بالسحب والإفلات يدوياً.")
            else:
                log(f"جاري إدراج الفيديو تلقائياً: {video_name}")
                file_input.set_input_files(video_path)
                log("تم إدراج الفيديو في تيك توك بنجاح!")
                page.wait_for_timeout(4000)

            # Type video title automatically
            title_text = title or video_name
            caption_selectors = [
                '[data-text="true"]',
                '.public-DraftEditor-content',
                '[placeholder*="caption"]',
                '[placeholder*="title"]',
                'textarea[name="caption"]',
            ]
            for sel in caption_selectors:
                try:
                    el = page.query_selector(sel)
                    if el and el.is_visible():
                        el.click()
                        el.type(title_text, delay=20)
                        log(f"تم كتابة العنوان: {title_text}")
                        break
                except Exception:
                    continue

            log(f"المتصفح ({used_channel}) جاهز الآن في تيك توك استديو. يمكنك المتابعة والنشر.")

            # Keep browser open until user closes it
            try:
                page.wait_for_event("close", timeout=3600000)
            except Exception:
                pass

            return {
                "ok": True,
                "message": f"تم فتح تيك توك استديو وإدراج الفيديو بنجاح! (متصفح: {used_channel})"
            }

        except Exception as e:
            log(f"خطأ أثناء العملية: {e}")
            return {"ok": False, "error": str(e)}
        finally:
            try:
                context.close()
            except Exception:
                pass


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python frok_tiktok_uploader.py <video_path> [title] [browser: chrome|edge|auto]")
        sys.exit(1)

    vid = sys.argv[1]
    tit = sys.argv[2] if len(sys.argv) > 2 else ""
    brw = sys.argv[3] if len(sys.argv) > 3 else "auto"
    res = upload_to_tiktok_studio(vid, tit, browser=brw)
    print(res)
    sys.exit(0 if res.get("ok") else 1)
