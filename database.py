"""
Database manager for FROK Cloud Licensing & Auto-Updates.
Supports PostgreSQL (Neon, Supabase, Render PostgreSQL via DATABASE_URL)
and falls back to SQLite seamlessly for local development or simple setups.
Also includes full Backup & Restore (JSON) functionality.
"""
import sqlite3
import os
import re
import secrets
import string
from datetime import datetime, timedelta
from pathlib import Path

# PostgreSQL or SQLite determination
def _load_env_files():
    base = Path(__file__).resolve().parent
    for fname in [".env.local", ".env"]:
        p = base / fname
        if p.exists():
            try:
                for line in p.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        k, v = line.split("=", 1)
                        k = k.strip()
                        v = v.strip().strip("'\"")
                        if k and k not in os.environ:
                            os.environ[k] = v
            except Exception:
                pass

_load_env_files()

# License authorities: keys are namespaced so FROK codes cannot open Fropaz and vice versa.
KEY_PREFIXES = {"frok": "FROK", "fropaz": "FROPAZ"}

def key_source(key_code: str) -> str:
    return "fropaz" if str(key_code or "").upper().startswith("FROPAZ-") else "frok"

def days_left_for(exp_str) -> int | str:
    if not exp_str:
        return "مدى الحياة"
    try:
        return max(0, (datetime.fromisoformat(exp_str) - datetime.now()).days)
    except Exception:
        return "مدى الحياة"

def platform_of(entry: dict) -> str:
    notes = str((entry or {}).get("notes") or "").upper()
    device = str((entry or {}).get("device_name") or "")
    if "[MOBILE]" in notes or re.search(r"android|iphone|ios|mobile", device, re.I):
        return "mobile"
    if "[PC]" in notes or re.search(r"windows|desktop|pc", device, re.I):
        return "pc"
    return "all"

DATABASE_URL = os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL")
if DATABASE_URL and DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

DB_FILE = Path(os.getenv("DB_PATH", Path(__file__).resolve().parent / "frok_licenses.db"))

def is_postgres():
    return bool(DATABASE_URL)

def get_connection():
    if is_postgres():
        try:
            import psycopg2
            from psycopg2.extras import RealDictCursor
            conn = psycopg2.connect(DATABASE_URL)
            return conn, True
        except Exception as e:
            print(f"[DB Warning] Could not connect to Postgres ({e}), falling back to SQLite.")
    
    conn = sqlite3.connect(str(DB_FILE), timeout=30.0)
    conn.row_factory = sqlite3.Row
    return conn, False

class DB:
    def __init__(self):
        self.conn, self.is_pg = get_connection()
        if self.is_pg:
            from psycopg2.extras import RealDictCursor
            self.cursor = self.conn.cursor(cursor_factory=RealDictCursor)
        else:
            self.cursor = self.conn.cursor()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type is None:
            self.conn.commit()
        else:
            self.conn.rollback()
        self.cursor.close()
        self.conn.close()

    def query(self, sql: str, params: tuple = ()):
        if self.is_pg:
            sql = sql.replace("?", "%s")
        self.cursor.execute(sql, params)
        return self.cursor

    def fetchone(self):
        row = self.cursor.fetchone()
        return dict(row) if row else None

    def fetchall(self):
        rows = self.cursor.fetchall()
        return [dict(r) for r in rows] if rows else []

def init_db():
    with DB() as db:
        if db.is_pg:
            db.query("""
                CREATE TABLE IF NOT EXISTS licenses (
                    id SERIAL PRIMARY KEY,
                    key_code TEXT UNIQUE NOT NULL,
                    days INTEGER NOT NULL,
                    notes TEXT,
                    hwid TEXT,
                    device_name TEXT,
                    is_active INTEGER DEFAULT 1,
                    is_used INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    activated_at TEXT,
                    expires_at TEXT
                )
            """)
            db.query("""
                CREATE TABLE IF NOT EXISTS app_updates (
                    id INTEGER PRIMARY KEY,
                    version TEXT NOT NULL,
                    download_url TEXT NOT NULL,
                    release_notes TEXT,
                    is_mandatory INTEGER DEFAULT 0,
                    updated_at TEXT NOT NULL
                )
            """)
        else:
            db.query("""
                CREATE TABLE IF NOT EXISTS licenses (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    key_code TEXT UNIQUE NOT NULL,
                    days INTEGER NOT NULL,
                    notes TEXT,
                    hwid TEXT,
                    device_name TEXT,
                    is_active INTEGER DEFAULT 1,
                    is_used INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    activated_at TEXT,
                    expires_at TEXT
                )
            """)
            db.query("""
                CREATE TABLE IF NOT EXISTS app_updates (
                    id INTEGER PRIMARY KEY,
                    version TEXT NOT NULL,
                    download_url TEXT NOT NULL,
                    release_notes TEXT,
                    is_mandatory INTEGER DEFAULT 0,
                    updated_at TEXT NOT NULL
                )
            """)

        # Set default version 2.1.0 if not exists
        db.query("SELECT COUNT(*) AS cnt FROM app_updates")
        row = db.fetchone()
        cnt = list(row.values())[0] if row else 0
        if cnt == 0:
            db.query("""
                INSERT INTO app_updates (id, version, download_url, release_notes, is_mandatory, updated_at)
                VALUES (1, '9.0.0', '', 'الإصدار الأولي المستقر مع درع الحماية السحابي', 0, ?)
            """, (datetime.now().isoformat(),))

