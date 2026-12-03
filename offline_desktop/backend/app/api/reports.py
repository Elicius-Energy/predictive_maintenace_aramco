"""
Offline Desktop Report Generation, History, and Raw CSV Export Endpoints.
"""
import csv
import io
import logging
import os
from pathlib import Path
import re
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import Device, PowerStudy, Reading, Report
from app.db.session import get_db
from app.services.excel_report_service import excel_report_service
from app.services.query_service import compute_true_pf, query_service

router = APIRouter(prefix="/api/reports", tags=["reports"])
logger = logging.getLogger(__name__)


def _sanitize_csv_cell(val: Any) -> Any:
    if isinstance(val, str) and val and val[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{val}"
    return val


def _safe_filename(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", os.path.basename(name or "report.xlsx"))


def _verify_report_path(file_path: str) -> Path:
    resolved = Path(file_path).resolve()
    reports_root = Path(settings.REPORTS_DIR).resolve()
    if resolved != reports_root and reports_root not in resolved.parents:
        raise HTTPException(status_code=403, detail="Access to report file path denied")
    return resolved


class ReportPreviewRequest(BaseModel):
    device_id: str
    start_time: str
    end_time: str
    interval: str = "1-minute"


class GenerateReportRequest(BaseModel):
    device_id: str
    start_time: str
    end_time: str
    interval: str = "1-minute"
    title: Optional[str] = ""
    remarks: Optional[str] = ""
    include_roi: bool = True
    include_ai_summary: bool = False
    roi_params: Optional[Dict[str, Any]] = None


@router.post("/preview")
def preview_report(req: ReportPreviewRequest, db: Session = Depends(get_db)):
    try:
        t_start = datetime.fromisoformat(req.start_time.replace(" ", "+").replace("Z", "+00:00"))
        t_end = datetime.fromisoformat(req.end_time.replace(" ", "+").replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format")

    summary = query_service.get_period_summary(req.device_id, t_start, t_end, db)
    return {
        "energy_kwh": summary.get("energy_kwh", 0.0),
        "avg_kw": summary.get("avg_kw", 0.0),
        "avg_pf": summary.get("weighted_pf", summary.get("avg_pf", 1.0)),
        "idle_time_str": summary.get("idle_time_str", "0 h 0 min"),
        "data_completeness_pct": summary.get("data_completeness_pct", 100.0),
        "duration_str": summary.get("duration_str", ""),
    }


@router.post("/generate")
def generate_report(req: GenerateReportRequest, db: Session = Depends(get_db)):
    try:
        t_start = datetime.fromisoformat(req.start_time.replace(" ", "+").replace("Z", "+00:00"))
        t_end = datetime.fromisoformat(req.end_time.replace(" ", "+").replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format")
    if t_end <= t_start:
        raise HTTPException(status_code=400, detail="End time must be after start time")

    try:
        _, file_path = excel_report_service.generate_report(
            device_id=req.device_id,
            start_time=t_start,
            end_time=t_end,
            interval=req.interval,
            user_remarks=req.remarks or "",
            include_roi=req.include_roi,
            include_ai_summary=False,
            roi_params=req.roi_params,
            created_by="offline_admin",
            db=db,
        )
        db.commit()
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Offline report generation failed")
        raise HTTPException(status_code=500, detail=f"Report generation failed: {exc}") from exc

    filename = _safe_filename(file_path)
    return FileResponse(
        path=file_path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=filename,
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.get("/history/{device_id}")
def list_report_history(device_id: str, db: Session = Depends(get_db)):
    device = db.query(Device).filter(Device.device_id == device_id).first()
    profile_customer = (device.profile.customer_name if (device and device.profile and device.profile.customer_name) else None) or (device.alias if device else None)
    reports = db.query(Report).filter(Report.device_id == device_id).order_by(desc(Report.created_at)).limit(50).all()
    device_studies = db.query(PowerStudy).filter(PowerStudy.device_id == device_id).order_by(desc(PowerStudy.started_at)).all()
    studies_by_id = {s.id: s for s in device_studies}

    history_items = []
    for r in reports:
        params = r.params if isinstance(r.params, dict) else {}
        roi_p = params.get("roi_params") if isinstance(params.get("roi_params"), dict) else {}
        snap = r.config_snapshot if isinstance(r.config_snapshot, dict) else {}

        raw_after_id = roi_p.get("after_study_id") or params.get("after_study_id")
        matched_study = studies_by_id.get(int(raw_after_id)) if str(raw_after_id or "").isdigit() else None
        after_study_name = matched_study.study_code if matched_study else (roi_p.get("after_study_name") or params.get("after_study_name"))
        customer_name = (snap.get("customer_name") or "").strip() or ((matched_study.customer_name or "").strip() if matched_study else "") or (profile_customer or "").strip()

        history_items.append({
            "id": r.id,
            "report_no": r.report_no,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "start_time": params.get("start_time"),
            "end_time": params.get("end_time"),
            "interval": params.get("interval"),
            "customer_name": customer_name or None,
            "after_study_name": after_study_name or None,
            "energy_kwh": (r.summary or {}).get("energy_kwh", 0.0) if isinstance(r.summary, dict) else 0.0,
            "created_by": r.created_by,
            "filename": _safe_filename(r.file_path),
        })
    return history_items


@router.get("/download/{report_id}")
def download_existing_report(report_id: int, db: Session = Depends(get_db)):
    report = db.query(Report).filter(Report.id == report_id).first()
    if not report:
        raise HTTPException(status_code=404, detail="Report file not found")
    resolved_path = _verify_report_path(report.file_path)
    if not resolved_path.is_file():
        raise HTTPException(status_code=404, detail="Report file not found")
    filename = _safe_filename(str(resolved_path))
    return FileResponse(
        path=str(resolved_path),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=filename,
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.delete("/{report_id}")
def delete_report(report_id: int, db: Session = Depends(get_db)):
    report = db.query(Report).filter(Report.id == report_id).first()
    if not report:
        raise HTTPException(status_code=404, detail="Report not found")
    f_path = report.file_path
    report_no = report.report_no
    db.delete(report)
    db.commit()
    if f_path:
        try:
            resolved = _verify_report_path(f_path)
            if resolved.is_file():
                resolved.unlink()
        except Exception:
            pass
    return {"success": True, "deleted_id": report_id, "report_no": report_no}


@router.delete("/history/{device_id}")
def delete_all_device_reports(device_id: str, db: Session = Depends(get_db)):
    reports = db.query(Report).filter(Report.device_id == device_id).all()
    deleted_count = 0
    for rep in reports:
        f_path = rep.file_path
        db.delete(rep)
        deleted_count += 1
        if f_path:
            try:
                resolved = _verify_report_path(f_path)
                if resolved.is_file():
                    resolved.unlink()
            except Exception:
                pass
    db.commit()
    return {"success": True, "deleted_count": deleted_count}


@router.get("/raw-data")
def download_raw_data(
    device_id: str = Query(...),
    start_time: str = Query(...),
    end_time: str = Query(...),
    db: Session = Depends(get_db),
):
    try:
        t_start = datetime.fromisoformat(start_time.replace(" ", "+").replace("Z", "+00:00"))
        t_end = datetime.fromisoformat(end_time.replace(" ", "+").replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format")

    IST = timezone(timedelta(hours=5, minutes=30))
    MONTH_NAMES = ("", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

    def generate_csv_chunks():
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([
            "Date (IST)", "Time (IST)", "Device_ID", "v1n", "v2n", "v3n", "vln_avg",
            "v12", "v23", "v31", "vll_avg", "i1", "i2", "i3", "i_avg",
            "kw1", "kw2", "kw3", "t_kw", "kvar1", "kvar2", "kvar3", "t_kvar",
            "kva1", "kva2", "kva3", "t_kva", "pf1", "pf2", "pf3", "pf_avg", "true_pf",
            "freq", "kwh_imp", "kvarh_imp", "t_kvah", "md_kw", "md_kva",
            "temperature_c", "rpm", "synced_to_cloud",
        ])
        yield buf.getvalue()
        buf.seek(0)
        buf.truncate(0)

        rows = (
            db.query(Reading)
            .filter(Reading.device_id == device_id, Reading.ts >= t_start, Reading.ts <= t_end)
            .order_by(Reading.ts.asc())
            .all()
        )
        for r in rows:
            dt = r.ts.replace(tzinfo=timezone.utc) if r.ts.tzinfo is None else r.ts
            ist_dt = dt.astimezone(IST)
            date_str = f"{ist_dt.day:02d}-{MONTH_NAMES[ist_dt.month]}-{ist_dt.year}"
            time_str = f"{ist_dt.hour:02d}:{ist_dt.minute:02d}:{ist_dt.second:02d}"
            tpf = compute_true_pf(
                r.t_kw, v1n=r.v1n, v2n=r.v2n, v3n=r.v3n, vll_avg=r.vll_avg,
                v12=r.v12, v23=r.v23, v31=r.v31, i1=r.i1, i2=r.i2, i3=r.i3, i_avg=r.i_avg,
            )
            writer.writerow([
                date_str, time_str, _sanitize_csv_cell(r.device_id), r.v1n, r.v2n, r.v3n, r.vln_avg,
                r.v12, r.v23, r.v31, r.vll_avg, r.i1, r.i2, r.i3, r.i_avg,
                r.kw1, r.kw2, r.kw3, r.t_kw, r.kvar1, r.kvar2, r.kvar3, r.t_kvar,
                r.kva1, r.kva2, r.kva3, r.t_kva, r.pf1, r.pf2, r.pf3, r.pf_avg, tpf if tpf is not None else "",
                r.freq, r.kwh_imp, r.kvarh_imp, r.t_kvah, r.md_kw, r.md_kva,
                r.temperature if r.temperature is not None else "",
                int(r.rpm) if r.rpm is not None else "",
                "yes" if r.synced_to_cloud else "no",
            ])
        rem = buf.getvalue()
        if rem:
            yield rem

    filename = _safe_filename(f"Offline_USB_Data_{device_id[-6:]}_{t_start.strftime('%Y%m%d')}_{t_end.strftime('%Y%m%d')}.csv")
    return StreamingResponse(
        generate_csv_chunks(),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )
