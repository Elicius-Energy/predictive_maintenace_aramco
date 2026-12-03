"""
Offline Desktop Device Endpoints (No login/CSRF hurdles; AI OCR & AI ROI endpoints removed).
"""
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.db.models import Alert, Device, DeviceBaseline, DeviceProfile, Reading
from app.db.session import get_db
from app.services.fault_engine import fault_engine
from app.services.query_service import query_service
from app.services.smart_roi_service import calculate_roi_metrics, get_smart_roi_context

router = APIRouter(prefix="/api/devices", tags=["devices"])


class DeviceResponse(BaseModel):
    device_id: str
    alias: Optional[str]
    fw_ver: Optional[str]
    first_seen: Optional[str]
    last_seen: Optional[str]
    status: str
    status_detail: Dict[str, Any]
    configured: bool


class DeviceRegisterRequest(BaseModel):
    device_id: str
    alias: str = ""


class ProfileUpdateRequest(BaseModel):
    alias: Optional[str] = None
    nominal_voltage: Optional[float] = 240.0
    ct_rated_current: Optional[float] = 100.0
    customer_name: Optional[str] = None
    location: Optional[str] = None
    department: Optional[str] = None
    contact_person: Optional[str] = None
    contact_number: Optional[str] = None
    motor_make: Optional[str] = None
    motor_rating_kw: Optional[float] = None
    frame_size: Optional[str] = None
    rated_current_amps: Optional[float] = None
    rated_speed_rpm: Optional[float] = None
    rated_voltage: Optional[float] = None
    rated_efficiency_pct: Optional[float] = None
    motor_connection: Optional[str] = None
    motor_duty: Optional[str] = None
    insulation_class: Optional[str] = None
    motor_type: Optional[str] = None
    serial_number: Optional[str] = None
    machine_name: Optional[str] = None
    machine_make: Optional[str] = None
    machine_model_no: Optional[str] = None
    machine_count: Optional[str] = None
    machine_tpi: Optional[str] = None
    raw_material: Optional[str] = None
    machine_rpm_max: Optional[float] = None
    machine_rpm_avg: Optional[float] = None
    no_of_spindles: Optional[int] = None
    doff_time_min: Optional[float] = None
    inverter_make: Optional[str] = None
    inverter_model: Optional[str] = None
    rep_name: Optional[str] = None
    rep_designation: Optional[str] = None
    rep_contact_number: Optional[str] = None
    rep_email: Optional[str] = None
    signatory_customer_name: Optional[str] = None
    signatory_designation: Optional[str] = None
    electricity_tariff: Optional[float] = None
    annual_operating_hours: Optional[float] = None
    motor_investment: Optional[float] = 0.0
    installation_cost: Optional[float] = 0.0
    replacement_motor_rating_kw: Optional[float] = None
    replacement_motor_efficiency_pct: Optional[float] = None
    idle_threshold_kw: Optional[float] = None
    thresholds: Optional[Dict[str, Any]] = None
    email_alerts_enabled: Optional[bool] = False
    alert_email: Optional[str] = None


class SmartRoiCalculateRequest(BaseModel):
    avg_kw: float
    current_eff: float
    candidate_eff: float
    candidate_kw: float
    rated_kw: float
    annual_hours: float
    tariff: float
    motor_investment: float
    installation_cost: float


class RecordManualReadingRequest(BaseModel):
    temperature: float
    rpm: float
    target_time: Optional[str] = None


@router.get("", response_model=List[DeviceResponse])
def list_devices(db: Session = Depends(get_db)):
    now_utc = datetime.now(timezone.utc)
    devices = db.query(Device).order_by(Device.device_id.asc()).all()
    out = []
    for d in devices:
        eff_status = fault_engine.heal_live_device_status(d, db, now_utc)
        out.append(
            DeviceResponse(
                device_id=d.device_id,
                alias=d.alias or d.device_id,
                fw_ver=d.fw_ver,
                first_seen=d.first_seen.isoformat() if d.first_seen else None,
                last_seen=d.last_seen.isoformat() if d.last_seen else None,
                status=eff_status,
                status_detail=d.status_detail or {},
                configured=d.configured,
            )
        )
    return out


