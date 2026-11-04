import re
"""
frok_cloud_license.py
Client-side cloud license manager connecting to Render server:
https://frok-cloud-auth.onrender.com
"""
import os
import json
import uuid
import hashlib
import subprocess
import urllib.request
import urllib.error
from pathlib import Path

CLOUD_SERVER_URL = os.getenv("FROK_CLOUD_URL", "https://frok-cloud-auth.onrender.com").rstrip("/")
LICENSE_FILE = Path(__file__).resolve().parent / "workspace" / "license.json"

def get_machine_hwid() -> str:
    try:
        cmd = 'reg query HKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\Cryptography /v MachineGuid'
        out = subprocess.check_output(cmd, shell=True, stderr=subprocess.DEVNULL).decode()
        for line in out.splitlines():
            if 'MachineGuid' in line:
                return line.split()[-1].strip()
    except Exception:
        pass
    mac = uuid.getnode()
    return hashlib.sha256(str(mac).encode()).hexdigest()[:32]

def get_saved_license() -> dict:
    if LICENSE_FILE.exists():
        try:
            return json.loads(LICENSE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}

def save_license(data: dict):
    try:
        LICENSE_FILE.parent.mkdir(parents=True, exist_ok=True)
        LICENSE_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass

def clear_license():
    try:
        if LICENSE_FILE.exists():
            LICENSE_FILE.unlink()
    except Exception:
        pass

def activate(key_code: str, device_name: str = "") -> tuple[bool, str, dict]:
    key_code = (key_code or "").strip().upper()
    if not key_code:
        return False, "يرجى إدخال كود الترخيص", {}
        
    hwid = get_machine_hwid()
    payload = json.dumps({
        "key": key_code,
        "hwid": hwid,
        "device_name": device_name or os.environ.get("COMPUTERNAME", "Windows PC")
    }).encode("utf-8")
    
    url = f"{CLOUD_SERVER_URL}/api/license/activate"
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if data.get("ok"):
                save_license({
                    "key_code": key_code,
                    "hwid": hwid,
                    "expires_at": data.get("expires_at"),
                    "days_left": data.get("days_left")
                })
                return True, data.get("message", "تم تفعيل الترخيص بنجاح!"), data
            return False, data.get("message", "فشل التفعيل"), {}
    except urllib.error.HTTPError as e:
        try:
            err_data = json.loads(e.read().decode("utf-8"))
            msg = err_data.get("detail") or err_data.get("error") or str(e)
        except Exception:
            msg = str(e)
        return False, msg, {}
    except Exception as e:
        return False, f"تعذر الاتصال بسيرفر التراخيص: {e}", {}

def check_status() -> dict:
    lic = get_saved_license()
    if not lic or not lic.get("key_code"):
        return {"licensed": False, "reason": "no_license"}
        
    key_code = lic["key_code"]
    hwid = get_machine_hwid()
    
    payload = json.dumps({"key": key_code, "hwid": hwid}).encode("utf-8")
    url = f"{CLOUD_SERVER_URL}/api/license/verify"
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if data.get("ok"):
                lic["expires_at"] = data.get("expires_at")
                lic["days_left"] = data.get("days_left")
                save_license(lic)
                return {
                    "licensed": True,
                    "key_code": key_code,
                    "days_left": data.get("days_left"),
                    "expires_at": data.get("expires_at")
                }
            else:
                clear_license()
                return {"licensed": False, "reason": data.get("error", "invalid")}
    except urllib.error.HTTPError as e:
        try:
            err_data = json.loads(e.read().decode("utf-8"))
            msg = err_data.get("detail") or err_data.get("error") or str(e)
        except Exception:
            msg = str(e)
        clear_license()
        return {"licensed": False, "reason": msg}
    except Exception:
        # In case of temporary network timeout, allow cached license
        return {
            "licensed": True,
            "offline": True,
            "key_code": key_code,
            "days_left": lic.get("days_left")
        }


CURRENT_APP_VERSION = "2.2.0"

def parse_version(v_str: str) -> tuple:
    nums = re.findall(r'\d+', v_str or "")
    return tuple(int(x) for x in nums) if nums else (0, 0, 0)

def check_for_updates() -> dict:
    url = f"{CLOUD_SERVER_URL}/api/app/version"
    req = urllib.request.Request(url, headers={
        "User-Agent": "FROK-Studio-App",
        "X-App-Version": CURRENT_APP_VERSION,
    })
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if data.get("ok"):
                latest_v = data.get("latest_version", CURRENT_APP_VERSION)
                # يعتمد على السيرفر فقط — لو السيرفر قال في تحديث نثق فيه
                # الشرط الوحيد: النسخة الجديدة لازم تكون أكبر من الحالية
                # (يمنع إظهار تحديث للمستخدم اللي عنده نفس الإصدار أو أحدث)
                is_newer = parse_version(latest_v) > parse_version(CURRENT_APP_VERSION)
                update_available = is_newer
                return {
                    "update_available": update_available,
                    "current_version": CURRENT_APP_VERSION,
                    "latest_version": latest_v,
                    "download_url": data.get("download_url", ""),
                    "release_notes": data.get("release_notes", ""),
                    "is_mandatory": data.get("is_mandatory", False) and update_available,
                }
    except Exception:
        pass
    return {
        "update_available": False,
        "current_version": CURRENT_APP_VERSION,
        "is_mandatory": False,
    }
