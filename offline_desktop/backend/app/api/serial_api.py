"""
Native Windows USB COM Port & Log-File Import Endpoints (`pyserial`).
"""
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.services.serial_service import serial_capture_service

router = APIRouter(prefix="/api/serial", tags=["serial"])


class SerialConnectRequest(BaseModel):
    port: str
    baud_rate: int = 115200
    fallback_device_id: Optional[str] = None


class SerialImportFileRequest(BaseModel):
    content: str
    fallback_device_id: Optional[str] = None


@router.get("/ports")
def list_serial_ports():
    return {"ports": serial_capture_service.list_ports()}


@router.get("/status")
def get_serial_status():
    return serial_capture_service.get_status()


@router.post("/connect")
def connect_serial_port(req: SerialConnectRequest):
    if not req.port.strip():
        raise HTTPException(status_code=400, detail="Please select a COM port first.")
    try:
        return serial_capture_service.connect(
            port=req.port.strip(),
            baud_rate=req.baud_rate,
            fallback_device_id=req.fallback_device_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/disconnect")
def disconnect_serial_port():
    return serial_capture_service.disconnect()


@router.post("/import-file")
def import_serial_log_file(req: SerialImportFileRequest):
    lines = (req.content or "").splitlines()
    inserted = 0
    duplicate = 0
    for ln in lines:
        res = serial_capture_service.process_raw_line(
            ln,
            fallback_device_id=req.fallback_device_id,
            allow_pc_clock=False,
        )
        if res:
            inserted += int(res.get("inserted", 0))
            duplicate += int(res.get("duplicate", 0))
    return {
        "inserted": inserted,
        "duplicate": duplicate,
        "status": serial_capture_service.get_status(),
    }
