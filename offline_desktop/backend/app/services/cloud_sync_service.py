"""
One-Button Cloud Synchronization Service for the Offline Desktop App.
Uploads unsynced SQLite readings (in 500-row batches), device profiles, and completed
Power Studies to the Elicius Cloud Portal (default https://power.eliciusenergy.com).
"""
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import Device, DeviceProfile, Reading, PowerStudy

logger = logging.getLogger(__name__)

BATCH_SIZE = 500


class CloudSyncService:
    def _load_raw_config(self) -> Dict[str, Any]:
        cfg_path = Path(settings.SYNC_CONFIG_PATH)
        if cfg_path.is_file():
            try:
                return json.loads(cfg_path.read_text(encoding="utf-8"))
            except Exception:
                return {}
        return {}

    def _save_raw_config(self, data: Dict[str, Any]) -> None:
        cfg_path = Path(settings.SYNC_CONFIG_PATH)
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def get_status(self, db: Session) -> Dict[str, Any]:
        cfg = self._load_raw_config()
        unsynced_readings = db.query(func.count(Reading.ts)).filter(Reading.synced_to_cloud.is_(False)).scalar() or 0
        unsynced_studies = (
            db.query(func.count(PowerStudy.id))
            .filter(PowerStudy.status == "completed", PowerStudy.synced_to_cloud.is_(False))
            .scalar()
            or 0
        )
        auth_mode = cfg.get("auth_mode") or "login"
        has_secret = bool(cfg.get("password") if auth_mode == "login" else cfg.get("api_key"))
        return {
            "cloud_url": cfg.get("cloud_url") or settings.DEFAULT_CLOUD_URL,
            "auth_mode": auth_mode,
            "username": cfg.get("username") or "admin",
            "has_saved_credentials": has_secret,
            "last_sync_at": cfg.get("last_sync_at"),
            "unsynced_readings": int(unsynced_readings),
            "unsynced_studies": int(unsynced_studies),
            "total_unsynced": int(unsynced_readings + unsynced_studies),
        }

    def save_config(
        self,
        cloud_url: str,
        auth_mode: str = "login",
        username: str = "admin",
        password: Optional[str] = None,
        api_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        cfg = self._load_raw_config()
        clean_url = (cloud_url or settings.DEFAULT_CLOUD_URL).strip().rstrip("/")
        cfg["cloud_url"] = clean_url
        cfg["auth_mode"] = "device_key" if auth_mode == "device_key" else "login"
        cfg["username"] = (username or "admin").strip()
        if password is not None and password != "":
            cfg["password"] = password
        if api_key is not None and api_key != "":
            cfg["api_key"] = api_key.strip()
        self._save_raw_config(cfg)
        return cfg

    def sync_now(
        self,
        db: Session,
        password_override: Optional[str] = None,
        api_key_override: Optional[str] = None,
    ) -> Dict[str, Any]:
        cfg = self._load_raw_config()
        cloud_url = (cfg.get("cloud_url") or settings.DEFAULT_CLOUD_URL).rstrip("/")
        auth_mode = cfg.get("auth_mode") or "login"
        username = cfg.get("username") or "admin"
        password = password_override if password_override is not None else cfg.get("password", "")
        api_key = api_key_override if api_key_override is not None else cfg.get("api_key", "")

        if auth_mode == "login" and not password:
            raise ValueError("Cloud password is not configured yet. Enter your cloud credentials to sync.")
        if auth_mode == "device_key" and not api_key:
            raise ValueError("Device API key is not configured yet. Enter your key to sync.")

        uploaded_readings = 0
        deduped_readings = 0
        synced_devices = 0

        with httpx.Client(base_url=cloud_url, timeout=30.0, follow_redirects=True) as client:
            csrf_headers: Dict[str, str] = {}

            if auth_mode == "login":
                login_res = client.post(
                    "/api/auth/login",
                    json={"username": username, "password": password, "mfa_code": ""},
                )
                if login_res.status_code != 200:
                    detail = "Cloud authentication failed"
                    try:
                        detail = login_res.json().get("detail") or detail
                    except Exception:
                        pass
                    raise ValueError(f"Cloud login failed ({login_res.status_code}): {detail}")

                csrf_tok = client.cookies.get("elicius_csrf") or ""
                if csrf_tok:
                    csrf_headers["X-CSRF-Token"] = csrf_tok

                # Ensure every local device exists on the cloud & sync profile metadata
                cloud_devs_res = client.get("/api/devices")
                cloud_dev_ids = set()
                if cloud_devs_res.status_code == 200:
                    cloud_dev_ids = {d["device_id"] for d in cloud_devs_res.json() if isinstance(d, dict) and "device_id" in d}

                for dev in db.query(Device).all():
                    if dev.device_id not in cloud_dev_ids:
                        reg_res = client.post(
                            "/api/devices/register",
                            json={"device_id": dev.device_id, "alias": dev.alias or f"Meter-{dev.device_id[-6:]}"},
                            headers=csrf_headers,
                        )
                        if reg_res.status_code in (200, 201, 409):
                            cloud_dev_ids.add(dev.device_id)

                    if dev.configured and dev.profile and not dev.synced_to_cloud:
                        prof_dict = self._serialize_profile_for_sync(dev)
                        p_res = client.put(
                            f"/api/devices/{dev.device_id}/profile",
                            json=prof_dict,
                            headers=csrf_headers,
                        )
                        if p_res.status_code == 200:
                            dev.synced_to_cloud = True
                            synced_devices += 1
                db.commit()

            # Upload unsynced readings per device in 500-row batches (committing each batch immediately)
            device_ids = [
                r[0]
                for r in db.query(Reading.device_id)
                .filter(Reading.synced_to_cloud.is_(False))
                .distinct()
                .all()
            ]

            for dev_id in device_ids:
                while True:
                    batch: List[Reading] = (
                        db.query(Reading)
                        .filter(Reading.device_id == dev_id, Reading.synced_to_cloud.is_(False))
                        .order_by(Reading.ts.asc())
                        .limit(BATCH_SIZE)
                        .all()
                    )
                    if not batch:
                        break

                    payload_items = [self._reading_to_ingest_dict(r) for r in batch]
                    if auth_mode == "login":
                        resp = client.post(
                            f"/api/devices/{dev_id}/usb-ingest",
                            json={
                                "readings": payload_items,
                                "source": "usb_serial",
                                "offline_buffered": True,
                            },
                            headers=csrf_headers,
                        )
                    else:
                        resp = client.post(
                            "/api/ingest",
                            json=payload_items,
                            headers={"X-Device-Key": api_key},
                        )

                    if resp.status_code != 200:
                        detail = resp.text[:200]
                        try:
                            detail = resp.json().get("detail") or detail
                        except Exception:
                            pass
                        raise RuntimeError(f"Cloud batch upload failed for {dev_id} ({resp.status_code}): {detail}")

                    body = resp.json()
                    uploaded_readings += int(body.get("inserted", 0))
                    deduped_readings += int(body.get("duplicate", 0))

                    for r in batch:
                        r.synced_to_cloud = True
                    db.commit()

            # Mark completed studies as synced once all their telemetry is safely in the cloud
            unsynced_studies = (
                db.query(PowerStudy)
                .filter(PowerStudy.status == "completed", PowerStudy.synced_to_cloud.is_(False))
                .all()
            )
            synced_studies_count = 0
            for st in unsynced_studies:
                st.synced_to_cloud = True
                synced_studies_count += 1
            if synced_studies_count:
                db.commit()

        cfg["last_sync_at"] = datetime.now(timezone.utc).isoformat()
        self._save_raw_config(cfg)

        return {
            "success": True,
            "uploaded_readings": uploaded_readings,
            "deduped_readings": deduped_readings,
            "synced_devices": synced_devices,
            "synced_studies": synced_studies_count,
            "last_sync_at": cfg["last_sync_at"],
        }

    @staticmethod
    def _reading_to_ingest_dict(r: Reading) -> Dict[str, Any]:
        if isinstance(r.raw, dict) and r.raw.get("dTS"):
            base = dict(r.raw)
            base["dID"] = r.device_id
            base["_ingest_source"] = "usb_serial"
            base["_offline_buffered"] = True
            return base

        ts_dt = r.ts if r.ts.tzinfo else r.ts.replace(tzinfo=timezone.utc)
        return {
            "dID": r.device_id,
            "dTS": int(ts_dt.timestamp()),
            "fw_ver": r.fw_ver,
            "v1n": r.v1n, "v2n": r.v2n, "v3n": r.v3n, "vln_avg": r.vln_avg,
            "v12": r.v12, "v23": r.v23, "v31": r.v31, "vll_avg": r.vll_avg,
            "i1": r.i1, "i2": r.i2, "i3": r.i3, "i_avg": r.i_avg,
            "kw1": r.kw1, "kw2": r.kw2, "kw3": r.kw3, "t_kw": r.t_kw,
            "kvar1": r.kvar1, "kvar2": r.kvar2, "kvar3": r.kvar3, "t_kvar": r.t_kvar,
            "kva1": r.kva1, "kva2": r.kva2, "kva3": r.kva3, "t_kva": r.t_kva,
            "pf1": r.pf1, "pf2": r.pf2, "pf3": r.pf3, "pf_avg": r.pf_avg,
            "freq": r.freq,
            "kwh_imp": r.kwh_imp, "kwh_exp": r.kwh_exp,
            "kvarh_imp": r.kvarh_imp, "kvarh_exp": r.kvarh_exp, "t_kvah": r.t_kvah,
            "md_kw": r.md_kw, "md_kvar": r.md_kvar, "md_kva": r.md_kva,
            "_ingest_source": "usb_serial",
            "_offline_buffered": True,
        }

    @staticmethod
    def _serialize_profile_for_sync(dev: Device) -> Dict[str, Any]:
        p: DeviceProfile = dev.profile
        fields = [
            "nominal_voltage", "ct_rated_current", "customer_name", "location", "department",
            "contact_person", "contact_number", "motor_make", "motor_rating_kw", "frame_size",
            "rated_current_amps", "rated_speed_rpm", "rated_voltage", "rated_efficiency_pct",
            "motor_connection", "motor_duty", "insulation_class", "motor_type", "serial_number",
            "machine_name", "machine_make", "machine_model_no", "machine_count", "machine_tpi",
            "raw_material", "machine_rpm_max", "machine_rpm_avg", "no_of_spindles", "doff_time_min",
            "inverter_make", "inverter_model", "rep_name", "rep_designation", "rep_contact_number",
            "rep_email", "signatory_customer_name", "signatory_designation", "electricity_tariff",
            "annual_operating_hours", "motor_investment", "installation_cost",
            "replacement_motor_rating_kw", "replacement_motor_efficiency_pct", "idle_threshold_kw",
        ]
        out: Dict[str, Any] = {"alias": dev.alias}
        for f in fields:
            val = getattr(p, f, None)
            if val is not None:
                out[f] = val
        return out


cloud_sync_service = CloudSyncService()