@router.post("/register")
def register_device(req: DeviceRegisterRequest, db: Session = Depends(get_db)):
    device_id = req.device_id.strip()
    if not device_id:
        raise HTTPException(status_code=400, detail="Device ID cannot be empty")
    existing = db.query(Device).filter(Device.device_id == device_id).first()
    if existing:
        raise HTTPException(status_code=409, detail=f"Device '{device_id}' is already registered as '{existing.alias}'")

    device = Device(
        device_id=device_id,
        tenant_id="default",
        alias=req.alias.strip() or f"Meter-{device_id[-6:]}",
        status="New \u2013 not configured",
        status_detail={
            "ct_l1": "Normal", "ct_l2": "Normal", "ct_l3": "Normal",
            "vclip_l1": "Normal", "vclip_l2": "Normal", "vclip_l3": "Normal",
        },
        configured=False,
        synced_to_cloud=False,
    )
    db.add(device)
    db.flush()
    db.add(
        DeviceProfile(
            device_id=device_id,
            nominal_voltage=240.0,
            ct_rated_current=100.0,
            thresholds={
                "active_current_a": 1.0,
                "debounce_raise_count": 3,
                "debounce_clear_count": 3,
                "v_min_present": 50.0,
                "i_min_present": 0.05,
                "ct_swap_pf_diff": 0.25,
                "v_line_tol_pct": 6.0,
                "v_nom_min_pct": 80.0,
                "v_nom_max_pct": 120.0,
                "tolerance_pct": 30.0,
            },
        )
    )
    db.commit()
    return {"message": f"Device '{device_id}' registered as '{device.alias}'", "device_id": device_id, "alias": device.alias}


