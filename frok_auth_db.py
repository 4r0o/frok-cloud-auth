"""FROK Authentication & Licensing Database Manager.
SQLite-based user and admin licensing system.
"""
import sqlite3
import hashlib
import hmac
import os
import secrets
import time
import re
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent / "workspace" / "frok_auth.db"

# Session lifetime: 7 days (seconds).  Tokens older than this are rejected.
SESSION_TTL = 7 * 24 * 3600

# ---------------------------------------------------------------------------
# Password hashing — scrypt with a random 16-byte salt, stored as
# "scrypt:<hex-salt>:<hex-hash>".  Falls back to legacy SHA-256 detection so
# existing accounts can still log in (they'll be silently upgraded on success).
# ---------------------------------------------------------------------------
_SCRYPT_N = 2 ** 14   # CPU/memory cost — tuned for interactive login (<100 ms)
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32


def hash_pw(password: str) -> str:
    """Hash *password* with scrypt + random salt.  Returns a portable string."""
    salt = os.urandom(16)
    dk = hashlib.scrypt(
        password.encode("utf-8"), salt=salt,
        n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=_SCRYPT_DKLEN
    )
    return f"scrypt:{salt.hex()}:{dk.hex()}"


def _verify_pw(password: str, stored: str) -> bool:
    """Constant-time password verification.  Handles both scrypt and legacy SHA-256."""
    if stored.startswith("scrypt:"):
        _, salt_hex, dk_hex = stored.split(":", 2)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(dk_hex)
        actual = hashlib.scrypt(
            password.encode("utf-8"), salt=salt,
            n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=_SCRYPT_DKLEN
        )
        return hmac.compare_digest(actual, expected)
    else:
        # Legacy plain SHA-256 — compare and trigger upgrade on next write
        legacy = hashlib.sha256(password.encode("utf-8")).hexdigest()
        return hmac.compare_digest(legacy, stored)