def _random_code(length=4):
    chars = string.ascii_uppercase + string.digits
    for bad in "0O1I":
        chars = chars.replace(bad, "")
    return "".join(secrets.choice(chars) for _ in range(length))

def generate_key(days: int = 30, notes: str = "", prefix: str = "FROK", platform: str = "all") -> str:
    part1 = _random_code(4)
    part2 = _random_code(4)
    tag = "LIFE" if days >= 9999 else f"{days}D"
    authority = KEY_PREFIXES.get(str(prefix or "frok").lower(), "FROK")
    key_code = f"{authority}-2026-{part1}-{part2}-{tag}"
    platform_tag = {"mobile": "[MOBILE]", "pc": "[PC]"}.get(str(platform or "all").lower(), "")
    stored_notes = f"{platform_tag} {notes or ''}".strip()
    now = datetime.now().isoformat()
    with DB() as db:
        db.query("""
            INSERT INTO licenses (key_code, days, notes, is_active, is_used, created_at)
            VALUES (?, ?, ?, 1, 0, ?)
        """, (key_code, days, stored_notes, now))
    return key_code

def generate_multiple_keys(count: int, days: int = 30, notes: str = "", prefix: str = "FROK", platform: str = "all") -> list:
    keys = []
    for _ in range(count):
        keys.append(generate_key(days, notes, prefix=prefix, platform=platform))
    return keys

def set_key_platform(key_id: int, platform: str) -> None:
    tag = {"mobile": "[MOBILE]", "pc": "[PC]"}.get(str(platform or "all").lower(), "")
    with DB() as db:
        db.query("SELECT notes FROM licenses WHERE id = ?", (key_id,))
        row = db.fetchone()
        old = str((row or {}).get("notes") or "")
        old = re.sub(r"^\[(?:MOBILE|PC)\]\s*", "", old, flags=re.I)
        db.query("UPDATE licenses SET notes = ? WHERE id = ?", (f"{tag} {old}".strip(), key_id))

def list_keys() -> list:
    with DB() as db:
        db.query("SELECT * FROM licenses ORDER BY id DESC")
        rows = db.fetchall()
    now = datetime.now()
    results = []
    for d in rows:
        d["source"] = key_source(d.get("key_code"))
        d["platform"] = platform_of(d)
        if not d.get("is_active"):
            d["status"] = "banned"
            d["status_label"] = "معطل / محظور"
        elif not d.get("is_used"):
            d["status"] = "ready"
            d["status_label"] = "جاهز للاستخدام"
        else:
            exp_str = d.get("expires_at")
            exp = datetime.fromisoformat(exp_str) if exp_str else None
            if exp and now > exp:
                d["status"] = "expired"
                d["status_label"] = "منتهي الصلاحية"
            else:
                d["status"] = "active"
                d["status_label"] = "نشط ومفعل"
                if exp:
                    diff = exp - now
                    d["days_left"] = max(0, diff.days)
                else:
                    d["days_left"] = 9999
        results.append(d)
    return results

