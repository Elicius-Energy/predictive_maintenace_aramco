"""
Offline Desktop Configuration.
Resolves all persistent SQLite databases, Excel reports, and cloud sync settings
under %LOCALAPPDATA%\\EliciusEnergyOffline on Windows (or ~/.elicius_energy_offline on macOS/Linux),
with ELICIUS_OFFLINE_DATA_DIR override for isolated testing.
"""
import os
import sys
from pathlib import Path


def get_data_dir() -> Path:
    override = os.environ.get("ELICIUS_OFFLINE_DATA_DIR")
    if override:
        base = Path(override)
    elif sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        base = Path(local_app) / "EliciusEnergyOffline"
    else:
        base = Path.home() / ".elicius_energy_offline"
    base.mkdir(parents=True, exist_ok=True)
    (base / "reports").mkdir(parents=True, exist_ok=True)
    return base


def get_resource_root() -> Path:
    """Resolve bundled static assets both in development and inside a frozen PyInstaller .exe."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parents[2]


class OfflineSettings:
    PROJECT_NAME: str = "LEDL Motor Energy Monitoring (Offline Desktop)"
    DEFAULT_CLOUD_URL: str = "https://power.eliciusenergy.com"
    MAX_INGEST_BATCH_SIZE: int = 1000

    @property
    def DATA_DIR(self) -> str:
        return str(get_data_dir())

    @property
    def DB_PATH(self) -> str:
        return str(get_data_dir() / "ledl_offline.db")

    @property
    def REPORTS_DIR(self) -> str:
        p = get_data_dir() / "reports"
        p.mkdir(parents=True, exist_ok=True)
        return str(p)

    @property
    def SYNC_CONFIG_PATH(self) -> str:
        return str(get_data_dir() / "cloud_sync_config.json")


settings = OfflineSettings()
