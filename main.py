import csv
import io
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List
from urllib.parse import quote

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent / ".env")
except ImportError:
    pass

import bcrypt
from fastapi import APIRouter, Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from starlette.middleware.sessions import SessionMiddleware

from database import SessionLocal, get_db, engine, Base
from models import ControlRegister, RegisterSnapshot, WebUser

# from fastapi.middleware.cors import CORSMiddleware
# from modbus_server import start_modbus_in_background

app = FastAPI()

MONTHLY_REPORTS_DIR = Path(__file__).resolve().parent / "monthly_reports"

SESSION_SECRET = os.environ.get(
    "WEB_SESSION_SECRET",
    "dev-insecure-change-WEB_SESSION_SECRET-in-production",
)

def _hash_password(plain: str) -> str:
    return bcrypt.hashpw(plain.encode("utf-8"), bcrypt.gensalt()).decode("ascii")


def _verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("ascii"))
    except (ValueError, TypeError):
        return False


app.add_middleware(
    SessionMiddleware,
    secret_key=SESSION_SECRET,
    max_age=86400 * 7,
    same_site="lax",
)

# app.add_middleware(
#     CORSMiddleware,
#     allow_origins=["*"],
#     allow_credentials=True,
#     allow_methods=["*"],
#     allow_headers=["*"],
# )


class DeviceCreate(BaseModel):
    name: str
    device_type: str
    status: bool = True
    value: float | None = None


class DeviceResponse(BaseModel):
    id: int
    name: str
    device_type: str
    status: bool
    value: float | None = None

    class Config:
        from_attributes = True


def _seed_web_users() -> None:
    """首次启动时创建 admin / user，密码可用环境变量覆盖。"""
    defaults = {
        "admin": os.environ.get("INIT_ADMIN_PASSWORD", "admin123"),
        "user": os.environ.get("INIT_USER_PASSWORD", "user123"),
    }
    db = SessionLocal()
    try:
        for username, raw in defaults.items():
            exists = db.query(WebUser).filter(WebUser.username == username).first()
            if exists is None:
                db.add(
                    WebUser(
                        username=username,
                        password_hash=_hash_password(raw),
                    )
                )
        db.commit()
    finally:
        db.close()


@app.on_event("startup")
async def startup_event():
    Base.metadata.create_all(bind=engine)
    MONTHLY_REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    _seed_web_users()


# 设备 Bearer：环境变量 DEVICE_BEARER_TOKEN;
DEVICE_BEARER_TOKEN = os.environ.get(
    "DEVICE_BEARER_TOKEN", "dddtestupdate"
)


def verify_bearer_token(authorization: str = Header(..., alias="Authorization")):
    """校验 Authorization: Bearer <token>，供设备上传等接口使用。"""
    parts = authorization.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise HTTPException(status_code=401, detail="Invalid auth header")
    token = parts[1]
    if token != DEVICE_BEARER_TOKEN:
        raise HTTPException(status_code=401, detail="Invalid token")
    return token


def require_web_session(request: Request) -> None:
    """网页端 Session 登录校验。"""
    if not request.session.get("authenticated"):
        raise HTTPException(status_code=401, detail="需要登录")


def require_web_session_or_device_bearer(
    request: Request,
    authorization: str | None = Header(None, alias="Authorization"),
) -> None:
    """网页 Session 或与上传接口相同的 Bearer Token（设备经 /dev/ 访问时可带此头）。"""
    if authorization:
        parts = authorization.split()
        if len(parts) == 2 and parts[0].lower() == "bearer":
            if parts[1] == DEVICE_BEARER_TOKEN:
                return
            raise HTTPException(status_code=401, detail="Invalid token")
        raise HTTPException(status_code=401, detail="Invalid auth header")
    if request.session.get("authenticated"):
        return
    raise HTTPException(status_code=401, detail="需要登录")


# 通过 nginx：/app/api/* -> 本机 /* ；/dev/* -> 本机 /* 。此处路由均不带 /app / /dev 前缀。
web_router = APIRouter()