def activate_license(key_code: str, hwid: str, device_name: str = "", app: str = "frok") -> tuple[bool, str, dict]:
    key_code = (key_code or "").strip().upper()
    hwid = (hwid or "").strip()
    if not key_code:
        return False, "يرجى إدخال كود الترخيص", {}
    expected = KEY_PREFIXES.get(str(app or "frok").lower(), "FROK")
    if not key_code.startswith(expected + "-"):
        other = "FROK" if expected == "FROPAZ" else "FROPAZ"
        return False, f"هذا الكود خاص بتطبيق {other} ولا يعمل في {expected}", {}
    if not hwid:
        return False, "معرف الجهاز (HWID) مفقود", {}

    with DB() as db:
        db.query("SELECT * FROM licenses WHERE key_code = ?", (key_code,))
        lic = db.fetchone()
        if not lic:
            return False, "كود الترخيص غير صحيح أو غير موجود في النظام", {}
        if not lic["is_active"]:
            return False, "تم إيقاف هذا الترخيص من قبل الإدارة", {}

        now = datetime.now()
        if not lic["is_used"]:
            days = lic["days"]
            if days >= 9999:
                expires_at = (now + timedelta(days=36500)).isoformat()
            else:
                expires_at = (now + timedelta(days=days)).isoformat()
            db.query("""
                UPDATE licenses
                SET is_used = 1, hwid = ?, device_name = ?, activated_at = ?, expires_at = ?
                WHERE id = ?
            """, (hwid, device_name, now.isoformat(), expires_at, lic["id"]))
            return True, "تم تفعيل الترخيص بنجاح!", {
                "key_code": key_code,
                "days": days,
                "expires_at": expires_at,
                "days_left": days if days < 9999 else "مدى الحياة"
            }

        if lic.get("hwid") and lic["hwid"] != hwid:
            return False, "هذا الكود مفعل مسبقاً على جهاز آخر! اتصل بالدعم لإعادة ضبط الجهاز.", {}

        # After an admin unpair the device is NULL. Re-activating binds the new
        # device and shows its real HWID in the dashboard again.
        if not lic.get("hwid"):
            db.query("""
                UPDATE licenses
                SET hwid = ?, device_name = ?, activated_at = ?
                WHERE id = ?
            """, (hwid, device_name, now.isoformat(), lic["id"]))
            return True, "تم تفعيل الترخيص على جهازك الجديد!", {
                "key_code": key_code,
                "days": lic["days"],
                "expires_at": lic.get("expires_at"),
                "days_left": days_left_for(lic.get("expires_at"))
            }

        exp = datetime.fromisoformat(lic["expires_at"]) if lic.get("expires_at") else None
        if exp and now > exp:
            return False, "انتهت فترة صلاحية هذا الترخيص! يرجى التجديد للمتابعة.", {}

        days_left = (exp - now).days if exp else 9999
        return True, "الترخيص نشط ومقترن بجهازك!", {
            "key_code": key_code,
            "expires_at": lic["expires_at"],
            "days_left": days_left
        }

def verify_license(key_code: str, hwid: str, app: str = "frok") -> tuple[bool, str, dict]:
    key_code = (key_code or "").strip().upper()
    hwid = (hwid or "").strip()
    expected = KEY_PREFIXES.get(str(app or "frok").lower(), "FROK")
    if not key_code.startswith(expected + "-"):
        return False, f"الكود لا يخص هذا التطبيق ({expected})", {}
    with DB() as db:
        db.query("SELECT * FROM licenses WHERE key_code = ?", (key_code,))
        lic = db.fetchone()
    if not lic:
        return False, "الترخيص غير موجود", {}
    if not lic["is_active"]:
        return False, "تم حظر هذا الترخيص من قبل الإدارة", {}
    if not lic["is_used"]:
        return False, "الكود لم يتم تفعيله بعد", {}
    if not lic.get("hwid"):
        return False, "تم فك اقتران الجهاز — يرجى إعادة التفعيل", {}
    if lic["hwid"] != hwid:
        return False, "الجهاز غير متطابق مع الترخيص", {}
    now = datetime.now()
    exp = datetime.fromisoformat(lic["expires_at"]) if lic.get("expires_at") else None
    if exp and now > exp:
        return False, "انتهت صلاحية الترخيص", {}
    days_left = (exp - now).days if exp else 9999
    return True, "الترخيص صالح ونشط", {
        "key_code": key_code,
        "expires_at": lic["expires_at"],
        "days_left": days_left
    }

def toggle_key(key_id: int, is_active: bool):
    with DB() as db:
        db.query("UPDATE licenses SET is_active = ? WHERE id = ?", (1 if is_active else 0, key_id))

def reset_key_hwid(key_id: int):
    with DB() as db:
        db.query("UPDATE licenses SET hwid = NULL, device_name = NULL WHERE id = ?", (key_id,))

def delete_key(key_id: int):
    with DB() as db:
        db.query("DELETE FROM licenses WHERE id = ?", (key_id,))

def get_stats() -> dict:
    with DB() as db:
        db.query("SELECT COUNT(*) AS total FROM licenses")
        r_total = db.fetchone()
        total = list(r_total.values())[0] if r_total else 0

        db.query("SELECT COUNT(*) AS active FROM licenses WHERE is_active = 1 AND is_used = 1")
        r_active = db.fetchone()
        active_used = list(r_active.values())[0] if r_active else 0

        db.query("SELECT COUNT(*) AS ready FROM licenses WHERE is_active = 1 AND is_used = 0")
        r_ready = db.fetchone()
        ready = list(r_ready.values())[0] if r_ready else 0

        db.query("SELECT COUNT(*) AS banned FROM licenses WHERE is_active = 0")
        r_banned = db.fetchone()
        banned = list(r_banned.values())[0] if r_banned else 0

        db.query("SELECT key_code, notes FROM licenses")
        all_rows = db.fetchall()

    frok_count = sum(1 for r in all_rows if key_source(r.get("key_code")) == "frok")
    fropaz_count = sum(1 for r in all_rows if key_source(r.get("key_code")) == "fropaz")
    mobile_count = sum(1 for r in all_rows if platform_of(r) == "mobile")
    pc_count = sum(1 for r in all_rows if platform_of(r) == "pc")

    return {
        "total": total,
        "active": active_used,
        "ready": ready,
        "banned": banned,
        "frok": frok_count,
        "fropaz": fropaz_count,
        "mobile": mobile_count,
        "pc": pc_count,
        "is_postgres": is_postgres()
    }

