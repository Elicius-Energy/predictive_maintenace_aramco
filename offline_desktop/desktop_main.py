"""
Native Windows Desktop Launcher for Elicius Energy Offline USB Datalogger.

Starts the embedded FastAPI + SQLite + PySerial backend on an ephemeral localhost
port (127.0.0.1) with zero internet dependency, then opens the React dashboard
directly inside a native desktop window (PyWebView / Edge WebView2).
"""
from __future__ import annotations

import argparse
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

# Ensure `app` package is importable both from source and inside PyInstaller bundle
_HERE = Path(__file__).resolve().parent
_BACKEND_DIR = _HERE / "backend"
if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    _BUNDLE_ROOT = Path(getattr(sys, "_MEIPASS"))
    if str(_BUNDLE_ROOT) not in sys.path:
        sys.path.insert(0, str(_BUNDLE_ROOT))
elif _BACKEND_DIR.exists() and str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.config import get_data_dir  # noqa: E402


def _configure_logging() -> Path:
    data_dir = get_data_dir()
    log_path = data_dir / "offline_desktop.log"

    # When packaged with PyInstaller `console=False` on Windows, sys.stdout/stderr are None.
    # Redirect them to the log file so libraries never crash checking `.write()` or `.isatty()`.
    if sys.stdout is None or sys.stderr is None:
        log_stream = open(log_path, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_stream
        if sys.stderr is None:
            sys.stderr = log_stream

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.FileHandler(log_path, encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
    )
    return log_path


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        return int(sock.getsockname()[1])


def _wait_for_backend(base_url: str, timeout_sec: float = 20.0) -> bool:
    import httpx

    deadline = time.monotonic() + timeout_sec
    with httpx.Client(trust_env=False, timeout=1.0) as local_client:
        while time.monotonic() < deadline:
            try:
                resp = local_client.get(f"{base_url}/healthz")
                if resp.status_code == 200:
                    return True
            except Exception:
                pass
            time.sleep(0.15)
    return False


def _run_headless_check(base_url: str) -> int:
    import httpx

    checks = [
        ("/healthz", "json"),
        ("/dashboard", "html"),
        ("/api/devices", "json"),
        ("/api/serial/ports", "json"),
        ("/api/serial/status", "json"),
        ("/api/cloud-sync/status", "json"),
    ]
    with httpx.Client(trust_env=False, timeout=5.0) as local_client:
        for path, kind in checks:
            resp = local_client.get(f"{base_url}{path}")
            if resp.status_code != 200:
                logging.error("Headless check failed on %s: HTTP %s", path, resp.status_code)
                return 1
            if kind == "html" and "<!doctype html" not in resp.text.lower():
                logging.error("Headless check expected HTML at %s", path)
                return 1
    logging.info("Headless verification passed cleanly at %s", base_url)
    return 0


def _launch_app_mode_browser_fallback(dashboard_url: str) -> None:
    """Fallback if WebView2 runtime is missing on a bare Windows installation."""
    candidates = []
    if sys.platform.startswith("win"):
        prog_files = [
            os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
            os.environ.get("ProgramFiles", r"C:\Program Files"),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        for base in prog_files:
            if not base:
                continue
            candidates.extend(
                [
                    Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
                    Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe",
                ]
            )

    for exe in candidates:
        if exe.exists():
            logging.info("Opening native app-mode window via %s", exe)
            proc = subprocess.Popen([str(exe), f"--app={dashboard_url}", "--new-window"])
            proc.wait()
            return

    exe_name = shutil.which("msedge") or shutil.which("google-chrome") or shutil.which("chrome")
    if exe_name:
        proc = subprocess.Popen([exe_name, f"--app={dashboard_url}", "--new-window"])
        proc.wait()
        return

    webbrowser.open(dashboard_url)
    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        return


def main() -> int:
    parser = argparse.ArgumentParser(description="Elicius Energy Offline USB Desktop")
    parser.add_argument(
        "--headless-check",
        action="store_true",
        help="Start embedded server, verify endpoints & SPA bundle, and exit.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="Optional fixed localhost port (defaults to an automatic free port).",
    )
    args = parser.parse_args()

    _configure_logging()

    # Ensure WebView2 / Edge / httpx never route 127.0.0.1 through a corporate proxy when offline
    for k in ("NO_PROXY", "no_proxy"):
        existing = os.environ.get(k, "")
        entries = [e.strip() for e in existing.split(",") if e.strip()]
        for host in ("127.0.0.1", "localhost"):
            if host not in entries:
                entries.append(host)
        os.environ[k] = ",".join(entries)

    import uvicorn
    from app.main import app
    from app.services.serial_service import serial_capture_service

    port = args.port or _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    dashboard_url = f"{base_url}/dashboard"

    config = uvicorn.Config(
        app=app,
        host="127.0.0.1",
        port=port,
        log_config=None,  # Safe when frozen with console=False on Windows
        access_log=False,
    )
    server = uvicorn.Server(config)

    server_thread = threading.Thread(target=server.run, name="elicius-offline-api", daemon=True)
    server_thread.start()

    if not _wait_for_backend(base_url):
        logging.error("Embedded backend failed to start on %s", base_url)
        return 1

    logging.info("Elicius Offline Desktop running at %s", dashboard_url)

    try:
        if args.headless_check:
            return _run_headless_check(base_url)

        try:
            import webview

            try:
                webview.settings["ALLOW_DOWNLOADS"] = True
            except Exception:
                pass

            webview.create_window(
                title="Elicius Energy — Offline USB Datalogger",
                url=dashboard_url,
                width=1420,
                height=900,
                min_size=(1024, 700),
                text_select=True,
            )
            webview.start()
        except Exception as exc:
            logging.warning("PyWebView unavailable (%s); falling back to app-mode window.", exc)
            _launch_app_mode_browser_fallback(dashboard_url)

        return 0
    finally:
        try:
            serial_capture_service.disconnect()
        except Exception:
            pass
        server.should_exit = True
        server_thread.join(timeout=3.0)


if __name__ == "__main__":
    raise SystemExit(main())