def get_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    c = conn.cursor()
    # Users table
    c.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        expires_at INTEGER,
        is_active INTEGER NOT NULL DEFAULT 1,
        hwid TEXT,
        notes TEXT
    )
    """)
    # Admin table
    c.execute("""
    CREATE TABLE IF NOT EXISTS admins (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL
    )
    """)
    # Sessions table — tokens expire after SESSION_TTL seconds.
    c.execute("""
    CREATE TABLE IF NOT EXISTS sessions (
        token TEXT PRIMARY KEY,
        username TEXT NOT NULL,
        role TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        expires_at INTEGER NOT NULL
    )
    """)
    # Migrate existing installs: add expires_at column if absent
    try:
        c.execute("ALTER TABLE sessions ADD COLUMN expires_at INTEGER NOT NULL DEFAULT 0")
        conn.commit()
    except sqlite3.OperationalError:
        pass  # Column already exists
    # License Keys table
    c.execute("""
    CREATE TABLE IF NOT EXISTS license_keys (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        key_code TEXT UNIQUE NOT NULL,
        days INTEGER NOT NULL,
        notes TEXT,
        created_at INTEGER NOT NULL,
        redeemed_by TEXT,
        redeemed_at INTEGER,
        hwid TEXT,
        is_used INTEGER NOT NULL DEFAULT 0
    )
    """)
    
    # Create default admin if none exists.
    # The initial password is generated randomly at first run and printed ONCE
    # to stdout so the operator can set a permanent password immediately.
    c.execute("SELECT * FROM admins WHERE username = 'admin'")
    if not c.fetchone():
        initial_pw = secrets.token_urlsafe(12)
        c.execute("INSERT INTO admins (username, password_hash) VALUES (?, ?)",
                  ("admin", hash_pw(initial_pw)))
        conn.commit()
        print("=" * 60)
        print("[FROK] First-run: default admin account created.")
        print(f"[FROK]   username: admin")
        print(f"[FROK]   password: {initial_pw}")
        print("[FROK] Change this password immediately after first login!")
        print("=" * 60)
        
    conn.commit()
    conn.close()

def create_user(username, password, expires_days=None, notes=""):
    username = username.strip().lower()
    if not username or not password:
        return False, "اسم المستخدم وكلمة المرور مطلوبة"
    conn = get_db()
    c = conn.cursor()
    now = int(time.time())
    expires_at = (now + (expires_days * 86400)) if expires_days else None
    try:
        c.execute("""
        INSERT INTO users (username, password_hash, created_at, expires_at, is_active, notes)
        VALUES (?, ?, ?, ?, 1, ?)
        """, (username, hash_pw(password), now, expires_at, notes))
        conn.commit()
        return True, "تم إنشاء الحساب بنجاح"
    except sqlite3.IntegrityError:
        return False, "اسم المستخدم مستخدم بالفعل، اختر اسماً آخر"
    finally:
        conn.close()

def prune_expired_users():
    """Removes all users whose subscription expired, kicks out their sessions, and completely deletes their accounts."""
    conn = get_db()
    c = conn.cursor()
    now = int(time.time())
    c.execute("SELECT id, username FROM users WHERE expires_at IS NOT NULL AND expires_at < ?", (now,))
    expired = c.fetchall()
    for row in expired:
        c.execute("DELETE FROM sessions WHERE username = ?", (row["username"],))
        c.execute("DELETE FROM users WHERE id = ?", (row["id"],))
    conn.commit()
    conn.close()
    return len(expired)

def list_users():
    prune_expired_users()
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT id, username, created_at, expires_at, is_active, hwid, notes FROM users ORDER BY id DESC")
    rows = [dict(r) for r in c.fetchall()]
    conn.close()
    return rows

def toggle_user(user_id, active):
    conn = get_db()
    c = conn.cursor()
    c.execute("UPDATE users SET is_active = ? WHERE id = ?", (1 if active else 0, user_id))
    if not active:
        # Invalidate sessions immediately if banned/deactivated
        c.execute("SELECT username FROM users WHERE id = ?", (user_id,))
        row = c.fetchone()
        if row:
            c.execute("DELETE FROM sessions WHERE username = ?", (row["username"],))
    conn.commit()
    conn.close()
    return True

def delete_user(user_id):
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT username FROM users WHERE id = ?", (user_id,))
    row = c.fetchone()
    if row:
        c.execute("DELETE FROM sessions WHERE username = ?", (row["username"],))
    c.execute("DELETE FROM users WHERE id = ?", (user_id,))
    conn.commit()
    conn.close()
    return True

def reset_user_hwid(user_id):
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT username FROM users WHERE id = ?", (user_id,))
    row = c.fetchone()
    if row:
        # Delete all active sessions for this user so they are immediately kicked out of the app
        c.execute("DELETE FROM sessions WHERE username = ?", (row["username"],))
    c.execute("UPDATE users SET hwid = NULL WHERE id = ?", (user_id,))
    conn.commit()
    conn.close()
    return True, "تم إلغاء ربط الجهاز وطرد كافة الجلسات النشطة للمستخدم. يمكنه الآن تسجيل الدخول من جهاز جديد."

def authenticate_user(username, password, hwid=None):
    username = username.strip().lower()
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT * FROM users WHERE username = ?", (username,))
    row = c.fetchone()
    if not row:
        conn.close()
        return False, "اسم المستخدم أو كلمة المرور غير صحيحة", None

    if not _verify_pw(password, row["password_hash"]):
        conn.close()
        return False, "اسم المستخدم أو كلمة المرور غير صحيحة", None

    # Silently upgrade legacy SHA-256 hashes to scrypt on successful login
    if not row["password_hash"].startswith("scrypt:"):
        c.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_pw(password), row["id"]))
        conn.commit()

    if not row["is_active"]:
        conn.close()
        return False, "تم إيقاف هذا الحساب، تواصل مع المطور @v.s.o.3", None

    now = int(time.time())
    if row["expires_at"] and now > row["expires_at"]:
        # Subscription ended -> Delete user and active sessions completely
        c.execute("DELETE FROM sessions WHERE username = ?", (username,))
        c.execute("DELETE FROM users WHERE id = ?", (row["id"],))
        conn.commit()
        conn.close()
        return False, "انتهت مدة اشتراك هذا الحساب وتم إلغاؤه بالكامل! يرجى التواصل مع الإدارة للاشتراك بحساب جديد: @v.s.o.3", None

    # HWID Device Locking Enforcement
    registered_hwid = row["hwid"]
    if hwid:
        hwid = str(hwid).strip()
        if not registered_hwid:
            # First device login: bind this device
            c.execute("UPDATE users SET hwid = ? WHERE id = ?", (hwid, row["id"]))
            conn.commit()
        elif registered_hwid != hwid:
            # Attempting login on a different device
            conn.close()
            return False, "هذا الحساب مربوط بجهاز آخر بالفعل! لا يمكنك تسجيل الدخول من أكثر من جهاز. تواصل مع المطور لإلغاء ربط جهازك القديم: @v.s.o.3", None

    # Generate session token with TTL
    token = secrets.token_hex(24)
    token_expires = now + SESSION_TTL
    c.execute("INSERT INTO sessions (token, username, role, created_at, expires_at) VALUES (?, ?, 'user', ?, ?)",
              (token, username, now, token_expires))
    conn.commit()
    conn.close()

    user_info = {
        "username": username,
        "token": token,
        "expires_at": row["expires_at"],
        "notes": row["notes"],
        "hwid": hwid or registered_hwid
    }
    return True, "تم تسجيل الدخول بنجاح", user_info

def authenticate_admin(username, password):
    username = username.strip().lower()
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT * FROM admins WHERE username = ?", (username,))
    row = c.fetchone()
    if not row or not _verify_pw(password, row["password_hash"]):
        conn.close()
        return False, "بيانات المشرف غير صحيحة", None

    # Silently upgrade legacy SHA-256 hashes to scrypt
    if not row["password_hash"].startswith("scrypt:"):
        c.execute("UPDATE admins SET password_hash = ? WHERE id = ?", (hash_pw(password), row["id"]))
        conn.commit()

    token = secrets.token_hex(24)
    now = int(time.time())
    token_expires = now + SESSION_TTL
    c.execute("INSERT INTO sessions (token, username, role, created_at, expires_at) VALUES (?, ?, 'admin', ?, ?)",
              (token, username, now, token_expires))
    conn.commit()
    conn.close()
    return True, "تم تسجيل دخول المشرف", token

def verify_token(token, required_role=None):
    if not token:
        return False, None
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT * FROM sessions WHERE token = ?", (token,))
    row = c.fetchone()
    if not row:
        conn.close()
        return False, None
    if required_role and row["role"] != required_role:
        conn.close()
        return False, None

    # Check session TTL
    now = int(time.time())
    if row["expires_at"] and now > row["expires_at"]:
        c.execute("DELETE FROM sessions WHERE token = ?", (token,))
        conn.commit()
        conn.close()
        return False, None

    # For regular users, verify user account is active, not expired, and still has an active HWID binding
    if row["role"] == "user":
        c.execute("SELECT id, is_active, expires_at, hwid FROM users WHERE username = ?", (row["username"],))
        u_row = c.fetchone()
        if not u_row or not u_row["is_active"] or not u_row["hwid"]:
            # User was deleted, banned, or HWID was reset -> invalidate session
            c.execute("DELETE FROM sessions WHERE token = ?", (token,))
            conn.commit()
            conn.close()
            return False, None
        if u_row["expires_at"] and now > u_row["expires_at"]:
            # Subscription period finished! Delete user completely and kick active sessions
            c.execute("DELETE FROM sessions WHERE username = ?", (row["username"],))
            c.execute("DELETE FROM users WHERE id = ?", (u_row["id"],))
            conn.commit()
            conn.close()
            return False, None

    conn.close()
    return True, dict(row)

# ═══════════════════════════════════════════════════════════════════
# LICENSE KEYS SYSTEM (Commercial Activation Codes)
# ═══════════════════════════════════════════════════════════════════

def generate_license_key(days=30, notes="", prefix="FROK"):
    """Generates a unique license key, e.g. FROK-2026-X89A-30D or FROK-2026-X89A-LIFE."""
    conn = get_db()
    c = conn.cursor()
    chars = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    now = int(time.time())
    suffix = "LIFE" if int(days) == 0 else f"{int(days)}D"

    for _ in range(15):
        part1 = "".join(secrets.choice(chars) for _ in range(4))
        part2 = "".join(secrets.choice(chars) for _ in range(4))
        key_code = f"{prefix}-2026-{part1}-{part2}-{suffix}"
        try:
            c.execute("""
            INSERT INTO license_keys (key_code, days, notes, created_at, is_used)
            VALUES (?, ?, ?, ?, 0)
            """, (key_code, int(days), notes, now))
            conn.commit()
            conn.close()
            return key_code
        except sqlite3.IntegrityError:
            continue
    conn.close()
    raise RuntimeError("تعذر توليد كود ترخيص فريد")

def generate_multiple_keys(count=1, days=30, notes="", prefix="FROK"):
    keys = []
    for _ in range(max(1, int(count))):
        keys.append(generate_license_key(days=days, notes=notes, prefix=prefix))
    return keys

def list_license_keys():
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT * FROM license_keys ORDER BY id DESC")
    rows = [dict(r) for r in c.fetchall()]
    conn.close()
    return rows

def delete_license_key(key_id):
    conn = get_db()
    c = conn.cursor()
    c.execute("DELETE FROM license_keys WHERE id = ?", (key_id,))
    conn.commit()
    conn.close()
    return True

def redeem_license_key(key_code, hwid=None, requested_username=None):
    """Redeems an activation license key, binds HWID, creates or activates user session."""
    clean_key = (key_code or "").strip().upper()
    if not clean_key:
        return False, "يرجى إدخال كود الترخيص", None

    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT * FROM license_keys WHERE key_code = ?", (clean_key,))
    key_row = c.fetchone()

    if not key_row:
        conn.close()
        return False, "كود الترخيص غير صحيح أو غير موجود بالمنظومة!", None

    now = int(time.time())

    # If already used but unpaired by admin, bind the new device.
    if key_row["is_used"] and not key_row.get("hwid") and hwid:
        username = key_row["redeemed_by"]
        c.execute("UPDATE license_keys SET hwid = ? WHERE id = ?", (str(hwid).strip(), key_row["id"]))
        c.execute("UPDATE users SET hwid = ? WHERE username = ?", (str(hwid).strip(), username))
        conn.commit()
        conn.close()
        return True, "تم تفعيل الكود على جهازك الجديد!", {
            "username": username, "hwid": str(hwid).strip()
        }

    # If already used, check if the same device is attempting to log in again
    if key_row["is_used"]:
        if hwid and key_row["hwid"] == str(hwid).strip():
            username = key_row["redeemed_by"]
            c.execute("SELECT * FROM users WHERE username = ?", (username,))
            u_row = c.fetchone()
            if u_row and u_row["is_active"]:
                if u_row["expires_at"] and now > u_row["expires_at"]:
                    conn.close()
                    return False, "انتهت صلاحية اشتراك هذا الترخيص! تواصل مع الإدارة: @v.s.o.3", None
                token = secrets.token_hex(24)
                c.execute("INSERT INTO sessions (token, username, role, created_at, expires_at) VALUES (?, ?, 'user', ?, ?)",
                          (token, username, now, now + SESSION_TTL))
                conn.commit()
                conn.close()
                return True, "تم تسجيل الدخول بالترخيص المرتبط بنجاح!", {
                    "username": username,
                    "token": token,
                    "expires_at": u_row["expires_at"],
                    "notes": u_row["notes"],
                    "hwid": hwid
                }
        conn.close()
        return False, "كود الترخيص هذا تم تفعيله مسبقاً على جهاز آخر ولا يمكن استخدامه مجدداً! تواصل مع المطور: @v.s.o.3", None

    days = int(key_row["days"])
    expires_at = (now + (days * 86400)) if days > 0 else None

    # Determine unique username
    base_user = ""
    if requested_username and requested_username.strip():
        base_user = requested_username.strip().lower()
        base_user = re.sub(r'[^a-zA-Z0-9_\u0600-\u06FF]', '', base_user)
    if not base_user:
        rand_suffix = secrets.token_hex(2)
        base_user = f"frok_{rand_suffix}"

    username = base_user
    counter = 1
    while True:
        c.execute("SELECT id FROM users WHERE username = ?", (username,))
        if not c.fetchone():
            break
        username = f"{base_user}_{counter}"
        counter += 1

    random_pw = secrets.token_hex(16)
    pw_hash = hash_pw(random_pw)
    bound_hwid = str(hwid).strip() if hwid else None
    notes = key_row["notes"] or f"مفعل عبر كود الترخيص: {clean_key}"

    # Insert new user
    c.execute("""
    INSERT INTO users (username, password_hash, created_at, expires_at, is_active, hwid, notes)
    VALUES (?, ?, ?, ?, 1, ?, ?)
    """, (username, pw_hash, now, expires_at, bound_hwid, notes))

    # Mark key as used
    c.execute("""
    UPDATE license_keys 
    SET is_used = 1, redeemed_by = ?, redeemed_at = ?, hwid = ?
    WHERE id = ?
    """, (username, now, bound_hwid, key_row["id"]))

    # Generate session token
    token = secrets.token_hex(24)
    c.execute("INSERT INTO sessions (token, username, role, created_at, expires_at) VALUES (?, ?, 'user', ?, ?)",
              (token, username, now, now + SESSION_TTL))

    conn.commit()
    conn.close()

    return True, "تم تفعيل كود الترخيص بنجاح!", {
        "username": username,
        "token": token,
        "expires_at": expires_at,
        "notes": notes,
        "hwid": bound_hwid
    }

def verify_license_key(key_code: str, hwid: str) -> dict:
    """Check if a previously-activated license key is still valid for the given HWID.

    Called by the remote server's /api/license/verify endpoint.
    Returns a dict with "ok", optional "expires_at", "days_left", "error".
    """
    clean_key = (key_code or "").strip().upper()
    hwid = (hwid or "").strip()
    if not clean_key or not hwid:
        return {"ok": False, "error": "key and hwid required"}

    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT * FROM license_keys WHERE key_code = ?", (clean_key,))
    key_row = c.fetchone()

    if not key_row or not key_row["is_used"]:
        conn.close()
        return {"ok": False, "error": "invalid_key"}

    if not key_row.get("hwid"):
        conn.close()
        return {"ok": False, "error": "device_unpaired"}
    if key_row["hwid"] != hwid:
        conn.close()
        return {"ok": False, "error": "hwid_mismatch"}

    # Look up the associated user account
    username = key_row["redeemed_by"]
    c.execute("SELECT is_active, expires_at FROM users WHERE username = ?", (username,))
    u_row = c.fetchone()
    conn.close()

    if not u_row or not u_row["is_active"]:
        return {"ok": False, "error": "account_inactive"}

    now = int(time.time())
    expires_at = u_row["expires_at"]
    if expires_at and now > expires_at:
        return {"ok": False, "error": "expired"}

    days_left: int | str
    if expires_at is None:
        days_left = "مدى الحياة"
    else:
        days_left = max(0, int((expires_at - now) / 86400))

    return {"ok": True, "expires_at": expires_at, "days_left": days_left}


# Initialize on import
init_db()
