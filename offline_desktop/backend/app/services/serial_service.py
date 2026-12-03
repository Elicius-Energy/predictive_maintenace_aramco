"""
Native Windows USB-UART Serial Capture Service (`pyserial`).
Scans COM ports, streams newline-delimited JSON packets from the connected UART-to-USB converter,
stamps the PC's clock when the meter's offline RTC sends dTS=0, auto-registers unseen devices,
and writes readings directly into local SQLite.
"""
import json
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import serial
import serial.tools.list_ports

from app.db.base import SessionLocal
from app.services.ingest_service import ingest_service

logger = logging.getLogger(__name__)

MIN_VALID_EPOCH = 1577836800  # 2020-01-01T00:00:00Z

TELEMETRY_KEYS = {
    "dID", "machine_id", "deviceId",
    "v12", "v23", "v31", "vll_avg",
    "v1n", "v2n", "v3n", "v_l1_n",
    "i1", "i2", "i3", "i_avg", "i_l1",
    "kw1", "kw2", "kw3", "t_kw", "kw_l1",
    "pf_avg", "t_pf", "freq", "hz",
}

FIELD_ALIASES = {
    "v_l1_n": "v1n",
    "v_l2_n": "v2n",
    "v_l3_n": "v3n",
    "i_l1": "i1",
    "i_l2": "i2",
    "i_l3": "i3",
    "kw_l1": "kw1",
    "kw_l2": "kw2",
    "kw_l3": "kw3",
    "hz": "freq",
    "t_pf": "pf_avg",
}


class SerialCaptureService:
    def __init__(self):
        self._lock = threading.Lock()
        self._ser: Optional[serial.Serial] = None
        self._thread: Optional[threading.Thread] = None
        self._running = False
        self.port: Optional[str] = None
        self.baud_rate: int = 115200
        self.fallback_device_id: Optional[str] = None
        self.rx_count: int = 0
        self.duplicates_count: int = 0
        self.malformed_count: int = 0
        self.last_packet_ts: Optional[str] = None
        self.last_device_id: Optional[str] = None
        self.last_error: Optional[str] = None

    def list_ports(self) -> List[Dict[str, str]]:
        ports = []
        try:
            for p in serial.tools.list_ports.comports():
                desc = p.description or p.device
                if p.device and p.device not in desc:
                    label = f"{p.device} — {desc}"
                else:
                    label = desc
                ports.append({
                    "port": p.device,
                    "description": label,
                    "hwid": p.hwid or "",
                })
        except Exception as exc:
            logger.warning("Error listing COM ports: %s", exc)
        return ports

    def get_status(self) -> Dict[str, Any]:
        return {
            "connected": bool(self._running and self._ser and self._ser.is_open),
            "port": self.port,
            "baud_rate": self.baud_rate,
            "rx_count": self.rx_count,
            "duplicates_count": self.duplicates_count,
            "malformed_count": self.malformed_count,
            "last_packet_ts": self.last_packet_ts,
            "last_device_id": self.last_device_id,
            "last_error": self.last_error,
        }

    def connect(self, port: str, baud_rate: int = 115200, fallback_device_id: Optional[str] = None) -> Dict[str, Any]:
        self.disconnect()
        with self._lock:
            self.last_error = None
            self.port = port
            self.baud_rate = int(baud_rate or 115200)
            self.fallback_device_id = (fallback_device_id or "").strip() or None
            try:
                self._ser = serial.Serial(
                    port=port,
                    baudrate=self.baud_rate,
                    timeout=1.0,
                )
            except Exception as exc:
                self._ser = None
                self._running = False
                self.last_error = f"Could not open {port}: {exc}"
                raise ValueError(self.last_error) from exc

            self._running = True
            self._thread = threading.Thread(target=self._reader_loop, daemon=True)
            self._thread.start()
        return self.get_status()

    def disconnect(self) -> Dict[str, Any]:
        self._running = False
        with self._lock:
            if self._ser is not None:
                try:
                    self._ser.close()
                except Exception:
                    pass
                self._ser = None
        return self.get_status()

    def _reader_loop(self):
        while self._running and self._ser is not None:
            try:
                raw_bytes = self._ser.readline()
                if not raw_bytes:
                    continue
                line = raw_bytes.decode("utf-8", errors="replace")
                self.process_raw_line(line, fallback_device_id=self.fallback_device_id)
            except serial.SerialException as exc:
                if self._running:
                    self.last_error = f"USB cable disconnected ({exc})"
                self._running = False
                try:
                    if self._ser:
                        self._ser.close()
                except Exception:
                    pass
                self._ser = None
                break
            except Exception as exc:
                logger.warning("UART read error: %s", exc)
                time.sleep(0.2)

    def process_raw_line(
        self,
        line: str,
        fallback_device_id: Optional[str] = None,
        allow_pc_clock: bool = True,
    ) -> Optional[Dict[str, Any]]:
        trimmed = (line or "").strip()
        if not trimmed:
            return None

        parsed = None
        if trimmed.startswith("{") or trimmed.startswith("["):
            try:
                parsed = json.loads(trimmed)
            except Exception:
                parsed = None

        if parsed is None:
            i = trimmed.find("{")
            j = trimmed.rfind("}")
            if i != -1 and j > i:
                try:
                    parsed = json.loads(trimmed[i : j + 1])
                except Exception:
                    self.malformed_count += 1
                    return None
            elif trimmed.startswith("{"):
                self.malformed_count += 1
                return None
            else:
                return None

        items = parsed if isinstance(parsed, list) else [parsed]
        now_sec = int(time.time())
        cleaned: List[Dict[str, Any]] = []

        for raw_item in items:
            if not isinstance(raw_item, dict):
                continue
            if not any(k in raw_item for k in TELEMETRY_KEYS):
                continue

            item = dict(raw_item)
            for src_k, dst_k in FIELD_ALIASES.items():
                if src_k in item and dst_k not in item:
                    item[dst_k] = item[src_k]

            d_id = item.get("dID") or item.get("machine_id") or item.get("deviceId") or fallback_device_id or "USB_METER_01"
            item["dID"] = str(d_id).strip()

            raw_ts = item.get("dTS")
            ts_valid = False
            if raw_ts is not None and not isinstance(raw_ts, bool):
                try:
                    ts_int = int(float(raw_ts))
                    if MIN_VALID_EPOCH <= ts_int <= now_sec + 86400:
                        item["dTS"] = ts_int
                        ts_valid = True
                except (ValueError, TypeError, OverflowError):
                    pass

            if not ts_valid:
                if allow_pc_clock:
                    item["dTS"] = now_sec
                    item["_ts_source"] = "pc_clock"
                else:
                    continue

            item["_ingest_source"] = "usb_serial"
            item["_offline_buffered"] = True
            cleaned.append(item)

        if not cleaned:
            return None

        db = SessionLocal()
        try:
            res = ingest_service.process_payload(cleaned, db, auto_register=True)
            self.rx_count += res["inserted"]
            self.duplicates_count += res["duplicate"]
            last = cleaned[-1]
            self.last_device_id = last["dID"]
            self.last_packet_ts = datetime.fromtimestamp(last["dTS"], tz=timezone.utc).isoformat()
            self.last_error = None
            return res
        finally:
            db.close()


serial_capture_service = SerialCaptureService()