class LoginIn(BaseModel):
    username: str
    password: str


@web_router.post("/auth/login")
def auth_login(request: Request, body: LoginIn, db: Session = Depends(get_db)):
    row = db.query(WebUser).filter(WebUser.username == body.username).first()
    if row is None or not _verify_password(body.password, row.password_hash):
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    request.session["authenticated"] = True
    request.session["username"] = row.username
    return {"ok": True}


@web_router.post("/auth/logout")
async def auth_logout(request: Request):
    request.session.clear()
    return {"ok": True}


@web_router.get("/auth/me")
async def auth_me(request: Request):
    if request.session.get("authenticated"):
        return {
            "authenticated": True,
            "username": request.session.get("username"),
        }
    raise HTTPException(status_code=401, detail="未登录")


class ChangePasswordIn(BaseModel):
    username: str
    old_password: str
    new_password: str = Field(..., min_length=6, max_length=128)


@web_router.post("/auth/change-password")
def auth_change_password(body: ChangePasswordIn, db: Session = Depends(get_db)):
    """凭用户名 + 当前密码修改，无需登录 Session。"""
    row = db.query(WebUser).filter(WebUser.username == body.username).first()
    if row is None or not _verify_password(body.old_password, row.password_hash):
        raise HTTPException(status_code=400, detail="用户名或当前密码错误")
    row.password_hash = _hash_password(body.new_password)
    db.commit()
    return {"ok": True}


# 一个模块的 16 个寄存器（0x00~0x0F）
class ModuleRegistersIn(BaseModel):
    module_id: int
    registers: List[int]  # 长度 16，对应 reg_00 ~ reg_0f


class SnapshotUploadIn(BaseModel):
    modules: List[ModuleRegistersIn]


def _upload_register_snapshots_impl(
    body: SnapshotUploadIn,
    db: Session,
):
    """一次接收所有小模块的寄存器数据，后端填入 recorded_at，批量写入。"""
    now = datetime.now(timezone.utc)
    for m in body.modules:
        if len(m.registers) != 16:
            raise HTTPException(
                status_code=400,
                detail=f"module_id {m.module_id}: registers 必须为 16 个 (0x00~0x0F)",
            )
        row = RegisterSnapshot(
            module_id=m.module_id,
            recorded_at=now,
            reg_00=m.registers[0],
            reg_01=m.registers[1],
            reg_02=m.registers[2],
            reg_03=m.registers[3],
            reg_04=m.registers[4],
            reg_05=m.registers[5],
            reg_06=m.registers[6],
            reg_07=m.registers[7],
            reg_08=m.registers[8],
            reg_09=m.registers[9],
            reg_0a=m.registers[10],
            reg_0b=m.registers[11],
            reg_0c=m.registers[12],
            reg_0d=m.registers[13],
            reg_0e=m.registers[14],
            reg_0f=m.registers[15],
        )
        db.add(row)
    db.commit()
    return {"recorded_at": now.isoformat(), "modules_count": len(body.modules)}


@app.post("/register-snapshots/upload")
def upload_register_snapshots(
    body: SnapshotUploadIn,
    token: str = Depends(verify_bearer_token),
    db: Session = Depends(get_db),
):
    """设备经 nginx /dev/ 转发到本路径；需 Bearer Token。"""
    return _upload_register_snapshots_impl(body, db)


def _snapshot_to_registers(snap: RegisterSnapshot) -> dict:
    return {
        "reg_00": snap.reg_00,
        "reg_01": snap.reg_01,
        "reg_02": snap.reg_02,
        "reg_03": snap.reg_03,
        "reg_04": snap.reg_04,
        "reg_05": snap.reg_05,
        "reg_06": snap.reg_06,
        "reg_07": snap.reg_07,
        "reg_08": snap.reg_08,
        "reg_09": snap.reg_09,
        "reg_0a": snap.reg_0a,
        "reg_0b": snap.reg_0b,
        "reg_0c": snap.reg_0c,
        "reg_0d": snap.reg_0d,
        "reg_0e": snap.reg_0e,
        "reg_0f": snap.reg_0f,
    }


