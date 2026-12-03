"""
One-Button `Send to Cloud` Endpoints.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.services.cloud_sync_service import cloud_sync_service

router = APIRouter(prefix="/api/cloud-sync", tags=["cloud-sync"])


class CloudSyncConfigRequest(BaseModel):
    cloud_url: str = "https://power.eliciusenergy.com"
    auth_mode: str = "login"  # "login" | "device_key"
    username: str = "admin"
    password: Optional[str] = None
    api_key: Optional[str] = None


class TriggerCloudSyncRequest(BaseModel):
    cloud_url: Optional[str] = None
    auth_mode: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None
    api_key: Optional[str] = None


@router.get("/status")
def get_cloud_sync_status(db: Session = Depends(get_db)):
    return cloud_sync_service.get_status(db)


@router.post("/config")
def save_cloud_sync_config(req: CloudSyncConfigRequest, db: Session = Depends(get_db)):
    cloud_sync_service.save_config(
        cloud_url=req.cloud_url,
        auth_mode=req.auth_mode,
        username=req.username,
        password=req.password,
        api_key=req.api_key,
    )
    return cloud_sync_service.get_status(db)


@router.post("/sync")
def trigger_cloud_sync(req: Optional[TriggerCloudSyncRequest] = None, db: Session = Depends(get_db)):
    if req and (req.cloud_url or req.auth_mode or req.username or req.password or req.api_key):
        current = cloud_sync_service.get_status(db)
        cloud_sync_service.save_config(
            cloud_url=req.cloud_url or current["cloud_url"],
            auth_mode=req.auth_mode or current["auth_mode"],
            username=req.username or current["username"],
            password=req.password,
            api_key=req.api_key,
        )
    try:
        res = cloud_sync_service.sync_now(
            db,
            password_override=req.password if req else None,
            api_key_override=req.api_key if req else None,
        )
        return {**res, "status": cloud_sync_service.get_status(db)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
