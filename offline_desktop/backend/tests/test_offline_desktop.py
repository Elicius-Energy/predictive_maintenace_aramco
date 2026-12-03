"""
Comprehensive automated tests for the standalone Offline Windows USB Desktop application.
Verifies:
  1. Zero internet / zero MQTT / zero AI dependencies.
  2. UART-to-USB JSON parsing, noise filtering, dTS=0 PC-clock stamping, auto-registration,
     and 3P3W quadrature (-90/+90 deg) normalization.
  3. Direct unauthenticated Dashboard/API routes, Power Studies, Smart ROI, and 5-sheet Excel + CSV export.
  4. One-button `Send to Cloud` 500-row batching and partial-failure resume safety.
"""
from __future__ import annotations

import io
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import httpx
import openpyxl
import pytest
from fastapi.testclient import TestClient


# Point offline app to an isolated temp directory BEFORE importing `app.*`
_TEST_DATA_DIR = tempfile.mkdtemp(prefix="elicius_offline_test_")
os.environ["ELICIUS_OFFLINE_DATA_DIR"] = _TEST_DATA_DIR

from app.config import settings  # noqa: E402
from app.db.base import Base, SessionLocal, get_engine  # noqa: E402
from app.db.models import Device, PowerStudy, Reading  # noqa: E402
from app.main import app  # noqa: E402
from app.services.cloud_sync_service import cloud_sync_service  # noqa: E402
from app.services.ingest_service import ingest_service  # noqa: E402
from app.services.serial_service import SerialCaptureService  # noqa: E402


@pytest.fixture(autouse=True)
def clean_db():
    Base.metadata.drop_all(bind=get_engine())
    Base.metadata.create_all(bind=get_engine())
    cfg_file = Path(settings.SYNC_CONFIG_PATH)
    if cfg_file.exists():
        cfg_file.unlink()
    yield


def test_zero_ai_and_mqtt_imports_in_offline_codebase():
    offline_root = Path(__file__).resolve().parents[2]
    banned_tokens = [
        "import openai",
        "from openai",
        "faiss",
        "sentence_transformers",
        "paho.mqtt",
        "FloatingChat",
        "PhotoCaptureControls",
        "machineScreenOcr",
    ]
    checked_files = 0
    for ext in ("*.py", "*.ts", "*.tsx"):
        for path in offline_root.rglob(ext):
            if "tests" in path.parts or "dist" in path.parts or "frontend_dist" in path.parts or ".venv" in str(path):
                continue
            text = path.read_text(encoding="utf-8")
            checked_files += 1
            for token in banned_tokens:
                assert token not in text, f"Found banned AI/MQTT reference '{token}' in {path}"
    assert checked_files >= 25


def test_serial_uart_line_processing_pc_clock_and_3p3w_quadrature():
    svc = SerialCaptureService()

    # 1. Boot banners / debug text should be ignored cleanly without incrementing malformed_count
    assert svc.process_raw_line("") is None
    assert svc.process_raw_line("LEDL UART Bootloader v2.4 Ready...") is None
    assert svc.malformed_count == 0

    # 2. Truncated JSON line increments malformed_count safely without raising
    assert svc.process_raw_line('{"dID":"002D00209999","v12":415.2') is None
    assert svc.malformed_count == 1

    # 3. Prefixed UART log line with dTS=0 and 3P3W quadrature (-90/+90 deg) signature
    # Balanced 415V L-L, 20A motor at true PF=0.85 (S_elem = 8.30 kVA):
    # Element 1 (+90 deg): kw1 = -4.37, kvar1 = +7.05
    # Element 3 (-90 deg): kw3 = +4.37, kvar3 = -7.05
    uart_line = (
        '[UART0 13:05:12] {"dID":"002D00203335471399990001","dTS":0,'
        '"v1n":0,"v2n":0,"v3n":0,"v12":415.0,"v23":415.0,"v31":415.0,"vll_avg":415.0,'
        '"i1":20.0,"i2":20.0,"i3":20.0,"i_avg":20.0,'
        '"kw1":-4.37,"kw2":0.0,"kw3":4.37,"t_kw":0.0,'
        '"kvar1":7.05,"kvar2":0.0,"kvar3":-7.05,"t_kvar":0.0,'
        '"kva1":8.30,"kva2":0.0,"kva3":8.30,"t_kva":14.38,'
        '"pf1":-0.527,"pf2":0.0,"pf3":0.527,"pf_avg":0.0,"freq":50.02,"kwh_imp":124}'
    )
    res = svc.process_raw_line(uart_line)
    assert res is not None
    assert res["inserted"] == 1
    assert svc.rx_count == 1

    db = SessionLocal()
    try:
        dev = db.query(Device).filter(Device.device_id == "002D00203335471399990001").first()
        assert dev is not None, "Unseen USB meter dID must auto-register"
        assert dev.profile is not None
        assert dev.synced_to_cloud is False

        row = db.query(Reading).filter(Reading.device_id == "002D00203335471399990001").first()
        assert row is not None
        assert row.synced_to_cloud is False
        # dTS=0 was stamped with PC UTC clock (within last 60s)
        now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
        row_utc = row.ts.replace(tzinfo=None)
        assert abs((now_utc - row_utc).total_seconds()) < 60
        # 3P3W quadrature normalization fixed negative element kw1 into balanced positive phase powers!
        assert row.kw1 > 3.5 and row.kw2 > 3.5 and row.kw3 > 3.5
        assert abs((row.kw1 + row.kw2 + row.kw3) - 12.22) < 0.25
        assert dev.status in ("Normal", "New – not configured")
    finally:
        db.close()


