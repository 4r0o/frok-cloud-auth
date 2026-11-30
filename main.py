"""
FROK Studio Cloud Licensing & Auto-Update Server
Built for Render.com free deployment.
Provides a REST API for FROK Studio Desktop + Web Dashboard for Admin.
"""
import os
import secrets
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, HTTPException, Header, Depends
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import database

# Initialize Database on startup
database.init_db()

app = FastAPI(title="FROK Cloud Licensing System", version="2.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "frok2026")
ACTIVE_ADMIN_SESSIONS = set()

# Models
class AdminLoginReq(BaseModel):
    password: str

class GenerateKeysReq(BaseModel):
    days: int = 30
    notes: Optional[str] = ""
    count: int = 1
    app: Optional[str] = "frok"
    platform: Optional[str] = "all"

class KeyActionReq(BaseModel):
    id: int
    active: Optional[bool] = None

class ActivateReq(BaseModel):
    key: str
    hwid: str
    device_name: Optional[str] = ""
    app: Optional[str] = "frok"

class VerifyReq(BaseModel):
    key: str
    hwid: str
    app: Optional[str] = "frok"

class PlatformReq(BaseModel):
    id: int
    platform: str

class UpdateConfigReq(BaseModel):
    version: str
    download_url: str
    release_notes: Optional[str] = ""
    is_mandatory: Optional[bool] = False

# Helper to verify Admin token
def verify_admin(x_admin_token: Optional[str] = Header(None)):
    if not x_admin_token or x_admin_token not in ACTIVE_ADMIN_SESSIONS:
        raise HTTPException(status_code=401, detail="غير مصرح - يرجى تسجيل الدخول كمسؤول")
    return True

# =========================================================
# Public Licensing & Auto-Update API (Called by Desktop App)
# =========================================================

@app.post("/api/license/activate")
def api_activate_license(req: ActivateReq):
    ok, msg, data = database.activate_license(req.key, req.hwid, req.device_name or "", req.app or "frok")
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"ok": True, "message": msg, **data}

@app.post("/api/license/verify")
def api_verify_license(req: VerifyReq):
    ok, msg, data = database.verify_license(req.key, req.hwid, req.app or "frok")
    if not ok:
        return JSONResponse(status_code=403, content={"ok": False, "error": msg})
    return {"ok": True, "message": msg, **data}

@app.get("/api/app/version")
def api_get_app_version():
    """Public endpoint for FROK Studio Desktop to check for updates."""
    info = database.get_latest_version()
    return {
        "ok": True,
        "latest_version": info["version"],
        "download_url": info["download_url"],
        "release_notes": info["release_notes"],
        "is_mandatory": bool(info["is_mandatory"]),
        "updated_at": info["updated_at"]
    }

# =========================================================
# Admin Panel API
# =========================================================

@app.post("/api/admin/login")
def api_admin_login(req: AdminLoginReq):
    if req.password != ADMIN_PASSWORD:
        raise HTTPException(status_code=401, detail="كلمة مرور المسؤول غير صحيحة")
    token = secrets.token_hex(24)
    ACTIVE_ADMIN_SESSIONS.add(token)
    return {"ok": True, "token": token, "message": "تم تسجيل الدخول بنجاح"}

@app.get("/api/admin/stats")
def api_admin_stats(auth: bool = Depends(verify_admin)):
    return {"ok": True, "stats": database.get_stats()}

@app.get("/api/admin/keys")
def api_admin_list_keys(auth: bool = Depends(verify_admin)):
    return {"ok": True, "keys": database.list_keys()}

@app.post("/api/admin/keys/generate")
def api_admin_generate_keys(req: GenerateKeysReq, auth: bool = Depends(verify_admin)):
    count = max(1, min(req.count, 50))
    keys = database.generate_multiple_keys(
        count=count, days=req.days, notes=req.notes or "",
        prefix=req.app or "frok", platform=req.platform or "all"
    )
    return {"ok": True, "keys": keys, "count": len(keys)}

@app.post("/api/admin/keys/toggle")
def api_admin_toggle_key(req: KeyActionReq, auth: bool = Depends(verify_admin)):
    if req.active is None:
        raise HTTPException(status_code=400, detail="حالة التفعيل مطلوبة")
    database.toggle_key(req.id, req.active)
    return {"ok": True, "message": "تم تحديث حالة الترخيص"}

@app.post("/api/admin/keys/reset-hwid")
def api_admin_reset_hwid(req: KeyActionReq, auth: bool = Depends(verify_admin)):
    database.reset_key_hwid(req.id)
    return {"ok": True, "message": "تمت إزالة قفل الجهاز، يمكن للعميل تفعيله على جهاز جديد الآن"}

@app.post("/api/admin/keys/platform")
def api_admin_set_platform(req: PlatformReq, auth: bool = Depends(verify_admin)):
    if req.platform not in ("all", "mobile", "pc"):
        raise HTTPException(status_code=400, detail="platform must be all, mobile or pc")
    database.set_key_platform(req.id, req.platform)
    return {"ok": True, "message": "تم تحديث تصنيف الجهاز"}

@app.post("/api/admin/keys/delete")
def api_admin_delete_key(req: KeyActionReq, auth: bool = Depends(verify_admin)):
    database.delete_key(req.id)
    return {"ok": True, "message": "تم حذف الترخيص بنجاح"}

@app.get("/api/admin/updates")
def api_admin_get_updates(auth: bool = Depends(verify_admin)):
    return {"ok": True, "update": database.get_latest_version()}

@app.post("/api/admin/updates/set")
def api_admin_set_updates(req: UpdateConfigReq, auth: bool = Depends(verify_admin)):
    saved = database.set_latest_version(
        version=req.version,
        download_url=req.download_url,
        release_notes=req.release_notes or "",
        is_mandatory=bool(req.is_mandatory)
    )
    return {"ok": True, "message": "تم حفظ ونشر التحديث بنجاح!", "update": saved}

@app.get("/api/admin/backup")
def api_admin_backup(auth: bool = Depends(verify_admin)):
    return database.export_backup()

@app.post("/api/admin/restore")
def api_admin_restore(req: dict, auth: bool = Depends(verify_admin)):
    res = database.import_backup(req)
    return {"ok": True, "message": f"تم استرجاع {res['imported']} ترخيص جديد وتحديث {res['updated']} ترخيص بنجاح!", "result": res}

# =========================================================
# Admin Web Dashboard (HTML Interface)
# =========================================================

@app.get("/", response_class=HTMLResponse)
@app.get("/admin", response_class=HTMLResponse)
def serve_admin_panel():
    html_path = Path(__file__).resolve().parent / "admin.html"
    if html_path.exists():
        return html_path.read_text(encoding="utf-8")
    return "<h1>Admin Panel Not Found</h1>"

if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", 8000))
    uvicorn.run("main:app", host="0.0.0.0", port=port, reload=False)
