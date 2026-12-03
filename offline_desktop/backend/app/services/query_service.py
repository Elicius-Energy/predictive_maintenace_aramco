"""
Query Service for Elicius Energy Motor Energy Monitoring.
Handles continuous aggregate retrieval, data point capping, trapezoidal energy integration with gaps,
energy-weighted power factor, running vs idle time, and period summaries.
"""
from datetime import datetime, timezone, timedelta
import math
from typing import Dict, Any, List, Optional, Tuple
from sqlalchemy import text, desc, cast, String, func
from sqlalchemy.orm import Session
from app.db.models import Device, DeviceProfile, Reading, Alert


def compute_true_pf(
    t_kw: Optional[float],
    v1n: Optional[float] = None,
    v2n: Optional[float] = None,
    v3n: Optional[float] = None,
    vll_avg: Optional[float] = None,
    v12: Optional[float] = None,
    v23: Optional[float] = None,
    v31: Optional[float] = None,
    i1: Optional[float] = None,
    i2: Optional[float] = None,
    i3: Optional[float] = None,
    i_avg: Optional[float] = None,
) -> Optional[float]:
    """
    Calculate True Power Factor = |P_kW| / S_kVA from measured voltages, currents, and active power.
    Uses per-phase apparent power (V1N*I1 + V2N*I2 + V3N*I3)/1000 when 3-phase L-N voltages & phase
    currents are available; if i2 == 0 while i1, i3 > 0.2 (2-CT 3P3W mode), estimates i2 = (i1+i3)/2;
    falls back to sqrt(3) * V_LL_avg * I_avg / 1000.
    Clamped to [0.0, 1.0] and rounded to 3 decimal places.
    """
    if t_kw is None:
        return None
    i2_eff = i2
    if (i2 is None or i2 == 0.0) and (i1 or 0.0) > 0.2 and (i3 or 0.0) > 0.2:
        i2_eff = ((i1 or 0.0) + (i3 or 0.0)) / 2.0

    s_kva = 0.0
    if (
        v1n is not None and v2n is not None and v3n is not None
        and i1 is not None and i2_eff is not None and i3 is not None
        and (v1n > 0 or v2n > 0 or v3n > 0)
        and (i1 > 0 or i2_eff > 0 or i3 > 0)
    ):
        s_kva = (abs(v1n) * abs(i1) + abs(v2n) * abs(i2_eff) + abs(v3n) * abs(i3)) / 1000.0
    else:
        v_ll = vll_avg
        if v_ll is None:
            v_vals = [v for v in (v12, v23, v31) if v is not None and v > 0]
            v_ll = sum(v_vals) / len(v_vals) if v_vals else None
        if v_ll is None:
            vn_vals = [v for v in (v1n, v2n, v3n) if v is not None and v > 0]
            v_ll = (sum(vn_vals) / len(vn_vals)) * math.sqrt(3.0) if vn_vals else None

        i_val = i_avg
        if (i2 is None or i2 == 0.0) and (i1 or 0.0) > 0.2 and (i3 or 0.0) > 0.2:
            i_val = ((i1 or 0.0) + (i3 or 0.0)) / 2.0
        elif i_val is None:
            i_vals = [i for i in (i1, i2_eff, i3) if i is not None and i >= 0]
            i_val = sum(i_vals) / len(i_vals) if i_vals else None

        if v_ll is not None and v_ll > 0 and i_val is not None and i_val > 0:
            s_kva = (math.sqrt(3.0) * v_ll * i_val) / 1000.0

    if s_kva <= 1e-6:
        return None
    pf = abs(t_kw) / s_kva
    return round(min(1.0, max(0.0, pf)), 3)