@web_router.get("/register-snapshots/latest")
def get_latest_register_snapshots(
    db: Session = Depends(get_db),
    _: None = Depends(require_web_session),
):
    """返回最近一次上传时刻的所有模块寄存器数据，放在一个 JSON 里。"""
    from sqlalchemy import func

    subq = db.query(func.max(RegisterSnapshot.recorded_at)).scalar_subquery()
    rows = (
        db.query(RegisterSnapshot)
        .filter(RegisterSnapshot.recorded_at == subq)
        .order_by(RegisterSnapshot.module_id)
        .all()
    )
    if not rows:
        return {"recorded_at": None, "modules": []}
    return {
        "recorded_at": rows[0].recorded_at.isoformat(),
        "modules": [
            {"module_id": r.module_id, "registers": _snapshot_to_registers(r)}
            for r in rows
        ],
    }


def _box_config_json_path() -> Path:
    base = Path(__file__).resolve().parent / "static" / "config"
    p = base / "box_config.json"
    if p.is_file():
        return p
    return base / "box_config.example.json"


def _load_box_config_state() -> list[tuple[str, int, str, int]]:
    """与 static/config/box_config.json 中 box_config_state 一致（CSV 导出列）。"""
    path = _box_config_json_path()
    if not path.is_file():
        raise RuntimeError(
            f"缺少 box 配置: 请复制 static/config/box_config.example.json 为 box_config.json"
        )
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data.get("box_config_state") or []
    out: list[tuple[str, int, str, int]] = []
    for r in rows:
        if len(r) != 4:
            raise ValueError(f"box_config_state 每项须为 4 个元素: {r!r}")
        out.append((str(r[0]), int(r[1]), str(r[2]), int(r[3])))
    return out


BOX_CONFIG_STATE: list[tuple[str, int, str, int]] = _load_box_config_state()


def _format_state_cell(raw: int | None, decimal_places: int) -> str:
    if raw is None:
        return "-"
    if decimal_places == 0:
        return str(int(raw))
    divisor = 10**decimal_places
    return f"{(int(raw) / divisor):.{decimal_places}f}"


@web_router.get("/register-snapshots/export.csv")
def export_register_snapshots_csv(
    start: datetime = Query(..., description="区间开始（ISO8601，含时区）"),
    end: datetime = Query(..., description="区间结束（ISO8601，含时区）"),
    db: Session = Depends(get_db),
    _: None = Depends(require_web_session),
):
    if end < start:
        raise HTTPException(status_code=400, detail="结束时间不能早于开始时间")

    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)

    from sqlalchemy import func

    hourly_buckets = (
        db.query(
            func.date_trunc("hour", RegisterSnapshot.recorded_at).label("hr"),
            func.min(RegisterSnapshot.recorded_at).label("rep_at"),
        )
        .filter(
            RegisterSnapshot.recorded_at >= start,
            RegisterSnapshot.recorded_at <= end,
        )
        .group_by(func.date_trunc("hour", RegisterSnapshot.recorded_at))
        .order_by(func.date_trunc("hour", RegisterSnapshot.recorded_at))
        .all()
    )

    buf = io.StringIO()
    writer = csv.writer(buf)
    header = ["序号", "时间"] + [col[0] for col in BOX_CONFIG_STATE]
    writer.writerow(header)

    for idx, row in enumerate(hourly_buckets, start=1):
        rep_at = row.rep_at
        snaps = (
            db.query(RegisterSnapshot)
            .filter(RegisterSnapshot.recorded_at == rep_at)
            .all()
        )
        by_module = {s.module_id: s for s in snaps}

        if rep_at.tzinfo is not None:
            time_str = rep_at.astimezone(timezone(timedelta(hours=8))).strftime(
                "%Y-%m-%d %H:%M:%S"
            )
        else:
            time_str = rep_at.strftime("%Y-%m-%d %H:%M:%S")

        cells = [idx, time_str]
        for _title, module_id, reg_key, dp in BOX_CONFIG_STATE:
            snap = by_module.get(module_id)
            raw = getattr(snap, reg_key, None) if snap is not None else None
            cells.append(_format_state_cell(raw, dp))
        writer.writerow(cells)

    safe_start = start.strftime("%Y%m%d")
    safe_end = end.strftime("%Y%m%d")
    filename_utf8 = f"状态数据_{safe_start}_{safe_end}.csv"
    filename_ascii = f"snapshot_{safe_start}_{safe_end}.csv"
    disposition = (
        f'attachment; filename="{filename_ascii}"; '
        f"filename*=UTF-8''{quote(filename_utf8)}"
    )
    return Response(
        content=buf.getvalue().encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": disposition},
    )


