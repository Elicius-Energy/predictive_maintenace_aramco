"""
Offline Desktop Power Study Management Endpoints (LEDL0001...).
"""
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import desc
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import Device, DeviceProfile, PowerStudy
from app.db.session import get_db
from app.services.query_service import query_service

router = APIRouter(tags=["studies"])


class StartPowerStudyRequest(BaseModel):
    customer_name: Optional[str] = None


class StopPowerStudyRequest(BaseModel):
    customer_name: Optional[str] = None


class UpdatePowerStudyRequest(BaseModel):
    customer_name: str


def _init_archive_db() -> Path:
    db_path = Path(settings.REPORTS_DIR).parent / "deleted_power_studies_archive.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS deleted_power_studies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                study_code TEXT NOT NULL,
                customer_name TEXT NOT NULL,
                device_id TEXT NOT NULL,
                device_alias TEXT,
                started_at TEXT NOT NULL,
                stopped_at TEXT,
                duration_seconds INTEGER,
                duration_str TEXT,
                energy_kwh REAL,
                running_hours REAL,
                avg_kw REAL,
                kwh_per_running_hour REAL,
                deleted_at TEXT NOT NULL,
                payload_json TEXT
            )
            """
        )
        conn.commit()
    finally:
        conn.close()
    return db_path


def _format_duration_str(duration_seconds: Optional[int]) -> str:
    if duration_seconds is None or duration_seconds < 0:
        return "0s"
    hrs = duration_seconds // 3600
    mins = (duration_seconds % 3600) // 60
    secs = duration_seconds % 60
    if hrs > 0:
        return f"{hrs}h {mins}m {secs}s"
    if mins > 0:
        return f"{mins}m {secs}s"
    return f"{secs}s"


def _next_study_code(db: Session) -> str:
    max_seq = 0
    pattern = re.compile(r"^LEDL(\d+)$", re.IGNORECASE)
    for (code,) in db.query(PowerStudy.study_code).all():
        if code:
            m = pattern.match(code.strip())
            if m:
                max_seq = max(max_seq, int(m.group(1)))
    try:
        conn = sqlite3.connect(str(_init_archive_db()))
        try:
            for (code,) in conn.execute("SELECT study_code FROM deleted_power_studies").fetchall():
                if code:
                    m = pattern.match(str(code).strip())
                    if m:
                        max_seq = max(max_seq, int(m.group(1)))
        finally:
            conn.close()
    except Exception:
        pass
    return f"LEDL{max_seq + 1:04d}"


def _serialize_study(study: PowerStudy, device_alias: Optional[str] = None) -> Dict[str, Any]:
    started_dt = study.started_at.replace(tzinfo=timezone.utc) if (study.started_at and study.started_at.tzinfo is None) else study.started_at
    stopped_dt = study.stopped_at.replace(tzinfo=timezone.utc) if (study.stopped_at and study.stopped_at.tzinfo is None) else study.stopped_at
    updated_dt = study.updated_at.replace(tzinfo=timezone.utc) if (study.updated_at and study.updated_at.tzinfo is None) else study.updated_at

    duration_sec = study.duration_seconds
    if duration_sec is None and started_dt:
        end_ref = stopped_dt or datetime.now(timezone.utc)
        duration_sec = max(0, int((end_ref - started_dt).total_seconds()))

    cust = (study.customer_name or "").strip()
    return {
        "id": study.id,
        "study_code": study.study_code,
        "device_id": study.device_id,
        "device_alias": device_alias or (study.device.alias if study.device else study.device_id),
        "customer_name": cust,
        "display_label": f"{study.study_code} — {cust}" if cust else study.study_code,
        "status": study.status,
        "started_at": started_dt.isoformat() if started_dt else None,
        "stopped_at": stopped_dt.isoformat() if stopped_dt else None,
        "updated_at": updated_dt.isoformat() if updated_dt else (started_dt.isoformat() if started_dt else None),
        "duration_seconds": duration_sec,
        "duration_str": _format_duration_str(duration_sec),
        "energy_kwh": study.energy_kwh,
        "running_hours": study.running_hours,
        "avg_kw": study.avg_kw,
        "kwh_per_running_hour": study.kwh_per_running_hour,
        "synced_to_cloud": bool(study.synced_to_cloud),
    }


@router.post("/api/devices/{device_id}/studies/start")
def start_device_power_study(device_id: str, payload: StartPowerStudyRequest, db: Session = Depends(get_db)):
    device = db.query(Device).filter(Device.device_id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    running = db.query(PowerStudy).filter(PowerStudy.device_id == device_id, PowerStudy.status == "running").first()
    if running:
        raise HTTPException(status_code=409, detail=f"Power study {running.study_code} is already running on this device.")

    profile = device.profile or DeviceProfile(device_id=device_id)
    db.add(profile)
    db.flush()

    customer_name = (payload.customer_name or "").strip()
    if customer_name:
        profile.customer_name = customer_name
    else:
        customer_name = (profile.customer_name or "").strip()

    now_utc = datetime.now(timezone.utc)
    study = None
    for attempt in range(3):
        study = PowerStudy(
            tenant_id="default",
            study_code=_next_study_code(db),
            device_id=device_id,
            customer_name=customer_name,
            status="running",
            started_at=now_utc,
            started_by="offline_admin",
            synced_to_cloud=False,
            created_at=now_utc,
            updated_at=now_utc,
        )
        db.add(study)
        try:
            db.commit()
            db.refresh(study)
            break
        except IntegrityError:
            db.rollback()
            if attempt == 2:
                raise HTTPException(status_code=409, detail="Concurrent power study conflict")
    return _serialize_study(study, device.alias)


@router.post("/api/devices/{device_id}/studies/stop")
def stop_device_power_study(device_id: str, payload: Optional[StopPowerStudyRequest] = None, db: Session = Depends(get_db)):
    device = db.query(Device).filter(Device.device_id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    running = (
        db.query(PowerStudy)
        .filter(PowerStudy.device_id == device_id, PowerStudy.status == "running")
        .order_by(desc(PowerStudy.started_at))
        .first()
    )
    if not running:
        raise HTTPException(status_code=404, detail="No running power study found for this device.")

    now_utc = datetime.now(timezone.utc)
    started_dt = running.started_at.replace(tzinfo=timezone.utc) if running.started_at.tzinfo is None else running.started_at
    if now_utc <= started_dt:
        now_utc = started_dt

    if payload and payload.customer_name is not None and payload.customer_name.strip():
        running.customer_name = payload.customer_name.strip()
        if device.profile:
            device.profile.customer_name = running.customer_name

    duration_sec = max(0, int((now_utc - started_dt).total_seconds()))
    summary = query_service.get_period_summary(device_id, started_dt, now_utc, db)
    energy_kwh = float(summary.get("energy_kwh") or 0.0)
    running_hrs = float(summary.get("running_hours") or 0.0)
    duration_hrs = float(summary.get("duration_hours") or 0.0)
    avg_kw = float(summary.get("avg_kw") or 0.0)

    kwh_hr = (
        round(energy_kwh / running_hrs, 3)
        if running_hrs > 0 and energy_kwh > 0
        else (round(energy_kwh / duration_hrs, 3) if duration_hrs > 0 and energy_kwh > 0 else (round(avg_kw, 3) if avg_kw > 0 else None))
    )

    running.status = "completed"
    running.stopped_at = now_utc
    running.updated_at = now_utc
    running.stopped_by = "offline_admin"
    running.duration_seconds = duration_sec
    running.energy_kwh = round(energy_kwh, 3)
    running.running_hours = round(running_hrs, 3)
    running.avg_kw = round(avg_kw, 3)
    running.kwh_per_running_hour = kwh_hr
    running.synced_to_cloud = False
    running.summary_snapshot = {
        "energy_kwh": running.energy_kwh,
        "running_hours": running.running_hours,
        "avg_kw": running.avg_kw,
        "kwh_per_running_hour": running.kwh_per_running_hour,
        "samples_count": summary.get("samples_count", 0),
    }
    db.commit()
    db.refresh(running)
    return _serialize_study(running, device.alias)


@router.get("/api/devices/{device_id}/studies/active")
def get_active_device_power_study(device_id: str, db: Session = Depends(get_db)):
    device = db.query(Device).filter(Device.device_id == device_id).first()
    alias = device.alias if device else device_id
    running = db.query(PowerStudy).filter(PowerStudy.device_id == device_id, PowerStudy.status == "running").order_by(desc(PowerStudy.started_at)).first()
    if running:
        return _serialize_study(running, alias)
    latest = db.query(PowerStudy).filter(PowerStudy.device_id == device_id).order_by(desc(PowerStudy.id)).first()
    return _serialize_study(latest, alias) if latest else None


@router.get("/api/devices/{device_id}/studies")
def list_device_power_studies(device_id: str, db: Session = Depends(get_db)):
    device = db.query(Device).filter(Device.device_id == device_id).first()
    alias = device.alias if device else device_id
    studies = db.query(PowerStudy).filter(PowerStudy.device_id == device_id).order_by(desc(PowerStudy.id)).all()
    return [_serialize_study(s, alias) for s in studies]


@router.get("/api/studies")
def list_all_power_studies(status: Optional[str] = Query(None), device_id: Optional[str] = Query(None), db: Session = Depends(get_db)):
    q = db.query(PowerStudy)
    if device_id:
        q = q.filter(PowerStudy.device_id == device_id)
    if status:
        q = q.filter(PowerStudy.status == status)
    return [_serialize_study(s) for s in q.order_by(desc(PowerStudy.id)).all()]


@router.patch("/api/studies/{study_id}")
def update_power_study_customer(study_id: int, payload: UpdatePowerStudyRequest, db: Session = Depends(get_db)):
    study = db.query(PowerStudy).filter(PowerStudy.id == study_id).first()
    if not study:
        raise HTTPException(status_code=404, detail="Power study not found")
    study.customer_name = payload.customer_name.strip()
    study.updated_at = datetime.now(timezone.utc)
    if study.device and study.device.profile and study.customer_name:
        study.device.profile.customer_name = study.customer_name
    db.commit()
    db.refresh(study)
    return _serialize_study(study)


@router.delete("/api/studies/{study_id}")
def delete_power_study(study_id: int, db: Session = Depends(get_db)):
    study = db.query(PowerStudy).filter(PowerStudy.id == study_id).first()
    if not study:
        raise HTTPException(status_code=404, detail="Power study not found")
    serialized = _serialize_study(study)
    conn = sqlite3.connect(str(_init_archive_db()))
    try:
        conn.execute(
            """
            INSERT INTO deleted_power_studies (
                study_code, customer_name, device_id, device_alias,
                started_at, stopped_at, duration_seconds, duration_str,
                energy_kwh, running_hours, avg_kw, kwh_per_running_hour,
                deleted_at, payload_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                serialized["study_code"], serialized["customer_name"], serialized["device_id"],
                serialized["device_alias"], serialized["started_at"] or "", serialized["stopped_at"],
                serialized["duration_seconds"], serialized["duration_str"], serialized["energy_kwh"],
                serialized["running_hours"], serialized["avg_kw"], serialized["kwh_per_running_hour"],
                datetime.now(timezone.utc).isoformat(), json.dumps(serialized),
            ),
        )
        conn.commit()
    finally:
        conn.close()
    code = study.study_code
    db.delete(study)
    db.commit()
    return {"success": True, "deleted_id": study_id, "study_code": code}