def test_direct_dashboard_routes_studies_roi_and_excel_export():
    with TestClient(app) as client:
        # 1. Direct dashboard route serves compiled offline React SPA without login redirect
        dash_res = client.get("/dashboard")
        assert dash_res.status_code == 200
        assert "<!doctype html" in dash_res.text.lower()

        # 2. Import UART log file via API
        base_epoch = int((datetime.now(timezone.utc) - timedelta(minutes=20)).timestamp())
        lines = []
        for idx in range(15):
            pkt = {
                "dID": "USB_RINGFRAME_01",
                "dTS": base_epoch + idx * 60,
                "v12": 414.5,
                "v23": 415.2,
                "v31": 414.8,
                "vll_avg": 414.8,
                "v1n": 239.4,
                "v2n": 239.7,
                "v3n": 239.5,
                "i1": 28.4,
                "i2": 28.6,
                "i3": 28.5,
                "i_avg": 28.5,
                "kw1": 5.8,
                "kw2": 5.85,
                "kw3": 5.82,
                "t_kw": 17.47,
                "pf1": 0.86,
                "pf2": 0.86,
                "pf3": 0.86,
                "pf_avg": 0.86,
                "freq": 50.01,
                "kwh_imp": round(1000.0 + idx * 0.29, 3),
            }
            lines.append(json.dumps(pkt))

        import_res = client.post(
            "/api/serial/import-file",
            json={"content": "\n".join(lines)},
        )
        assert import_res.status_code == 200
        assert import_res.json()["inserted"] == 15

        # 3. Verify unauthenticated device list, live KPIs, summary, and trends
        devs = client.get("/api/devices").json()
        assert any(d["device_id"] == "USB_RINGFRAME_01" for d in devs)

        # Configure motor profile
        prof_res = client.put(
            "/api/devices/USB_RINGFRAME_01/profile",
            json={
                "alias": "Ringframe #4 Offline",
                "customer_name": "Lakshmi Mills",
                "motor_make": "LEDL",
                "motor_rating_kw": 22.0,
                "rated_efficiency_pct": 90.5,
                "electricity_tariff": 8.5,
                "annual_operating_hours": 8000,
            },
        )
        assert prof_res.status_code == 200

        live_res = client.get("/api/devices/USB_RINGFRAME_01/live")
        assert live_res.status_code == 200
        assert live_res.json()["power"]["total"] > 17.0

        start_iso = datetime.fromtimestamp(base_epoch - 60, tz=timezone.utc).isoformat()
        end_iso = datetime.fromtimestamp(base_epoch + 1200, tz=timezone.utc).isoformat()

        sum_res = client.get(
            "/api/devices/USB_RINGFRAME_01/summary",
            params={"start_time": start_iso, "end_time": end_iso},
        )
        assert sum_res.status_code == 200
        assert sum_res.json()["avg_kw"] > 17.0

        # 4. Start & Stop Power Study offline
        st_start = client.post(
            "/api/devices/USB_RINGFRAME_01/studies/start",
            json={"customer_name": "Lakshmi Mills"},
        )
        assert st_start.status_code == 200
        assert st_start.json()["study_code"].startswith("LEDL")

        st_stop = client.post(
            "/api/devices/USB_RINGFRAME_01/studies/stop",
            json={"customer_name": "Lakshmi Mills"},
        )
        assert st_stop.status_code == 200
        assert st_stop.json()["status"] == "completed"

        # 5. Deterministic Smart ROI context & calculation
        roi_ctx = client.get("/api/devices/USB_RINGFRAME_01/smart-roi")
        assert roi_ctx.status_code == 200
        roi_res = client.post(
            "/api/devices/USB_RINGFRAME_01/smart-roi-calculate",
            json={
                "avg_kw": 17.47,
                "current_eff": 90.5,
                "candidate_eff": 94.6,
                "candidate_kw": 22.0,
                "rated_kw": 22.0,
                "annual_hours": 8000,
                "tariff": 8.5,
                "motor_investment": 95000,
                "installation_cost": 5000,
            },
        )
        assert roi_res.status_code == 200
        assert roi_res.json()["annual_saving_kwh"] > 0

        # 6. Generate 5-sheet Excel report & Raw CSV offline
        xlsx_res = client.post(
            "/api/reports/generate",
            json={
                "device_id": "USB_RINGFRAME_01",
                "start_time": start_iso,
                "end_time": end_iso,
                "include_ai_summary": False,
            },
        )
        assert xlsx_res.status_code == 200
        wb = openpyxl.load_workbook(io.BytesIO(xlsx_res.content))
        assert wb.sheetnames == [
            "Energy Reading Report",
            "Energy Saving & ROI",
            "Analysis",
            "Data",
            "Data Summery sheet",
            "Charts",
        ]

        csv_res = client.get(
            "/api/reports/raw-data",
            params={"device_id": "USB_RINGFRAME_01", "start_time": start_iso, "end_time": end_iso},
        )
        assert csv_res.status_code == 200
        assert "USB_RINGFRAME_01" in csv_res.text