class QueryService:
    """Service providing aggregated telemetry queries and engineering calculations."""

    MAX_CHART_POINTS = 5000

    def get_live_cards(self, device_id: str, db: Session) -> Dict[str, Any]:
        """
        Fetch data for the Six Live Cards on the dashboard:
        Voltage, Current, Power, Energy, Power Factor, Frequency,
        plus overall status and per-phase chips.
        """
        device = db.query(Device).filter(Device.device_id == device_id).first()
        if not device:
            return {"error": "Device not found"}

        latest = (
            db.query(Reading)
            .filter(Reading.device_id == device_id, Reading.t_kw.isnot(None))
            .order_by(desc(Reading.ts))
            .first()
        )

        now_utc = datetime.now(timezone.utc)
        last_seen_str = "Never"
        seconds_ago = None
        if device.last_seen:
            dt = device.last_seen
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            seconds_ago = int((now_utc - dt).total_seconds())
            if seconds_ago <= 5:
                last_seen_str = "Just now"
            elif seconds_ago < 60:
                last_seen_str = f"{seconds_ago} s ago"
            elif seconds_ago < 3600:
                last_seen_str = f"{seconds_ago // 60} m ago"
            else:
                last_seen_str = f"{seconds_ago // 3600} h ago"

        # Energy consumed today (since midnight IST)
        IST = timezone(timedelta(hours=5, minutes=30))
        now_ist = datetime.now(timezone.utc).astimezone(IST)
        today_start_ist = now_ist.replace(hour=0, minute=0, second=0, microsecond=0)
        today_start = today_start_ist.astimezone(timezone.utc)
        today_readings = (
            db.query(Reading.ts, Reading.t_kw)
            .filter(Reading.device_id == device_id, Reading.ts >= today_start)
            .order_by(Reading.ts.asc())
            .all()
        )
        today_kwh = self._integrate_energy([(r.ts, r.t_kw) for r in today_readings], expected_interval_s=device.expected_interval_s or 60)

        # Heal any stale 'Communication failure' or retired-rule alerts when data is active
        from app.services.fault_engine import fault_engine
        effective_status = fault_engine.heal_live_device_status(device, db, now_utc)

        # Active open alerts (exclude cleared, operator-acknowledged, and retired rules)
        open_alerts = (
            db.query(Alert)
            .filter(
                Alert.device_id == device_id,
                Alert.cleared_at.is_(None),
                Alert.acknowledged_at.is_(None),
                ~Alert.type.in_(fault_engine.RETIRED_RULE_TYPES)
            )
            .order_by(desc(Alert.started_at))
            .limit(10)
            .all()
        )

        latest_kw1, latest_kw2, latest_kw3 = self._resolve_phase_powers(latest) if latest else (0.0, 0.0, 0.0)
        latest_pf1, latest_pf2, latest_pf3, latest_pf_avg = self._resolve_phase_pfs(latest) if latest else (1.0, 1.0, 1.0, 1.0)
        latest_i2 = latest.i2 if latest else 0.0
        latest_i_avg = latest.i_avg if latest else 0.0
        if latest and (latest_i2 is None or latest_i2 == 0.0) and (latest.i1 or 0.0) > 0.2 and (latest.i3 or 0.0) > 0.2:
            latest_i2 = round(((latest.i1 or 0.0) + (latest.i3 or 0.0)) / 2.0, 2)
            latest_i_avg = round(((latest.i1 or 0.0) + latest_i2 + (latest.i3 or 0.0)) / 3.0, 2)

        latest_raw = latest.raw if (latest and isinstance(latest.raw, dict)) else {}
        latest_source = str(latest_raw.get("_ingest_source") or "mqtt")
        latest_is_offline = bool(
            latest_source in ("usb_serial", "usb_file") or latest_raw.get("_offline_buffered")
        )

        cards = {
            "device_id": device.device_id,
            "alias": device.alias or device.device_id,
            "status": effective_status,
            "status_detail": device.status_detail or {},
            "last_seen_str": last_seen_str,
            "seconds_ago": seconds_ago,
            "data_source": latest_source,
            "is_offline_data": latest_is_offline,
            "voltage": {
                "avg": round(latest.vll_avg, 1) if latest and latest.vll_avg is not None else (round(latest.vln_avg * 1.732, 1) if latest and latest.vln_avg is not None else 0.0),
                "v12": round(latest.v12, 1) if latest and latest.v12 is not None else (round(latest.v1n * 1.732, 1) if latest and latest.v1n is not None else 0.0),
                "v23": round(latest.v23, 1) if latest and latest.v23 is not None else (round(latest.v2n * 1.732, 1) if latest and latest.v2n is not None else 0.0),
                "v31": round(latest.v31, 1) if latest and latest.v31 is not None else (round(latest.v3n * 1.732, 1) if latest and latest.v3n is not None else 0.0),
                "vll_avg": round(latest.vll_avg, 1) if latest and latest.vll_avg is not None else 0.0,
                "v1": round(latest.v12, 1) if latest and latest.v12 is not None else 0.0,
                "v2": round(latest.v23, 1) if latest and latest.v23 is not None else 0.0,
                "v3": round(latest.v31, 1) if latest and latest.v31 is not None else 0.0,
                "unit": "V"
            },
            "current": {
                "avg": round(latest_i_avg, 2) if latest and latest_i_avg is not None else 0.0,
                "i1": round(latest.i1, 2) if latest and latest.i1 is not None else 0.0,
                "i2": round(latest_i2, 2) if latest and latest_i2 is not None else 0.0,
                "i3": round(latest.i3, 2) if latest and latest.i3 is not None else 0.0,
                "unit": "A"
            },
            "power": {
                "total": round(latest.t_kw, 2) if latest and latest.t_kw is not None else 0.0,
                "kw1": round(latest_kw1, 2) if latest_kw1 is not None else 0.0,
                "kw2": round(latest_kw2, 2) if latest_kw2 is not None else 0.0,
                "kw3": round(latest_kw3, 2) if latest_kw3 is not None else 0.0,
                "unit": "kW"
            },
            "energy": {
                "lifetime_kwh": int(latest.kwh_imp) if latest and latest.kwh_imp is not None else 0,
                "today_kwh": round(today_kwh, 2),
                "unit": "kWh"
            },
            "power_factor": {
                "avg": round(latest_pf_avg, 2) if latest_pf_avg is not None else 1.0,
                "pf1": round(latest_pf1, 2) if latest_pf1 is not None else 1.0,
                "pf2": round(latest_pf2, 2) if latest_pf2 is not None else 1.0,
                "pf3": round(latest_pf3, 2) if latest_pf3 is not None else 1.0,
                "unit": ""
            },
            "frequency": {
                "freq": round(latest.freq, 2) if latest and latest.freq is not None else 50.0,
                "unit": "Hz"
            },
            "open_alerts": [
                {
                    "id": a.id,
                    "type": a.type,
                    "phase": a.phase,
                    "severity": a.severity,
                    "started_at": a.started_at.isoformat() if a.started_at else None,
                    "acknowledged_at": a.acknowledged_at.isoformat() if a.acknowledged_at else None,
                    "acknowledged_by": a.acknowledged_by,
                    "details": a.details
                }
                for a in open_alerts
            ]
        }

        # Latest recorded manual physical measurements (Temperature & RPM)
        latest_manual = (
            db.query(Reading)
            .filter(Reading.device_id == device_id, (Reading.temperature.isnot(None) | Reading.rpm.isnot(None)))
            .order_by(desc(Reading.ts))
            .first()
        )
        cards["latest_manual"] = {
            "temperature": latest_manual.temperature,
            "rpm": latest_manual.rpm,
            "ts": latest_manual.ts.isoformat()
        } if latest_manual else None

        # Latest recorded machine HMI screen OCR snapshot
        recent_rows = (
            db.query(Reading.ts, Reading.raw)
            .filter(Reading.device_id == device_id, Reading.raw.isnot(None))
            .order_by(desc(Reading.ts))
            .limit(200)
            .all()
        )
        latest_screen = None
        for r_ts, r_raw in recent_rows:
            if isinstance(r_raw, dict) and r_raw.get("machine_screen"):
                ms_obj = r_raw["machine_screen"]
                latest_screen = {
                    **ms_obj,
                    "ts": ms_obj.get("uploaded_at") or r_ts.isoformat()
                }
                break
        cards["latest_machine_screen"] = latest_screen

        return cards

    def get_trend_charts(
        self,
        device_id: str,
        start_time: datetime,
        end_time: datetime,
        interval: str,
        db: Session
    ) -> Dict[str, Any]:
        """
        Query time-series points for the dashboard charts using the appropriate continuous aggregate.
        interval: '1-minute', '5-minute', or '1-hour'
        Checks point-cap limit (5,000 points) and returns friendly hint if exceeded.
        """
        # Ensure UTC
        if start_time.tzinfo is None:
            start_time = start_time.replace(tzinfo=timezone.utc)
        if end_time.tzinfo is None:
            end_time = end_time.replace(tzinfo=timezone.utc)

        duration_s = (end_time - start_time).total_seconds()
        interval_seconds = 60 if interval == "1-minute" else (300 if interval == "5-minute" else 3600)
        expected_points = int(duration_s / interval_seconds)

        if expected_points > self.MAX_CHART_POINTS:
            return {
                "hint": "Choose 5-minute or 1-hour interval for this long period",
                "points": [],
                "alert_windows": []
            }

        # Query readings in window using lightweight column tuples (skipping large JSONB 'raw' blobs)
        readings = (
            db.query(
                Reading.ts, Reading.t_kw, Reading.kw1, Reading.kw2, Reading.kw3,
                Reading.vll_avg, Reading.vln_avg,
                Reading.v12, Reading.v23, Reading.v31,
                Reading.v1n, Reading.v2n, Reading.v3n,
                Reading.i_avg, Reading.i1, Reading.i2, Reading.i3,
                Reading.pf_avg, Reading.pf1, Reading.pf2, Reading.pf3,
                Reading.freq, Reading.temperature, Reading.rpm
            )
            .filter(
                Reading.device_id == device_id,
                Reading.ts >= start_time,
                Reading.ts <= end_time
            )
            .order_by(Reading.ts.asc())
            .all()
        )

        # Fetch only rows that have machine_screen OCR data (typically 0 to a few rows)
        screen_rows = (
            db.query(Reading.ts, Reading.raw)
            .filter(
                Reading.device_id == device_id,
                Reading.ts >= start_time,
                Reading.ts <= end_time,
                Reading.raw.isnot(None),
                cast(Reading.raw, String).like('%"machine_screen"%')
            )
            .all()
        )
        screen_by_ts = {
            (int(r_ts.timestamp()) if r_ts.tzinfo else int(r_ts.replace(tzinfo=timezone.utc).timestamp())): r_raw.get("machine_screen")
            for r_ts, r_raw in screen_rows
            if isinstance(r_raw, dict) and isinstance(r_raw.get("machine_screen"), dict)
        }

        # Lightweight lookup of timestamps ingested via USB / offline datalogger
        usb_ts_rows = (
            db.query(Reading.ts)
            .filter(
                Reading.device_id == device_id,
                Reading.ts >= start_time,
                Reading.ts <= end_time,
                Reading.raw.isnot(None),
                cast(Reading.raw, String).like('%"_ingest_source"%')
            )
            .all()
        )
        usb_epoch_set = {
            (int(u_ts.timestamp()) if u_ts.tzinfo else int(u_ts.replace(tzinfo=timezone.utc).timestamp()))
            for (u_ts,) in usb_ts_rows
        }

        # Alerts in window for shaded alert bands
        alerts = (
            db.query(Alert)
            .filter(
                Alert.device_id == device_id,
                Alert.started_at <= end_time,
                (Alert.cleared_at.is_(None) | (Alert.cleared_at >= start_time))
            )
            .all()
        )
        alert_windows = [
            {
                "type": a.type,
                "phase": a.phase,
                "severity": a.severity,
                "start": a.started_at.isoformat(),
                "end": a.cleared_at.isoformat() if a.cleared_at else end_time.isoformat()
            }
            for a in alerts
        ]

        if not readings:
            return {"points": [], "alert_windows": alert_windows, "offline_points_count": 0}

        # Bucket readings by interval
        bucket_map = self._bucket_readings(readings, interval_seconds, start_time, end_time, screen_by_ts, usb_epoch_set)

        # Integrate interval energy (kWh per bucket)
        prev_cum_kwh = 0.0
        offline_points_count = 0
        points = []
        for b_ts, vals in bucket_map.items():
            dt_str = datetime.fromtimestamp(b_ts, tz=timezone.utc).isoformat()
            if not vals:
                # Missing bucket -> nulls for gaps
                points.append({
                    "ts": dt_str,
                    "kwh": None, "cum_kwh": prev_cum_kwh,
                    "kw": None, "kw1": None, "kw2": None, "kw3": None,
                    "v_avg": None, "vll_avg": None, "v12": None, "v23": None, "v31": None,
                    "v1n": None, "v2n": None, "v3n": None,
                    "i_avg": None, "i1": None, "i2": None, "i3": None,
                    "pf_avg": None, "pf1": None, "pf2": None, "pf3": None, "true_pf": None,
                    "freq": None,
                    "temperature": None,
                    "rpm": None,
                    "count_ne": None,
                    "spindle_rpm": None,
                    "tpi": None,
                    "doff_time_min": None,
                    "front_roller_rpm": None,
                    "delivery_speed_m_min": None,
                    "chase_mm": None,
                    "length_m": None,
                    "screen_efficiency_pct": None,
                    "suction_pressure_mm_wc": None,
                    "machine_screen": None,
                    "has_offline_data": False,
                    "offline_samples": 0
                })
            else:
                avg_kw = self._avg([v.get("t_kw") for v in vals])
                if avg_kw is not None:
                    b_kwh = avg_kw * (interval_seconds / 3600.0)
                    prev_cum_kwh += b_kwh
                else:
                    b_kwh = None

                vll_avg = self._avg([v.get("vll_avg") for v in vals])
                vln_avg = self._avg([v.get("vln_avg") for v in vals])
                if vll_avg is not None:
                    v_avg = round(vll_avg, 1)
                elif vln_avg is not None:
                    v_avg = round(vln_avg * 1.732, 1)
                else:
                    v_avg = None

                # Per-phase current fallback for historical data where only i_avg was logged
                i_avg_val = self._safe_round(self._avg([v.get("i_avg") for v in vals]), 2)
                i1_val = self._safe_round(self._avg([v.get("i1") for v in vals]), 2)
                i2_val = self._safe_round(self._avg([v.get("i2") for v in vals]), 2)
                i3_val = self._safe_round(self._avg([v.get("i3") for v in vals]), 2)
                has_3p_current = i1_val is not None
                if i1_val is None and i_avg_val is not None:
                    i1_val, i2_val, i3_val = i_avg_val, i_avg_val, i_avg_val

                # Per-phase voltage fallback for historical data where only vll_avg / v_avg was logged
                vll_val = self._safe_round(vll_avg, 1)
                v12_val = self._safe_round(self._avg([v.get("v12") for v in vals]), 1)
                v23_val = self._safe_round(self._avg([v.get("v23") for v in vals]), 1)
                v31_val = self._safe_round(self._avg([v.get("v31") for v in vals]), 1)
                has_3p_voltage = v12_val is not None
                if v12_val is None and v_avg is not None:
                    v12_val, v23_val, v31_val = v_avg, v_avg, v_avg

                # Per-phase power fallback for historical data
                kw1_val = self._safe_round(self._avg([v.get("kw1") for v in vals]), 2)
                kw2_val = self._safe_round(self._avg([v.get("kw2") for v in vals]), 2)
                kw3_val = self._safe_round(self._avg([v.get("kw3") for v in vals]), 2)
                if kw1_val is None and avg_kw is not None:
                    kw_third = round(avg_kw / 3.0, 2)
                    kw1_val, kw2_val, kw3_val = kw_third, kw_third, kw_third

                # Per-phase PF fallback for historical data
                pf_avg_val = self._safe_round(self._avg([v.get("pf_avg") for v in vals]), 2)
                pf1_val = self._safe_round(self._avg([v.get("pf1") for v in vals]), 2)
                pf2_val = self._safe_round(self._avg([v.get("pf2") for v in vals]), 2)
                pf3_val = self._safe_round(self._avg([v.get("pf3") for v in vals]), 2)
                if pf1_val is None and pf_avg_val is not None:
                    pf1_val, pf2_val, pf3_val = pf_avg_val, pf_avg_val, pf_avg_val

                points.append({
                    "ts": dt_str,
                    "kwh": round(b_kwh, 3) if b_kwh is not None else None,
                    "cum_kwh": round(prev_cum_kwh, 3),
                    "kw": round(avg_kw, 2) if avg_kw is not None else None,
                    "kw1": kw1_val,
                    "kw2": kw2_val,
                    "kw3": kw3_val,
                    "v_avg": v_avg,
                    "vll_avg": vll_val,
                    "v12": v12_val,
                    "v23": v23_val,
                    "v31": v31_val,
                    "v1n": self._safe_round(self._avg([v.get("v1n") for v in vals]), 1),
                    "v2n": self._safe_round(self._avg([v.get("v2n") for v in vals]), 1),
                    "v3n": self._safe_round(self._avg([v.get("v3n") for v in vals]), 1),
                    "i_avg": i_avg_val,
                    "i1": i1_val,
                    "i2": i2_val,
                    "i3": i3_val,
                    "has_3p_current": has_3p_current,
                    "has_3p_voltage": has_3p_voltage,
                    "pf_avg": pf_avg_val,
                    "pf1": pf1_val,
                    "pf2": pf2_val,
                    "pf3": pf3_val,
                    "true_pf": compute_true_pf(
                        avg_kw,
                        v1n=self._avg([v.get("v1n") for v in vals]),
                        v2n=self._avg([v.get("v2n") for v in vals]),
                        v3n=self._avg([v.get("v3n") for v in vals]),
                        vll_avg=vll_val,
                        v12=v12_val,
                        v23=v23_val,
                        v31=v31_val,
                        i1=i1_val,
                        i2=i2_val,
                        i3=i3_val,
                        i_avg=i_avg_val,
                    ),
                    "freq": self._safe_round(self._avg([v.get("freq") for v in vals]), 2),
                    "temperature": self._safe_round(self._avg([v.get("temperature") for v in vals if v.get("temperature") is not None]), 1),
                    "rpm": self._safe_round(self._avg([v.get("rpm") for v in vals if v.get("rpm") is not None]), 0),
                    "count_ne": self._safe_round(self._avg([v.get("count_ne") for v in vals if v.get("count_ne") is not None]), 2),
                    "spindle_rpm": self._safe_round(self._avg([v.get("spindle_rpm") for v in vals if v.get("spindle_rpm") is not None]), 0),
                    "tpi": self._safe_round(self._avg([v.get("tpi") for v in vals if v.get("tpi") is not None]), 2),
                    "doff_time_min": self._safe_round(self._avg([v.get("doff_time_min") for v in vals if v.get("doff_time_min") is not None]), 1),
                    "front_roller_rpm": self._safe_round(self._avg([v.get("front_roller_rpm") for v in vals if v.get("front_roller_rpm") is not None]), 1),
                    "delivery_speed_m_min": self._safe_round(self._avg([v.get("delivery_speed_m_min") for v in vals if v.get("delivery_speed_m_min") is not None]), 2),
                    "chase_mm": self._safe_round(self._avg([v.get("chase_mm") for v in vals if v.get("chase_mm") is not None]), 2),
                    "length_m": self._safe_round(self._avg([v.get("length_m") for v in vals if v.get("length_m") is not None]), 1),
                    "screen_efficiency_pct": self._safe_round(self._avg([v.get("screen_efficiency_pct") for v in vals if v.get("screen_efficiency_pct") is not None]), 1),
                    "suction_pressure_mm_wc": self._safe_round(self._avg([v.get("suction_pressure_mm_wc") for v in vals if v.get("suction_pressure_mm_wc") is not None]), 1),
                    "machine_screen": next((v.get("machine_screen") for v in reversed(vals) if v.get("machine_screen")), None),
                    "has_offline_data": any(v.get("is_offline") for v in vals),
                    "offline_samples": sum(1 for v in vals if v.get("is_offline"))
                })
                if any(v.get("is_offline") for v in vals):
                    offline_points_count += 1

        return {"points": points, "alert_windows": alert_windows, "offline_points_count": offline_points_count}

    def get_period_summary(
        self,
        device_id: str,
        start_time: datetime,
        end_time: datetime,
        db: Session
    ) -> Dict[str, Any]:
        """
        Compute the Period Summary Strip:
        Start Time, End Time, Analysis Period, Idle Time, Energy Consumption (kWh).
        Also includes advanced audit metrics for reports.
        """
        device = db.query(Device).filter(Device.device_id == device_id).first()
        profile = device.profile if device else None

        # Idle threshold: profile.idle_threshold_kw or 5% of motor rating or 0.2 kW
        idle_th = 0.2
        if profile and profile.idle_threshold_kw:
            idle_th = profile.idle_threshold_kw
        elif profile and profile.motor_rating_kw:
            idle_th = profile.motor_rating_kw * 0.05

        # Fetch lightweight column tuples (skipping full ORM instantiation and large JSONB 'raw' blobs)
        readings = (
            db.query(
                Reading.ts, Reading.t_kw, Reading.t_kva, Reading.pf_avg,
                Reading.vll_avg, Reading.vln_avg, Reading.i_avg, Reading.freq,
                Reading.v12, Reading.v23, Reading.v31,
                Reading.v1n, Reading.v2n, Reading.v3n,
                Reading.i1, Reading.i2, Reading.i3,
                Reading.md_kw, Reading.kwh_imp
            )
            .filter(
                Reading.device_id == device_id,
                Reading.ts >= start_time,
                Reading.ts <= end_time
            )
            .order_by(Reading.ts.asc())
            .all()
        )

        expected_interval_s = device.expected_interval_s if device else 60
        duration_s = max((end_time - start_time).total_seconds(), 0)
        duration_hours = duration_s / 3600.0

        if not readings:
            return {
                "start_time": start_time.isoformat(),
                "end_time": end_time.isoformat(),
                "duration_str": self._format_duration(duration_s),
                "energy_kwh": 0.0,
                "idle_time_str": "0 h 0 min (0.0%)",
                "idle_hours": 0.0,
                "running_hours": 0.0,
                "avg_kw": 0.0,
                "avg_pf": None,
                "weighted_pf": None,
                "avg_voltage": None,
                "avg_current": None,
                "avg_frequency": None,
                "duration_hours": round(duration_hours, 2),
                "max_kw": None,
                "min_kw": None,
                "max_demand_kw": None,
                "load_factor": None,
                "voltage_unbalance_pct": None,
                "current_unbalance_pct": None,
                "samples_count": 0,
                "offline_data_samples": 0,
                "data_completeness_pct": 0.0
            }

        # Energy integration (trapezoidal) & idle vs running hours calculation
        total_energy_kwh = 0.0
        total_apparent_kvah = 0.0
        idle_seconds = 0.0
        running_seconds = 0.0
        received_samples = len(readings)

        kw_list = []
        pf_list = []
        v_list = []
        i_list = []
        freq_list = []
        v1n_list = []
        v2n_list = []
        v3n_list = []
        v12_list = []
        v23_list = []
        v31_list = []
        i1_list = []
        i2_list = []
        i3_list = []
        max_demand_kw = 0.0

        for idx in range(len(readings)):
            curr = readings[idx]
            curr_kw = curr.t_kw if curr.t_kw is not None else 0.0
            curr_i2 = curr.i2
            curr_i_avg = curr.i_avg
            if (curr_i2 is None or curr_i2 == 0.0) and (curr.i1 or 0.0) > 0.2 and (curr.i3 or 0.0) > 0.2:
                curr_i2 = ((curr.i1 or 0.0) + (curr.i3 or 0.0)) / 2.0
                curr_i_avg = ((curr.i1 or 0.0) + curr_i2 + (curr.i3 or 0.0)) / 3.0

            curr_true_pf = compute_true_pf(
                curr_kw,
                v1n=curr.v1n, v2n=curr.v2n, v3n=curr.v3n,
                vll_avg=curr.vll_avg, v12=curr.v12, v23=curr.v23, v31=curr.v31,
                i1=curr.i1, i2=curr_i2, i3=curr.i3, i_avg=curr_i_avg,
            )
            curr_kva = (curr_kw / curr_true_pf) if (curr_true_pf and curr_true_pf > 0.01) else (curr.t_kva if curr.t_kva is not None else curr_kw)
            kw_list.append(curr_kw)
            if curr_true_pf is not None and (curr.pf_avg is None or curr.pf_avg >= 0.98 or abs(curr.pf_avg - curr_true_pf) > 0.08):
                pf_list.append(curr_true_pf)
            elif curr.pf_avg is not None:
                pf_list.append(curr.pf_avg)
            if curr.vll_avg is not None:
                v_list.append(curr.vll_avg)
            elif curr.vln_avg is not None:
                v_list.append(curr.vln_avg * 1.732)
            if curr_i_avg is not None:
                i_list.append(curr_i_avg)
            if curr.freq is not None:
                freq_list.append(curr.freq)
            if curr.v12 is not None:
                v12_list.append(curr.v12)
            elif curr.v1n is not None:
                v12_list.append(curr.v1n * 1.732)
            if curr.v23 is not None:
                v23_list.append(curr.v23)
            elif curr.v2n is not None:
                v23_list.append(curr.v2n * 1.732)
            if curr.v31 is not None:
                v31_list.append(curr.v31)
            elif curr.v3n is not None:
                v31_list.append(curr.v3n * 1.732)
            if curr.v1n is not None:
                v1n_list.append(curr.v1n)
            if curr.v2n is not None:
                v2n_list.append(curr.v2n)
            if curr.v3n is not None:
                v3n_list.append(curr.v3n)
            if curr.i1 is not None:
                i1_list.append(curr.i1)
            if curr_i2 is not None:
                i2_list.append(curr_i2)
            if curr.i3 is not None:
                i3_list.append(curr.i3)
            if curr.md_kw and curr.md_kw > max_demand_kw:
                max_demand_kw = curr.md_kw

            # Trapezoidal integration between consecutive points
            if idx > 0:
                prev = readings[idx - 1]
                t_prev = prev.ts.timestamp() if prev.ts.tzinfo else prev.ts.replace(tzinfo=timezone.utc).timestamp()
                t_curr = curr.ts.timestamp() if curr.ts.tzinfo else curr.ts.replace(tzinfo=timezone.utc).timestamp()
                dt = t_curr - t_prev
                
                # Gap rule: if gap > 3x expected interval, treat as gap (do not interpolate)
                if 0 < dt <= 3 * expected_interval_s:
                    kw_prev = prev.t_kw if prev.t_kw is not None else 0.0
                    kva_prev = prev.t_kva if prev.t_kva is not None else kw_prev
                    avg_p = (kw_prev + curr_kw) / 2.0
                    avg_s = (kva_prev + curr_kva) / 2.0
                    
                    total_energy_kwh += avg_p * (dt / 3600.0)
                    total_apparent_kvah += avg_s * (dt / 3600.0)
                    
                    if avg_p < idle_th:
                        idle_seconds += dt
                    else:
                        running_seconds += dt

        # Energy-weighted PF = kWh / kVAh
        weighted_pf = total_energy_kwh / total_apparent_kvah if total_apparent_kvah > 0 else (sum(pf_list) / len(pf_list) if pf_list else None)
        weighted_pf = max(0.0, min(1.0, weighted_pf)) if weighted_pf is not None else None

        # Expected samples vs received
        expected_samples = max(int(duration_s / expected_interval_s), 1)
        data_completeness = min(100.0, round((received_samples / expected_samples) * 100.0, 1))

        avg_kw = sum(kw_list) / max(len(kw_list), 1)
        max_kw = max(kw_list) if kw_list else 0.0
        min_kw = min(kw_list) if kw_list else 0.0
        load_factor = (avg_kw / max_kw) if max_kw > 0 else 0.0

        # Line-to-line voltage unbalance calculation
        v_unbalance_pct = 0.0
        target_v_list = (v12_list, v23_list, v31_list) if (v12_list and v23_list and v31_list) else (v1n_list, v2n_list, v3n_list)
        if target_v_list[0] and target_v_list[1] and target_v_list[2]:
            avg_v1 = sum(target_v_list[0]) / len(target_v_list[0])
            avg_v2 = sum(target_v_list[1]) / len(target_v_list[1])
            avg_v3 = sum(target_v_list[2]) / len(target_v_list[2])
            mean_v = (avg_v1 + avg_v2 + avg_v3) / 3.0
            if mean_v > 0:
                max_dev = max(abs(avg_v1 - mean_v), abs(avg_v2 - mean_v), abs(avg_v3 - mean_v))
                v_unbalance_pct = round((max_dev / mean_v) * 100.0, 2)

        i_unbalance_pct = 0.0
        if i1_list and i2_list and i3_list:
            avg_i1 = sum(i1_list) / len(i1_list)
            avg_i2 = sum(i2_list) / len(i2_list)
            avg_i3 = sum(i3_list) / len(i3_list)
            mean_i = (avg_i1 + avg_i2 + avg_i3) / 3.0
            if mean_i > 0:
                max_dev_i = max(abs(avg_i1 - mean_i), abs(avg_i2 - mean_i), abs(avg_i3 - mean_i))
                i_unbalance_pct = round((max_dev_i / mean_i) * 100.0, 2)

        idle_hours = idle_seconds / 3600.0
        running_hours = running_seconds / 3600.0
        monitored_seconds = running_seconds + idle_seconds
        monitored_hours = monitored_seconds / 3600.0
        offline_seconds = max(0.0, duration_s - monitored_seconds)
        offline_hours = offline_seconds / 3600.0

        has_significant_gap = offline_seconds > 900  # More than 15 mins gap

        if monitored_seconds > 0:
            run_monitored_pct = (running_seconds / monitored_seconds) * 100.0
            idle_monitored_pct = (idle_seconds / monitored_seconds) * 100.0
        else:
            run_monitored_pct = 0.0
            idle_monitored_pct = 0.0

        run_total_pct = (running_seconds / max(duration_s, 1)) * 100.0
        idle_total_pct = (idle_seconds / max(duration_s, 1)) * 100.0
        offline_total_pct = (offline_seconds / max(duration_s, 1)) * 100.0

        time_completeness_pct = min(100.0, round((monitored_seconds / max(duration_s, 1)) * 100.0, 1))
        final_completeness = time_completeness_pct if has_significant_gap else data_completeness

        # Discrepancy against hardware counter delta
        counter_delta = 0
        if readings[0].kwh_imp is not None and readings[-1].kwh_imp is not None:
            counter_delta = max(0, readings[-1].kwh_imp - readings[0].kwh_imp)
        discrepancy_pct = 0.0
        if counter_delta > 0:
            discrepancy_pct = round(abs(total_energy_kwh - counter_delta) / counter_delta * 100.0, 1)

        # Query only rows that actually contain machine_screen JSON (instead of loading raw JSONB for all rows)
        screen_rows = (
            db.query(Reading.ts, Reading.raw)
            .filter(
                Reading.device_id == device_id,
                Reading.ts >= start_time,
                Reading.ts <= end_time,
                Reading.raw.isnot(None),
                cast(Reading.raw, String).like('%"machine_screen"%')
            )
            .order_by(Reading.ts.asc())
            .all()
        )
        screen_snapshots = [
            {**(r_raw["machine_screen"]), "ts": r_ts.isoformat()}
            for r_ts, r_raw in screen_rows
            if isinstance(r_raw, dict) and isinstance(r_raw.get("machine_screen"), dict)
        ]
        latest_screen_in_period = screen_snapshots[-1] if screen_snapshots else None

        offline_data_samples = (
            db.query(func.count(Reading.ts))
            .filter(
                Reading.device_id == device_id,
                Reading.ts >= start_time,
                Reading.ts <= end_time,
                Reading.raw.isnot(None),
                cast(Reading.raw, String).like('%"_ingest_source"%')
            )
            .scalar()
            or 0
        )

        return {
            "start_time": start_time.isoformat(),
            "end_time": end_time.isoformat(),
            "duration_str": self._format_duration(duration_s),
            "duration_hours": round(duration_hours, 2),
            "monitored_hours": round(monitored_hours, 2),
            "monitored_time_str": self._format_duration(monitored_seconds),
            "energy_kwh": round(total_energy_kwh, 2),
            "counter_kwh_delta": counter_delta,
            "discrepancy_pct": discrepancy_pct,
            "idle_time_str": f"{self._format_duration(idle_seconds)} ({idle_monitored_pct:.1f}%)" if has_significant_gap else f"{self._format_duration(idle_seconds)} ({idle_total_pct:.1f}%)",
            "running_time_str": f"{self._format_duration(running_seconds)} ({run_monitored_pct:.1f}%)" if has_significant_gap else f"{self._format_duration(running_seconds)} ({run_total_pct:.1f}%)",
            "offline_time_str": f"{self._format_duration(offline_seconds)} ({offline_total_pct:.1f}%)" if has_significant_gap else None,
            "idle_hours": round(idle_hours, 2),
            "running_hours": round(running_hours, 2),
            "offline_hours": round(offline_hours, 2) if has_significant_gap else 0.0,
            "idle_pct": round(idle_monitored_pct if has_significant_gap else idle_total_pct, 1),
            "running_pct": round(run_monitored_pct if has_significant_gap else run_total_pct, 1),
            "offline_pct": round(offline_total_pct, 1) if has_significant_gap else 0.0,
            "avg_kw": round(avg_kw, 2),
            "max_kw": round(max_kw, 2) if kw_list else None,
            "min_kw": round(min_kw, 2) if kw_list else None,
            "load_factor": round(load_factor, 2),
            "max_demand_kw": round(max_demand_kw, 2),
            "avg_pf": round(sum(pf_list) / len(pf_list), 2) if pf_list else None,
            "weighted_pf": round(weighted_pf, 2) if weighted_pf is not None else None,
            "avg_voltage": round(sum(v_list) / len(v_list), 1) if v_list else None,
            "voltage_unbalance_pct": v_unbalance_pct,
            "avg_current": round(sum(i_list) / len(i_list), 2) if i_list else None,
            "avg_frequency": round(sum(freq_list) / len(freq_list), 2) if freq_list else None,
            "current_unbalance_pct": i_unbalance_pct,
            "data_completeness_pct": final_completeness,
            "samples_count": received_samples,
            "offline_data_samples": int(offline_data_samples),
            "machine_screen_count": len(screen_snapshots),
            "latest_machine_screen": latest_screen_in_period
        }

    def _integrate_energy(self, time_kw_pairs: List[Tuple[datetime, Optional[float]]], expected_interval_s: int = 60) -> float:
        """Helper to integrate active power into total kWh."""
        total_kwh = 0.0
        for i in range(1, len(time_kw_pairs)):
            t_prev, kw_prev = time_kw_pairs[i - 1]
            t_curr, kw_curr = time_kw_pairs[i]
            if kw_prev is None or kw_curr is None:
                continue
            ts1 = t_prev.timestamp() if t_prev.tzinfo else t_prev.replace(tzinfo=timezone.utc).timestamp()
            ts2 = t_curr.timestamp() if t_curr.tzinfo else t_curr.replace(tzinfo=timezone.utc).timestamp()
            dt = ts2 - ts1
            if 0 < dt <= 3 * expected_interval_s:
                total_kwh += ((kw_prev + kw_curr) / 2.0) * (dt / 3600.0)
        return total_kwh

    def _resolve_phase_powers(self, r: Any) -> Tuple[Optional[float], Optional[float], Optional[float]]:
        """
        Return (kw1, kw2, kw3) for a reading. If the reading came from a 3P3W
        Two-Wattmeter meter where kw2 is 0 while t_kw is active, compute
        individual phase powers using virtual-neutral apparent power weights.
        """
        kw1, kw2, kw3, t_kw = r.kw1, r.kw2, r.kw3, r.t_kw
        i2_eff = r.i2
        if (i2_eff is None or i2_eff == 0.0) and (r.i1 or 0.0) > 0.2 and (r.i3 or 0.0) > 0.2:
            i2_eff = ((r.i1 or 0.0) + (r.i3 or 0.0)) / 2.0
        if (kw2 is None or kw2 == 0.0) and t_kw is not None and abs(t_kw) > 0.001 and (i2_eff or 0.0) > 0.01:
            sqrt3 = math.sqrt(3.0)
            if (r.v12 or 0.0) > 0 and (r.v23 or 0.0) > 0 and (r.v31 or 0.0) > 0:
                v1n = (r.v12 + r.v31) / (2.0 * sqrt3)
                v2n = (r.v12 + r.v23) / (2.0 * sqrt3)
                v3n = (r.v23 + r.v31) / (2.0 * sqrt3)
            elif (r.v1n or 0.0) > 0 and (r.v2n or 0.0) > 0 and (r.v3n or 0.0) > 0:
                v1n, v2n, v3n = r.v1n, r.v2n, r.v3n
            else:
                v1n = v2n = v3n = 1.0

            w1 = v1n * max(r.i1 or 0.0, 0.0)
            w2 = v2n * max(i2_eff or 0.0, 0.0)
            w3 = v3n * max(r.i3 or 0.0, 0.0)
            w_sum = w1 + w2 + w3
            if w_sum > 0:
                f1, f2 = w1 / w_sum, w2 / w_sum
            else:
                f1 = f2 = 1.0 / 3.0
            p1 = round(t_kw * f1, 2)
            p2 = round(t_kw * f2, 2)
            p3 = round(t_kw - p1 - p2, 2)
            return p1, p2, p3
        return kw1, kw2, kw3

    def _resolve_phase_pfs(
        self, r: Any
    ) -> Tuple[Optional[float], Optional[float], Optional[float], Optional[float]]:
        """
        Return (pf1, pf2, pf3, pf_avg) for a reading. If the reading came from a 3P3W
        meter reporting dummy unity phase PFs (pf1=1, pf2=1, pf3=1), derive true PF
        from per-phase or total active and apparent power.
        """
        pf1, pf2, pf3, pf_avg = r.pf1, r.pf2, r.pf3, r.pf_avg
        if pf1 == 1.0 and pf2 == 1.0 and pf3 == 1.0 and r.t_kw is not None and abs(r.t_kw) > 0.001:
            true_pf = compute_true_pf(
                r.t_kw,
                v1n=r.v1n, v2n=r.v2n, v3n=r.v3n,
                vll_avg=r.vll_avg, v12=r.v12, v23=r.v23, v31=r.v31,
                i1=r.i1, i2=r.i2, i3=r.i3, i_avg=r.i_avg,
            )
            if true_pf is not None:
                if pf_avg is None or (pf_avg >= 0.98 and true_pf < 0.95) or abs(pf_avg - true_pf) > 0.08:
                    pf_avg = round(true_pf, 2)
                eff_pf = round(pf_avg if pf_avg is not None else true_pf, 2)
                return eff_pf, eff_pf, eff_pf, eff_pf
            elif pf_avg is not None:
                eff_pf = round(pf_avg, 2)
                return eff_pf, eff_pf, eff_pf, eff_pf
        return pf1, pf2, pf3, pf_avg

    def _bucket_readings(
        self,
        readings: List[Any],
        interval_s: int,
        start: datetime,
        end: datetime,
        screen_by_ts: Optional[Dict[int, Dict[str, Any]]] = None,
        usb_epoch_set: Optional[set] = None
    ) -> Dict[int, List[Dict[str, Any]]]:
        """Group readings into regular timestamp buckets with missing intervals represented."""
        start_aligned = (int(start.timestamp()) // interval_s) * interval_s
        end_aligned = (int(end.timestamp()) // interval_s) * interval_s
        screen_lookup = screen_by_ts or {}
        usb_lookup = usb_epoch_set or set()
        
        # Initialize buckets aligned to interval_s
        buckets: Dict[int, List[Dict[str, Any]]] = {}
        for b in range(start_aligned, end_aligned + 1, interval_s):
            buckets[b] = []

        for r in readings:
            r_ts = int(r.ts.timestamp()) if r.ts.tzinfo else int(r.ts.replace(tzinfo=timezone.utc).timestamp())
            b_key = (r_ts // interval_s) * interval_s
            if b_key in buckets:
                vll = r.vll_avg if r.vll_avg is not None else (r.vln_avg * 1.732 if r.vln_avg is not None else None)
                v12_val = r.v12 if r.v12 is not None else (r.v1n * 1.732 if r.v1n is not None else None)
                v23_val = r.v23 if r.v23 is not None else (r.v2n * 1.732 if r.v2n is not None else None)
                v31_val = r.v31 if r.v31 is not None else (r.v3n * 1.732 if r.v3n is not None else None)
                kw1_val, kw2_val, kw3_val = self._resolve_phase_powers(r)
                pf1_val, pf2_val, pf3_val, pf_avg_val = self._resolve_phase_pfs(r)
                i2_val = r.i2
                i_avg_val = r.i_avg
                if (i2_val is None or i2_val == 0.0) and (r.i1 or 0.0) > 0.2 and (r.i3 or 0.0) > 0.2:
                    i2_val = round(((r.i1 or 0.0) + (r.i3 or 0.0)) / 2.0, 2)
                    i_avg_val = round(((r.i1 or 0.0) + i2_val + (r.i3 or 0.0)) / 3.0, 2)
                ms = screen_lookup.get(r_ts)
                if ms is None and hasattr(r, "raw") and isinstance(r.raw, dict):
                    ms = r.raw.get("machine_screen") if isinstance(r.raw.get("machine_screen"), dict) else None
                buckets[b_key].append({
                    "t_kw": r.t_kw, "kw1": kw1_val, "kw2": kw2_val, "kw3": kw3_val,
                    "vln_avg": r.vln_avg, "v1n": r.v1n, "v2n": r.v2n, "v3n": r.v3n,
                    "vll_avg": vll, "v12": v12_val, "v23": v23_val, "v31": v31_val,
                    "i_avg": i_avg_val, "i1": r.i1, "i2": i2_val, "i3": r.i3,
                    "pf_avg": pf_avg_val, "pf1": pf1_val, "pf2": pf2_val, "pf3": pf3_val,
                    "freq": r.freq,
                    "temperature": r.temperature,
                    "rpm": r.rpm,
                    "count_ne": ms.get("count_ne") if ms else None,
                    "spindle_rpm": ms.get("spindle_rpm") if ms else None,
                    "tpi": ms.get("tpi") if ms else None,
                    "doff_time_min": ms.get("doff_time_min") if ms else None,
                    "front_roller_rpm": ms.get("front_roller_rpm") if ms else None,
                    "delivery_speed_m_min": ms.get("delivery_speed_m_min") if ms else None,
                    "chase_mm": ms.get("chase_mm") if ms else None,
                    "length_m": ms.get("length_m") if ms else None,
                    "screen_efficiency_pct": ms.get("efficiency_pct") if ms else None,
                    "suction_pressure_mm_wc": ms.get("suction_pressure_mm_wc") if ms else None,
                    "machine_screen": ms,
                    "is_offline": r_ts in usb_lookup
                })
        return buckets

    def _avg(self, vals: List[Optional[float]]) -> Optional[float]:
        valid = [v for v in vals if v is not None]
        return sum(valid) / len(valid) if valid else None

    @staticmethod
    def _safe_round(val: Optional[float], decimals: int = 2) -> Optional[float]:
        return round(val, decimals) if val is not None else None

    def _format_duration(self, seconds: float) -> str:
        s = int(seconds)
        h = s // 3600
        m = (s % 3600) // 60
        return f"{h} h {m} min"


query_service = QueryService()