def _monthly_pdf_path(year: int, month: int) -> Path:
    return MONTHLY_REPORTS_DIR / f"{year:04d}-{month:02d}.pdf"


def _validate_year_month(year: int, month: int) -> None:
    if year < 2000 or year > 2100:
        raise HTTPException(status_code=400, detail="年份无效")
    if month < 1 or month > 12:
        raise HTTPException(status_code=400, detail="月份无效")


@web_router.get("/monthly-reports/{year}/{month}")
def get_monthly_report_pdf(
    year: int,
    month: int,
    _: None = Depends(require_web_session),
):
    _validate_year_month(year, month)
    path = _monthly_pdf_path(year, month)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="该月尚未上传月报 PDF")
    return FileResponse(
        path,
        media_type="application/pdf",
        filename=f"月报_{year}-{month:02d}.pdf",
        content_disposition_type="inline",
    )


@web_router.post("/monthly-reports/{year}/{month}")
async def upload_monthly_report_pdf(
    year: int,
    month: int,
    file: UploadFile = File(...),
    _: None = Depends(require_web_session),
):
    _validate_year_month(year, month)
    data = await file.read()
    if len(data) < 5 or data[:4] != b"%PDF":
        raise HTTPException(status_code=400, detail="请上传有效的 PDF 文件")
    MONTHLY_REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    dest = _monthly_pdf_path(year, month)
    dest.write_bytes(data)
    return {"ok": True, "saved_as": dest.name, "size": len(data)}


CONTROL_REG_NAMES = {"reg_0a", "reg_0b", "reg_0c", "reg_0d", "reg_0e", "reg_0f"}


def _normalize_reg_name(reg: str) -> str:
    if reg.lower().startswith("0x"):
        return "reg_" + reg.lower()[2:]
    return reg.lower()


class ControlRegisterUpdateBody(BaseModel):
    value: int


@web_router.put("/control-registers/{module_id}/{register}")
def update_single_control_register(
    module_id: int,
    register: str,
    body: ControlRegisterUpdateBody,
    db: Session = Depends(get_db),
    _: None = Depends(require_web_session),
):
    reg_name = _normalize_reg_name(register)
    if reg_name not in CONTROL_REG_NAMES:
        raise HTTPException(
            status_code=400,
            detail="无效寄存器名，仅支持: reg_0a~reg_0f 或 0x0a~0x0f",
        )
    row = db.query(ControlRegister).filter(ControlRegister.module_id == module_id).first()
    if not row:
        row = ControlRegister(module_id=module_id)
        db.add(row)
        db.flush()
    setattr(row, reg_name, body.value)
    db.commit()
    db.refresh(row)
    return {"module_id": module_id, "register": reg_name, "value": body.value}


def _control_register_to_dict(row: ControlRegister) -> dict:
    return {
        "module_id": row.module_id,
        "reg_0a": row.reg_0a,
        "reg_0b": row.reg_0b,
        "reg_0c": row.reg_0c,
        "reg_0d": row.reg_0d,
        "reg_0e": row.reg_0e,
        "reg_0f": row.reg_0f,
    }


@web_router.get("/control-registers")
def get_all_control_registers(
    db: Session = Depends(get_db),
    _: None = Depends(require_web_session_or_device_bearer),
):
    rows = db.query(ControlRegister).order_by(ControlRegister.module_id).all()
    return [_control_register_to_dict(r) for r in rows]


app.include_router(web_router)