def test_cloud_sync_500_row_batching_and_partial_failure_resume():
    db = SessionLocal()
    try:
        base_ts = 1730000000
        rows = [
            {
                "dID": "SYNC_METER_650",
                "dTS": base_ts + i,
                "vll_avg": 415.0,
                "i_avg": 15.0,
                "t_kw": 9.2,
                "pf_avg": 0.85,
                "freq": 50.0,
                "kwh_imp": 100.0 + i * 0.01,
            }
            for i in range(650)
        ]
        res = ingest_service.process_payload(rows, db, auto_register=True)
        assert res["inserted"] == 650

        dev = db.query(Device).filter(Device.device_id == "SYNC_METER_650").first()
        dev.configured = True
        dev.alias = "Sync Test Meter"
        dev.profile.customer_name = "Test Mill"

        study = PowerStudy(
            study_code="LEDL0001",
            device_id="SYNC_METER_650",
            customer_name="Test Mill",
            status="completed",
            started_at=datetime.fromtimestamp(base_ts, tz=timezone.utc),
            stopped_at=datetime.fromtimestamp(base_ts + 650, tz=timezone.utc),
            duration_seconds=650,
            energy_kwh=6.5,
            kwh_per_running_hour=36.0,
            synced_to_cloud=False,
        )
        db.add(study)
        db.commit()

        status_before = cloud_sync_service.get_status(db)
        assert status_before["unsynced_readings"] == 650
        assert status_before["unsynced_studies"] == 1

        cloud_sync_service.save_config(
            cloud_url="https://power.eliciusenergy.com",
            auth_mode="login",
            username="admin",
            password="test-secret-password",
        )

        batch_calls = []
        fail_second_batch = True

        def mock_handler(request: httpx.Request) -> httpx.Response:
            nonlocal fail_second_batch
            path = request.url.path
            if path == "/api/auth/login":
                return httpx.Response(
                    200,
                    json={"username": "admin", "role": "admin"},
                    headers={"set-cookie": "elicius_csrf=csrf123; Path=/"},
                )
            if path == "/api/devices":
                return httpx.Response(200, json=[])
            if path == "/api/devices/register":
                return httpx.Response(200, json={"device_id": "SYNC_METER_650"})
            if path == "/api/devices/SYNC_METER_650/profile":
                return httpx.Response(200, json={"status": "updated"})
            if path == "/api/devices/SYNC_METER_650/usb-ingest":
                body = json.loads(request.content.decode("utf-8"))
                count = len(body["readings"])
                batch_calls.append(count)
                if len(batch_calls) == 2 and fail_second_batch:
                    return httpx.Response(503, json={"detail": "Temporary network drop"})
                return httpx.Response(200, json={"inserted": count, "duplicate": 0})
            return httpx.Response(404, json={"detail": f"Unhandled {path}"})

        transport = httpx.MockTransport(mock_handler)
        orig_client = httpx.Client

        def patched_client(*args, **kwargs):
            kwargs["transport"] = transport
            return orig_client(*args, **kwargs)

        # First attempt: Batch 1 (500 rows) succeeds and commits; Batch 2 (150 rows) drops connection!
        with patch("app.services.cloud_sync_service.httpx.Client", side_effect=patched_client):
            with pytest.raises(RuntimeError, match="Temporary network drop"):
                cloud_sync_service.sync_now(db)

        assert batch_calls == [500, 150]
        mid_status = cloud_sync_service.get_status(db)
        assert mid_status["unsynced_readings"] == 150, "First 500-row batch must remain safely marked synced"
        assert mid_status["unsynced_studies"] == 1

        # Second attempt (internet restored): uploads ONLY the remaining 150 rows!
        fail_second_batch = False
        batch_calls.clear()
        with patch("app.services.cloud_sync_service.httpx.Client", side_effect=patched_client):
            sync_result = cloud_sync_service.sync_now(db)

        assert batch_calls == [150]
        assert sync_result["uploaded_readings"] == 150
        assert sync_result["synced_studies"] == 1

        after_status = cloud_sync_service.get_status(db)
        assert after_status["unsynced_readings"] == 0
        assert after_status["unsynced_studies"] == 0
        assert after_status["total_unsynced"] == 0
    finally:
        db.close()
