"""
Database manager for FROK Cloud Licensing.
Supports SQLite out of the box with zero external DB dependencies.
"""
import sqlite3
import os
import secrets
import string
from datetime import datetime, timedelta
from pathlib import Path

DB_FILE = Path(os.getenv("DB_PATH", Path(__file__).resolve().parent / "frok_licenses.db"))

def get_connection():
    conn = sqlite3.connect(str(DB_FILE))
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_connection()
    c = conn.cursor()
    c.execute("""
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
    c.execute("""
        CREATE TABLE IF NOT EXISTS admin_tokens (
            token TEXT PRIMARY KEY,
            created_at TEXT NOT NULL
        )
    """)
    conn.commit()
    conn.close()

def _random_code(length=4):
    chars = string.ascii_uppercase + string.digits
    # Remove ambiguous characters
    for bad in "0O1I":
        chars = chars.replace(bad, "")
    return "".join(secrets.choice(chars) for _ in range(length))

def generate_key(days: int = 30, notes: str = "") -> str:
    conn = get_connection()
    c = conn.cursor()
    
    # Format: FROK-2026-XXXX-XXXX-30D
    part1 = _random_code(4)
    part2 = _random_code(4)
    tag = "LIFE" if days >= 9999 else f"{days}D"
    key_code = f"FROK-2026-{part1}-{part2}-{tag}"
    
    now = datetime.now().isoformat()
    c.execute("""
        INSERT INTO licenses (key_code, days, notes, is_active, is_used, created_at)
        VALUES (?, ?, ?, 1, 0, ?)
    """, (key_code, days, notes, now))
    conn.commit()
    conn.close()
    return key_code

def generate_multiple_keys(count: int, days: int = 30, notes: str = "") -> list:
    keys = []
    for _ in range(count):
        k = generate_key(days, notes)
        keys.append(k)
    return keys

def list_keys() -> list:
    conn = get_connection()
    c = conn.cursor()
    c.execute("SELECT * FROM licenses ORDER BY id DESC")
    rows = c.fetchall()
    
    now = datetime.now()
    results = []
    for r in rows:
        d = dict(r)
        
        # Calculate status
        if not d["is_active"]:
            d["status"] = "banned"
            d["status_label"] = "معطل / محظور"
        elif not d["is_used"]:
            d["status"] = "ready"
            d["status_label"] = "جاهز للاستخدام"
        else:
            # Check expiration
            exp = datetime.fromisoformat(d["expires_at"]) if d["expires_at"] else None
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
        
    conn.close()
    return results

def activate_license(key_code: str, hwid: str, device_name: str = "") -> tuple[bool, str, dict]:
    key_code = (key_code or "").strip().upper()
    hwid = (hwid or "").strip()
    
    if not key_code:
        return False, "يرجى إدخال كود الترخيص", {}
    if not hwid:
        return False, "معرف الجهاز (HWID) مفقود", {}

    conn = get_connection()
    c = conn.cursor()
    c.execute("SELECT * FROM licenses WHERE key_code = ?", (key_code,))
    row = c.fetchone()
    
    if not row:
        conn.close()
        return False, "كود الترخيص غير صحيح أو غير موجود في النظام", {}
        
    lic = dict(row)
    
    if not lic["is_active"]:
        conn.close()
        return False, "تم إيقاف هذا الترخيص من قبل الإدارة", {}

    now = datetime.now()
    
    # First time activation
    if not lic["is_used"]:
        days = lic["days"]
        if days >= 9999:
            expires_at = (now + timedelta(days=36500)).isoformat()
        else:
            expires_at = (now + timedelta(days=days)).isoformat()
            
        c.execute("""
            UPDATE licenses
            SET is_used = 1, hwid = ?, device_name = ?, activated_at = ?, expires_at = ?
            WHERE id = ?
        """, (hwid, device_name, now.isoformat(), expires_at, lic["id"]))
        conn.commit()
        conn.close()
        
        return True, "تم تفعيل الترخيص بنجاح!", {
            "key_code": key_code,
            "days": days,
            "expires_at": expires_at,
            "days_left": days if days < 9999 else "مدى الحياة"
        }

    # Already activated: Check HWID device lock
    if lic["hwid"] and lic["hwid"] != hwid:
        conn.close()
        return False, "هذا الكود مفعل مسبقاً على جهاز آخر! اتصل بالدعم لإعادة ضبط الجهاز.", {}

    # Check expiration
    exp = datetime.fromisoformat(lic["expires_at"]) if lic["expires_at"] else None
    if exp and now > exp:
        conn.close()
        return False, "انتهت فترة صلاحية هذا الترخيص! يرجى التجديد للمتابعة.", {}

    days_left = (exp - now).days if exp else 9999
    conn.close()
    return True, "الترخيص نشط ومقترن بجهازك!", {
        "key_code": key_code,
        "expires_at": lic["expires_at"],
        "days_left": days_left
    }

def verify_license(key_code: str, hwid: str) -> tuple[bool, str, dict]:
    key_code = (key_code or "").strip().upper()
    hwid = (hwid or "").strip()

    conn = get_connection()
    c = conn.cursor()
    c.execute("SELECT * FROM licenses WHERE key_code = ?", (key_code,))
    row = c.fetchone()
    
    if not row:
        conn.close()
        return False, "الترخيص غير موجود", {}

    lic = dict(row)
    conn.close()
    
    if not lic["is_active"]:
        return False, "تم حظر هذا الترخيص من قبل الإدارة", {}

    if not lic["is_used"]:
        return False, "الكود لم يتم تفعيله بعد", {}

    if lic["hwid"] and lic["hwid"] != hwid:
        return False, "الجهاز غير متطابق مع الترخيص", {}

    now = datetime.now()
    exp = datetime.fromisoformat(lic["expires_at"]) if lic["expires_at"] else None
    if exp and now > exp:
        return False, "انتهت صلاحية الترخيص", {}

    days_left = (exp - now).days if exp else 9999
    return True, "الترخيص صالح ونشط", {
        "key_code": key_code,
        "expires_at": lic["expires_at"],
        "days_left": days_left
    }

def toggle_key(key_id: int, is_active: bool):
    conn = get_connection()
    c = conn.cursor()
    c.execute("UPDATE licenses SET is_active = ? WHERE id = ?", (1 if is_active else 0, key_id))
    conn.commit()
    conn.close()

def reset_key_hwid(key_id: int):
    conn = get_connection()
    c = conn.cursor()
    c.execute("UPDATE licenses SET hwid = NULL, device_name = NULL WHERE id = ?", (key_id,))
    conn.commit()
    conn.close()

def delete_key(key_id: int):
    conn = get_connection()
    c = conn.cursor()
    c.execute("DELETE FROM licenses WHERE id = ?", (key_id,))
    conn.commit()
    conn.close()

def get_stats() -> dict:
    conn = get_connection()
    c = conn.cursor()
    c.execute("SELECT COUNT(*) FROM licenses")
    total = c.fetchone()[0]
    
    c.execute("SELECT COUNT(*) FROM licenses WHERE is_active = 1 AND is_used = 1")
    active_used = c.fetchone()[0]
    
    c.execute("SELECT COUNT(*) FROM licenses WHERE is_active = 1 AND is_used = 0")
    ready = c.fetchone()[0]
    
    c.execute("SELECT COUNT(*) FROM licenses WHERE is_active = 0")
    banned = c.fetchone()[0]
    
    conn.close()
    return {
        "total": total,
        "active": active_used,
        "ready": ready,
        "banned": banned
    }
