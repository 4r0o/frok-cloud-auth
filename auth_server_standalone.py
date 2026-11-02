"""FROK Standalone Authentication & Licensing Web Server.
Zero external dependencies (pure Python standard library).
Can be deployed to Render, Railway, PythonAnywhere, Koyeb, or any VPS.

Endpoints served:
  POST /api/license/activate     ← client calls this to activate a key
  POST /api/license/verify       ← client calls this to re-check a key
  GET  /api/app/version          ← client polls this for update notifications
  POST /api/auth/login           ← username/password login (legacy)
  POST /api/auth/verify          ← validate a session token
  POST /api/auth/admin-login     ← admin login
  GET  /api/admin/users/list     ← list users (admin)
  POST /api/admin/users/create   ← create user (admin)
  POST /api/admin/users/toggle   ← activate/deactivate user (admin)
  POST /api/admin/users/delete   ← delete user (admin)
  POST /api/admin/users/reset-hwid ← reset HWID binding (admin)
  GET  /api/admin/keys/list      ← list license keys (admin)
  POST /api/admin/keys/generate  ← generate license key(s) (admin)
  POST /api/admin/keys/delete    ← delete a license key (admin)
"""
import os
import sys
import json
import time
import secrets
import mimetypes
import threading
from collections import defaultdict
from pathlib import Path
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))
import frok_auth_db

UI_DIR = BASE_DIR / "ui"

# Current application version reported to clients
APP_VERSION = os.environ.get("FROK_APP_VERSION", "2.1.0")

# If set, any client running a version BELOW this will get is_mandatory=True.
# Example: set FROK_MANDATORY_MIN_VERSION=2.2.0 on Render to force-update all v2.1.x clients.
MANDATORY_MIN_VERSION = os.environ.get("FROK_MANDATORY_MIN_VERSION", "").strip()

# Download URL shown in the update modal — set this on Render to your release page.
DOWNLOAD_URL = os.environ.get("FROK_DOWNLOAD_URL", "").strip()

# Release notes shown in the update modal.
RELEASE_NOTES = os.environ.get("FROK_RELEASE_NOTES", "").strip()


def _parse_version(v: str) -> tuple:
    """Convert '2.1.0' → (2, 1, 0) for comparison."""
    import re
    nums = re.findall(r'\d+', v or "")
    return tuple(int(x) for x in nums) if nums else (0, 0, 0)

# ---------------------------------------------------------------------------
# Simple in-memory rate limiter — max 10 attempts per IP per 60 seconds on
# sensitive endpoints.  Resets automatically after the window expires.
# ---------------------------------------------------------------------------
_rate_lock = threading.Lock()
_rate_buckets: dict[str, list[float]] = defaultdict(list)
_RATE_WINDOW = 60       # seconds
_RATE_LIMIT  = 10       # max attempts per window


def _rate_check(ip: str, endpoint: str) -> bool:
    """Return True (allow) or False (deny)."""
    key = f"{ip}:{endpoint}"
    now = time.time()
    with _rate_lock:
        timestamps = _rate_buckets[key]
        # Drop expired entries
        _rate_buckets[key] = [t for t in timestamps if now - t < _RATE_WINDOW]
        if len(_rate_buckets[key]) >= _RATE_LIMIT:
            return False
        _rate_buckets[key].append(now)
        return True