@router.delete("/{device_id}")
def delete_device(device_id: str, db: Session = Depends(get_db)):
    device = db.query(Device).filter(Device.device_id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    db.query(Reading).filter(Reading.device_id == device_id).delete()
    db.delete(device)
    db.commit()
    return {"message": f"Device '{device_id}' deleted successfully"}


@router.get("/{device_id}/profile")
def get_device_profile(device_id: str, db: Session = Depends(get_db)):
    device = db.query(Device).filter(Device.device_id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    p = device.profile
    if not p:
        p = DeviceProfile(device_id=device_id)
        db.add(p)
        db.commit()
        db.refresh(p)
    return {
        "device_id": device.device_id,
        "alias": device.alias,
        "fw_ver": device.fw_ver,
        "last_seen": device.last_seen.isoformat() if device.last_seen else None,
        "expected_interval_s": device.expected_interval_s,
        "configured": device.configured,
        "nominal_voltage": p.nominal_voltage,
        "ct_rated_current": p.ct_rated_current,
        "customer_name": p.customer_name,
        "location": p.location,
        "department": p.department,
        "contact_person": p.contact_person,
        "contact_number": p.contact_number,
        "motor_make": p.motor_make,
        "motor_rating_kw": p.motor_rating_kw,
        "frame_size": p.frame_size,
        "rated_current_amps": p.rated_current_amps,
        "rated_speed_rpm": p.rated_speed_rpm,
        "rated_voltage": p.rated_voltage,
        "rated_efficiency_pct": p.rated_efficiency_pct,
        "motor_connection": p.motor_connection,
        "motor_duty": p.motor_duty,
        "insulation_class": p.insulation_class,
        "motor_type": p.motor_type,
        "serial_number": p.serial_number,
        "has_nameplate_image": False,
        "nameplate_image_url": None,
        "machine_name": p.machine_name,
        "machine_make": p.machine_make,
        "machine_model_no": p.machine_model_no,
        "machine_count": p.machine_count,
        "machine_tpi": p.machine_tpi,
        "raw_material": p.raw_material,
        "machine_rpm_max": p.machine_rpm_max,
        "machine_rpm_avg": p.machine_rpm_avg,
        "no_of_spindles": p.no_of_spindles,
        "doff_time_min": p.doff_time_min,
        "inverter_make": p.inverter_make,
        "inverter_model": p.inverter_model,
        "rep_name": p.rep_name,
        "rep_designation": p.rep_designation,
        "rep_contact_number": p.rep_contact_number,
        "rep_email": p.rep_email,
        "signatory_customer_name": p.signatory_customer_name,
        "signatory_designation": p.signatory_designation,
        "electricity_tariff": p.electricity_tariff,
        "annual_operating_hours": p.annual_operating_hours,
        "motor_investment": p.motor_investment,
        "installation_cost": p.installation_cost,
        "replacement_motor_rating_kw": p.replacement_motor_rating_kw,
        "replacement_motor_efficiency_pct": p.replacement_motor_efficiency_pct,
        "idle_threshold_kw": p.idle_threshold_kw,
        "thresholds": p.thresholds or {},
        "email_alerts_enabled": p.email_alerts_enabled,
        "alert_email": p.alert_email,
    }


@router.put("/{device_id}/profile")
def update_device_profile(device_id: str, req: ProfileUpdateRequest, db: Session = Depends(get_db)):
    device = db.query(Device).filter(Device.device_id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    if req.alias is not None:
        device.alias = req.alias
    device.configured = True
    device.synced_to_cloud = False
    if device.status == "New – not configured":
        device.status = "Normal"

    profile = device.profile
    if not profile:
        profile = DeviceProfile(device_id=device_id)
        db.add(profile)

    update_data = req.model_dump(exclude_unset=True)
    update_data.pop("alias", None)
    for k, v in update_data.items():
        if hasattr(profile, k):
            setattr(profile, k, v)

    if profile.rated_efficiency_pct is not None and not (0 < profile.rated_efficiency_pct <= 100):
        raise HTTPException(status_code=422, detail="Rated motor efficiency must be between 0 and 100%.")
    if profile.replacement_motor_efficiency_pct is not None and not (0 < profile.replacement_motor_efficiency_pct <= 100):
        raise HTTPException(status_code=422, detail="Replacement motor efficiency must be between 0 and 100%.")

    profile.updated_at = datetime.now(timezone.utc)
    db.commit()
    return {"message": "Configuration saved locally"}


@router.post("/{device_id}/mark-baseline")
def mark_installation_ok(device_id: str, db: Session = Depends(get_db)):
    device = db.query(Device).filter(Device.device_id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    latest = db.query(Reading).filter(Reading.device_id == device_id).order_by(desc(Reading.ts)).first()
    if not latest:
        raise HTTPException(status_code=400, detail="No readings available yet to capture baseline")
    i_sum = max((latest.i1 or 0.0) + (latest.i2 or 0.0) + (latest.i3 or 0.0), 0.001)
    baseline = device.baseline or DeviceBaseline(device_id=device_id)
    baseline.captured_at = datetime.now(timezone.utc)
    baseline.per_phase_pf = {"pf1": latest.pf1 or 1.0, "pf2": latest.pf2 or 1.0, "pf3": latest.pf3 or 1.0}
    baseline.per_phase_current_share = {
        "i1_share": round((latest.i1 or 0.0) / i_sum, 3),
        "i2_share": round((latest.i2 or 0.0) / i_sum, 3),
        "i3_share": round((latest.i3 or 0.0) / i_sum, 3),
    }
    db.add(baseline)
    db.commit()
    return {"message": "Installation baseline saved locally"}


@router.get("/{device_id}/live")
def get_live_data(device_id: str, db: Session = Depends(get_db)):
    return query_service.get_live_cards(device_id, db)


@router.get("/{device_id}/trends")
def get_trends(
    device_id: str,
    start_time: str = Query(...),
    end_time: str = Query(...),
    interval: str = Query("1-minute"),
    db: Session = Depends(get_db),
):
    try:
        t_start = datetime.fromisoformat(start_time.replace(" ", "+").replace("Z", "+00:00"))
        t_end = datetime.fromisoformat(end_time.replace(" ", "+").replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid ISO timestamp format")
    return query_service.get_trend_charts(device_id, t_start, t_end, interval, db)


@router.get("/{device_id}/summary")
def get_summary(
    device_id: str,
    start_time: str = Query(...),
    end_time: str = Query(...),
    db: Session = Depends(get_db),
):
    try:
        t_start = datetime.fromisoformat(start_time.replace(" ", "+").replace("Z", "+00:00"))
        t_end = datetime.fromisoformat(end_time.replace(" ", "+").replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid ISO timestamp format")
    return query_service.get_period_summary(device_id, t_start, t_end, db)


@router.post("/{device_id}/alerts/{alert_id}/acknowledge")
def acknowledge_alert(device_id: str, alert_id: int, db: Session = Depends(get_db)):
    alert = db.query(Alert).filter(Alert.id == alert_id, Alert.device_id == device_id).first()
    if not alert:
        raise HTTPException(status_code=404, detail="Alert not found")
    alert.acknowledged_by = "offline_admin"
    alert.acknowledged_at = datetime.now(timezone.utc)
    remaining = (
        db.query(Alert)
        .filter(Alert.device_id == device_id, Alert.cleared_at.is_(None), Alert.acknowledged_at.is_(None))
        .count()
    )
    if remaining == 0:
        dev = db.query(Device).filter(Device.device_id == device_id).first()
        if dev:
            dev.status = "Normal"
            if dev.status_detail:
                chips = dict(dev.status_detail)
                for k in ["ct_l1", "ct_l2", "ct_l3", "vclip_l1", "vclip_l2", "vclip_l3"]:
                    chips[k] = "Normal"
                    chips[f"{k}_detail"] = "Normal"
                    chips[f"{k}_label"] = "Normal"
                dev.status_detail = chips
    db.commit()
    return {"message": "Alert acknowledged"}


@router.get("/{device_id}/smart-roi")
def get_smart_roi(device_id: str, db: Session = Depends(get_db)):
    try:
        return get_smart_roi_context(device_id, db)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/{device_id}/smart-roi-calculate")
def recalculate_smart_roi(device_id: str, req: SmartRoiCalculateRequest):
    return calculate_roi_metrics(
        avg_kw=req.avg_kw,
        current_eff=req.current_eff,
        candidate_eff=req.candidate_eff,
        candidate_kw=req.candidate_kw,
        rated_kw=req.rated_kw,
        annual_hours=req.annual_hours,
        tariff=req.tariff,
        motor_investment=req.motor_investment,
        installation_cost=req.installation_cost,
    )


@router.post("/{device_id}/record-manual")
def record_manual_reading(device_id: str, payload: RecordManualReadingRequest, db: Session = Depends(get_db)):
    target_dt = datetime.now(timezone.utc)
    if payload.target_time:
        try:
            t_str = payload.target_time.replace(" ", "+").replace("Z", "+00:00")
            target_dt = datetime.fromisoformat(t_str)
            if target_dt.tzinfo is None:
                target_dt = target_dt.replace(tzinfo=timezone.utc)
        except Exception:
            target_dt = datetime.now(timezone.utc)

    reading_before = db.query(Reading).filter(Reading.device_id == device_id, Reading.ts <= target_dt).order_by(Reading.ts.desc()).first()
    reading_after = db.query(Reading).filter(Reading.device_id == device_id, Reading.ts >= target_dt).order_by(Reading.ts.asc()).first()

    nearest = None
    if reading_before and reading_after:
        tb = reading_before.ts if reading_before.ts.tzinfo else reading_before.ts.replace(tzinfo=timezone.utc)
        ta = reading_after.ts if reading_after.ts.tzinfo else reading_after.ts.replace(tzinfo=timezone.utc)
        nearest = reading_before if abs((target_dt - tb).total_seconds()) <= abs((ta - target_dt).total_seconds()) else reading_after
    else:
        nearest = reading_before or reading_after or db.query(Reading).filter(Reading.device_id == device_id).order_by(Reading.ts.desc()).first()

    if not nearest:
        raise HTTPException(status_code=404, detail="No USB telemetry rows exist yet for this device to attach manual readings to.")

    nearest.temperature = round(float(payload.temperature), 2)
    nearest.rpm = round(float(payload.rpm), 2)
    nearest.synced_to_cloud = False
    db.commit()
    db.refresh(nearest)

    ist_offset = timezone(timedelta(hours=5, minutes=30))
    ts_aware = nearest.ts if nearest.ts.tzinfo else nearest.ts.replace(tzinfo=timezone.utc)
    ist_str = ts_aware.astimezone(ist_offset).strftime("%d-%b-%Y %I:%M:%S %p IST")
    return {
        "success": True,
        "device_id": device_id,
        "matched_timestamp": nearest.ts.isoformat(),
        "matched_timestamp_ist": ist_str,
        "temperature": nearest.temperature,
        "rpm": nearest.rpm,
        "message": f"Recorded Temperature ({nearest.temperature} °C) and RPM ({int(nearest.rpm) if nearest.rpm.is_integer() else nearest.rpm}) at {ist_str}.",
    }
