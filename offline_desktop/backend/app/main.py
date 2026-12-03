"""
FastAPI Entry Point for the Standalone Offline Windows Desktop Application.
Serves both `/api/*` endpoints and the compiled React SPA (`frontend_dist/`).
Zero internet, zero MQTT, zero AI/RAG dependencies.
"""
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.cloud_sync_api import router as cloud_sync_router
from app.api.devices import router as devices_router
from app.api.reports import router as reports_router
from app.api.serial_api import router as serial_router
from app.api.studies import router as studies_router
from app.config import get_resource_root, settings
from app.db.init_db import init_db
from app.services.serial_service import serial_capture_service


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield
    serial_capture_service.disconnect()


app = FastAPI(
    title=settings.PROJECT_NAME,
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(devices_router)
app.include_router(studies_router)
app.include_router(reports_router)
app.include_router(serial_router)
app.include_router(cloud_sync_router)


@app.get("/healthz")
@app.get("/api/health")
def healthcheck():
    return {
        "status": "healthy",
        "mode": "offline_desktop",
        "service": settings.PROJECT_NAME,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


def _resolve_frontend_dist() -> Path:
    candidates = [
        get_resource_root() / "frontend_dist",
        get_resource_root() / "frontend" / "dist",
        Path(__file__).resolve().parents[1] / "frontend_dist",
    ]
    for c in candidates:
        if (c / "index.html").is_file():
            return c
    return candidates[0]


_dist_dir = _resolve_frontend_dist()
if (_dist_dir / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=str(_dist_dir / "assets")), name="assets")


@app.get("/{full_path:path}", include_in_schema=False)
def serve_spa(full_path: str):
    dist_dir = _resolve_frontend_dist()
    index_file = dist_dir / "index.html"
    if not index_file.is_file():
        return {"status": "offline_backend_ready", "hint": "Build offline_desktop/frontend to serve UI"}

    if full_path:
        candidate = (dist_dir / full_path).resolve()
        if dist_dir.resolve() in candidate.parents and candidate.is_file():
            return FileResponse(str(candidate))

    return FileResponse(str(index_file))