# =========================================================
# App Auto-Updates Management
# =========================================================
def get_latest_version() -> dict:
    with DB() as db:
        db.query("SELECT * FROM app_updates WHERE id = 1")
        row = db.fetchone()
    if row:
        return row
    return {
        "version": "9.0.0",
        "download_url": "",
        "release_notes": "الإصدار الأولي المستقر",
        "is_mandatory": 0,
        "updated_at": datetime.now().isoformat()
    }

def set_latest_version(version: str, download_url: str, release_notes: str = "", is_mandatory: bool = False) -> dict:
    now = datetime.now().isoformat()
    mand_val = 1 if is_mandatory else 0
    with DB() as db:
        db.query("SELECT COUNT(*) AS cnt FROM app_updates WHERE id = 1")
        row = db.fetchone()
        cnt = list(row.values())[0] if row else 0
        if cnt > 0:
            db.query("""
                UPDATE app_updates
                SET version = ?, download_url = ?, release_notes = ?, is_mandatory = ?, updated_at = ?
                WHERE id = 1
            """, (version.strip(), download_url.strip(), release_notes.strip(), mand_val, now))
        else:
            db.query("""
                INSERT INTO app_updates (id, version, download_url, release_notes, is_mandatory, updated_at)
                VALUES (1, ?, ?, ?, ?, ?)
            """, (version.strip(), download_url.strip(), release_notes.strip(), mand_val, now))
    return {
        "version": version.strip(),
        "download_url": download_url.strip(),
        "release_notes": release_notes.strip(),
        "is_mandatory": is_mandatory,
        "updated_at": now
    }

# =========================================================
# Backup & Restore (JSON)
# =========================================================
def export_backup() -> dict:
    with DB() as db:
        db.query("SELECT * FROM licenses ORDER BY id ASC")
        licenses = db.fetchall()
        db.query("SELECT * FROM app_updates WHERE id = 1")
        update = db.fetchone() or {}
    return {
        "system": "FROK Cloud Licensing",
        "exported_at": datetime.now().isoformat(),
        "licenses_count": len(licenses),
        "licenses": licenses,
        "app_updates": update
    }

def import_backup(data: dict) -> dict:
    licenses = data.get("licenses", [])
    updates = data.get("app_updates", {})
    imported_count = 0
    updated_count = 0

    with DB() as db:
        for lic in licenses:
            key_code = lic.get("key_code")
            if not key_code:
                continue
            db.query("SELECT id FROM licenses WHERE key_code = ?", (key_code,))
            existing = db.fetchone()
            if existing:
                db.query("""
                    UPDATE licenses
                    SET days = ?, notes = ?, hwid = ?, device_name = ?,
                        is_active = ?, is_used = ?, activated_at = ?, expires_at = ?
                    WHERE key_code = ?
                """, (
                    lic.get("days", 30),
                    lic.get("notes", ""),
                    lic.get("hwid"),
                    lic.get("device_name"),
                    1 if lic.get("is_active", 1) else 0,
                    1 if lic.get("is_used", 0) else 0,
                    lic.get("activated_at"),
                    lic.get("expires_at"),
                    key_code
                ))
                updated_count += 1
            else:
                db.query("""
                    INSERT INTO licenses (key_code, days, notes, hwid, device_name, is_active, is_used, created_at, activated_at, expires_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    key_code,
                    lic.get("days", 30),
                    lic.get("notes", ""),
                    lic.get("hwid"),
                    lic.get("device_name"),
                    1 if lic.get("is_active", 1) else 0,
                    1 if lic.get("is_used", 0) else 0,
                    lic.get("created_at") or datetime.now().isoformat(),
                    lic.get("activated_at"),
                    lic.get("expires_at")
                ))
                imported_count += 1

    if updates and updates.get("version"):
        set_latest_version(
            version=updates.get("version", "2.1.0"),
            download_url=updates.get("download_url", ""),
            release_notes=updates.get("release_notes", ""),
            is_mandatory=bool(updates.get("is_mandatory", 0))
        )

    return {
        "ok": True,
        "imported": imported_count,
        "updated": updated_count,
        "total": imported_count + updated_count
    }