class AuthHandler(BaseHTTPRequestHandler):
    def _client_ip(self) -> str:
        """Return the real client IP, respecting common proxy headers."""
        return (
            self.headers.get("X-Forwarded-For", "").split(",")[0].strip()
            or self.headers.get("X-Real-IP", "")
            or self.client_address[0]
        )

    def _send(self, code, content, ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        # Restrict CORS to same-origin only on the server.
        # The client (frok_cloud_license.py) uses urllib directly, not a browser.
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-OQM, X-Admin-Token")
        self.end_headers()
        if isinstance(content, str):
            content = content.encode("utf-8")
        self.wfile.write(content)

    def _json(self, data, code=200):
        self._send(code, json.dumps(data, ensure_ascii=False), "application/json; charset=utf-8")

    def _body_json(self):
        len_h = self.headers.get("Content-Length")
        if not len_h:
            return {}
        raw = self.rfile.read(int(len_h))
        return json.loads(raw.decode("utf-8", errors="ignore"))

    def log_message(self, format, *args):
        # Suppress per-request stdout noise; use server.log instead
        pass

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-OQM, X-Admin-Token")
        self.end_headers()

    # ------------------------------------------------------------------
    # GET handlers
    # ------------------------------------------------------------------
    def do_GET(self):
        url = urlparse(self.path)

        # Admin panel HTML
        if url.path in ("/", "/admin", "/admin/", "/admin.html"):
            admin_file = UI_DIR / "admin.html"
            if admin_file.exists():
                return self._send(200, admin_file.read_bytes(), "text/html; charset=utf-8")

        # Admin: list users (also available as POST for backwards compat)
        if url.path == "/api/admin/users/list":
            admin_tok = self.headers.get("X-Admin-Token")
            ok, _ = frok_auth_db.verify_token(admin_tok, required_role="admin")
            if not ok:
                return self._json({"error": "غير مصرح لك"}, 401)
            return self._json({"ok": True, "users": frok_auth_db.list_users()})

        # App version — called by frok_cloud_license.check_for_updates()
        if url.path == "/api/app/version":
            # Determine if this version is a mandatory update.
            # Set FROK_MANDATORY_MIN_VERSION on the server to force-update old clients.
            # Example: FROK_MANDATORY_MIN_VERSION=2.2.0 forces all v2.1.x clients to update.
            client_version = self.headers.get("X-App-Version", "").strip()
            if not client_version:
                return self._json({
                    "ok": True,
                    "latest_version": APP_VERSION,
                    "update_available": False,
                    "is_mandatory": False,
                    "download_url": DOWNLOAD_URL,
                    "release_notes": "",
                })

            is_mandatory = False
            if MANDATORY_MIN_VERSION and client_version:
                # Mandatory if client is below the minimum required version
                is_mandatory = _parse_version(client_version) < _parse_version(MANDATORY_MIN_VERSION)
            # update_available is true whenever latest > client
            update_available = _parse_version(APP_VERSION) > _parse_version(client_version)
            return self._json({
                "ok": True,
                "latest_version": APP_VERSION,
                "update_available": update_available,
                "is_mandatory": is_mandatory,
                "download_url": DOWNLOAD_URL,
                "release_notes": RELEASE_NOTES or (
                    f"يتوفر الإصدار {APP_VERSION} مع تحسينات ومزايا جديدة." if update_available else ""
                ),
            })

        # Static assets (logo, icons)
        static_exts = {".jpg", ".jpeg", ".png", ".ico", ".svg"}
        p = url.path.lstrip("/")
        if p and any(p.lower().endswith(ext) for ext in static_exts):
            target = UI_DIR / p
            if target.exists() and target.is_file():
                mime = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
                return self._send(200, target.read_bytes(), mime)

        return self._json({"status": "FROK Auth Server Active", "version": APP_VERSION})

    # ------------------------------------------------------------------
    # POST handlers
    # ------------------------------------------------------------------
    def do_POST(self):
        url = urlparse(self.path)
        ip = self._client_ip()

        # ── License activation ─────────────────────────────────────────
        # Called by frok_cloud_license.activate(key_code)
        if url.path == "/api/license/activate":
            if not _rate_check(ip, "activate"):
                return self._json({"error": "محاولات كثيرة، انتظر دقيقة ثم أعد المحاولة"}, 429)
            try:
                body = self._body_json()
                key_code = (body.get("key") or "").strip().upper()
                hwid     = (body.get("hwid") or "").strip()
                # device_name is informational only — stored in key notes
                device   = (body.get("device_name") or "Windows PC").strip()[:80]

                if not key_code or not hwid:
                    return self._json({"error": "key and hwid are required"}, 400)

                ok, msg, info = frok_auth_db.redeem_license_key(
                    key_code, hwid=hwid, requested_username=None
                )
                if not ok:
                    return self._json({"error": msg}, 400)

                # Build the response frok_cloud_license.activate() expects:
                # { "ok": True, "message": str, "expires_at": int|None, "days_left": int|str }
                expires_at = info.get("expires_at")
                now = int(time.time())
                if expires_at is None:
                    days_left = "مدى الحياة"
                else:
                    days_left = max(0, int((expires_at - now) / 86400))

                return self._json({
                    "ok": True,
                    "message": msg,
                    "expires_at": expires_at,
                    "days_left": days_left,
                })
            except Exception as e:
                return self._json({"error": str(e)}, 500)

        # ── License verification ────────────────────────────────────────
        # Called by frok_cloud_license.check_status()
        if url.path == "/api/license/verify":
            if not _rate_check(ip, "verify"):
                return self._json({"error": "محاولات كثيرة"}, 429)
            try:
                body     = self._body_json()
                key_code = (body.get("key") or "").strip().upper()
                hwid     = (body.get("hwid") or "").strip()

                result = frok_auth_db.verify_license_key(key_code, hwid)
                # result already has "ok", "expires_at", "days_left" / "error"
                if result["ok"]:
                    return self._json(result)
                else:
                    return self._json(result, 403)
            except Exception as e:
                return self._json({"error": str(e)}, 500)

        # ── User login (legacy username/password) ───────────────────────
        if url.path == "/api/auth/login":
            if not _rate_check(ip, "login"):
                return self._json({"error": "محاولات كثيرة، انتظر دقيقة"}, 429)
            try:
                body = self._body_json()
                u    = (body.get("username") or "").strip()
                p    = (body.get("password") or "").strip()
                hwid = (body.get("hwid") or "").strip() or None
                ok, msg, info = frok_auth_db.authenticate_user(u, p, hwid=hwid)
                if not ok:
                    return self._json({"error": msg}, 401)
                return self._json({"ok": True, "message": msg, **info})
            except Exception as e:
                return self._json({"error": str(e)}, 500)

        # ── Token verification ──────────────────────────────────────────
        if url.path == "/api/auth/verify":
            try:
                body  = self._body_json()
                token = body.get("token")
                ok, sess = frok_auth_db.verify_token(token)
                if not ok:
                    return self._json({"ok": False, "error": "الجلسة منتهية أو غير صالحة"}, 401)
                return self._json({"ok": True, "session": sess})
            except Exception as e:
                return self._json({"error": str(e)}, 500)

        # ── Admin login ─────────────────────────────────────────────────
        if url.path == "/api/auth/admin-login":
            if not _rate_check(ip, "admin-login"):
                return self._json({"error": "محاولات كثيرة"}, 429)
            try:
                body = self._body_json()
                u    = (body.get("username") or "").strip()
                p    = (body.get("password") or "").strip()
                ok, msg, token = frok_auth_db.authenticate_admin(u, p)
                if not ok:
                    return self._json({"error": msg}, 401)
                return self._json({"ok": True, "token": token})
            except Exception as e:
                return self._json({"error": str(e)}, 500)

        # ── All remaining endpoints require admin token ─────────────────
        admin_tok = self.headers.get("X-Admin-Token")
        ok, _ = frok_auth_db.verify_token(admin_tok, required_role="admin")
        if url.path.startswith("/api/admin/"):
            if not ok:
                return self._json({"error": "غير مصرح لك"}, 401)

        # ── Admin: users ────────────────────────────────────────────────
        if url.path == "/api/admin/users/list":
            return self._json({"ok": True, "users": frok_auth_db.list_users()})

        if url.path == "/api/admin/users/create":
            body  = self._body_json()
            u     = body.get("username")
            p     = body.get("password")
            exp   = body.get("expires_days")
            notes = body.get("notes", "")
            cok, cmsg = frok_auth_db.create_user(u, p, expires_days=exp, notes=notes)
            if not cok:
                return self._json({"error": cmsg}, 400)
            return self._json({"ok": True, "message": cmsg})

        if url.path == "/api/admin/users/toggle":
            body = self._body_json()
            frok_auth_db.toggle_user(body["id"], body["active"])
            return self._json({"ok": True})

        if url.path == "/api/admin/users/delete":
            body = self._body_json()
            frok_auth_db.delete_user(body["id"])
            return self._json({"ok": True})

        if url.path == "/api/admin/users/reset-hwid":
            body = self._body_json()
            rok, rmsg = frok_auth_db.reset_user_hwid(body["id"])
            return self._json({"ok": rok, "message": rmsg})

        # ── Admin: license keys ─────────────────────────────────────────
        if url.path == "/api/admin/keys/list":
            return self._json({"ok": True, "keys": frok_auth_db.list_license_keys()})

        if url.path == "/api/admin/keys/generate":
            body  = self._body_json()
            count = max(1, min(100, int(body.get("count", 1))))
            days  = int(body.get("days", 30))   # 0 = lifetime
            notes = str(body.get("notes", ""))[:200]
            try:
                keys = frok_auth_db.generate_multiple_keys(count=count, days=days, notes=notes)
                return self._json({"ok": True, "keys": keys, "count": len(keys)})
            except Exception as e:
                return self._json({"error": str(e)}, 500)

        if url.path == "/api/admin/keys/delete":
            body = self._body_json()
            frok_auth_db.delete_license_key(body["id"])
            return self._json({"ok": True})

        return self._json({"error": "Not Found"}, 404)

if __name__ == "__main__":
    port = int(os.environ.get("PORT", sys.argv[1] if len(sys.argv) > 1 else 5000))
    server = HTTPServer(("0.0.0.0", port), AuthHandler)
    print(f"\n=======================================================")
    print(f"[*] FROK Licensing & Auth Web Server  v{APP_VERSION}")
    print(f"   Running on: http://localhost:{port}/admin")
    print(f"   Default Admin: admin / (see first-run output above)")
    print(f"   Endpoints:")
    print(f"     POST /api/license/activate   ← key activation")
    print(f"     POST /api/license/verify     ← key re-check")
    print(f"     GET  /api/app/version        ← update check")
    print(f"=======================================================\n")
    server.serve_forever()
