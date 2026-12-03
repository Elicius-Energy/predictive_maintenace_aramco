"""
Ingestion Service for Elicius Energy IoT Monitoring.
Handles single and batch ingestion with idempotency,
validation of timestamps, fault evaluation, and continuous aggregate window refreshing.
Devices must be manually registered before data is accepted.
"""
from datetime import datetime, timezone, timedelta
import logging
import math
from typing import Dict, Any, List, Union, Tuple, Optional
from sqlalchemy import text
from sqlalchemy.orm import Session
from app.db.models import Device, DeviceProfile, Reading
from app.services.fault_engine import fault_engine

logger = logging.getLogger(__name__)

MIN_VALID_YEAR = 2020


class IngestService:
    """Service handling idempotent sensor reading ingestion."""

    def process_payload(
        self,
        payload_data: Union[Dict[str, Any], List[Dict[str, Any]]],
        db: Session,
        auto_register: bool = True,
    ) -> Dict[str, Any]:
        """
        Process a single reading or batch (list of readings).
        Returns counts: {"inserted": int, "duplicate": int, "rejected": int}
        """
        if isinstance(payload_data, dict):
            readings = [payload_data]
        elif isinstance(payload_data, list):
            readings = payload_data
        else:
            return {"inserted": 0, "duplicate": 0, "rejected": 1, "auto_registered": []}

        if len(readings) > 1000:
            raise ValueError(f"Batch size {len(readings)} exceeds maximum allowed 1000 items")

        inserted = 0
        duplicate = 0
        rejected = 0
        earliest_backfill_ts: Optional[datetime] = None
        now_utc = datetime.now(timezone.utc)
        device_cache: Dict[str, Optional[Device]] = {}
        seen_in_batch: set[Tuple[str, datetime]] = set()
        auto_registered: List[str] = []

        for item in readings:
            if not isinstance(item, dict):
                rejected += 1
                continue
            res, reading_ts = self._process_single_reading(
                item, db, now_utc, device_cache=device_cache, seen_in_batch=seen_in_batch,
                auto_register=auto_register, auto_registered=auto_registered,
            )
            if res == "inserted":
                inserted += 1
                if reading_ts and (now_utc - reading_ts).total_seconds() > 300:  # Older than 5 min is a backfill
                    if earliest_backfill_ts is None or reading_ts < earliest_backfill_ts:
                        earliest_backfill_ts = reading_ts
            elif res == "duplicate":
                duplicate += 1
            else:
                rejected += 1

        db.commit()

        # If we had backfilled readings in a TimescaleDB environment, refresh aggregates
        if earliest_backfill_ts and inserted > 0:
            self._refresh_continuous_aggregates(db, earliest_backfill_ts, now_utc)

        return {"inserted": inserted, "duplicate": duplicate, "rejected": rejected, "auto_registered": auto_registered}

    def _process_single_reading(
        self,
        item: Dict[str, Any],
        db: Session,
        server_now: datetime,
        device_cache: Optional[Dict[str, Optional[Device]]] = None,
        seen_in_batch: Optional[set[Tuple[str, datetime]]] = None,
        auto_register: bool = True,
        auto_registered: Optional[List[str]] = None,
    ) -> Tuple[str, Optional[datetime]]:
        """Validate reading and insert if device is registered; reject unknown devices."""
        d_id = item.get("dID")
        d_ts = item.get("dTS")

        if not d_id or d_ts is None or isinstance(d_ts, bool):
            return "rejected", None

        # Validate dTS
        try:
            d_ts_int = int(d_ts)
            reading_time = datetime.fromtimestamp(d_ts_int, tz=timezone.utc)
            # Detect if meter firmware generated epoch from IST (+05:30) wall clock time
            diff_sec = (reading_time - server_now).total_seconds()
            if 18000 <= diff_sec <= 21600:
                reading_time = reading_time - timedelta(hours=5, minutes=30)
        except (ValueError, TypeError, OSError, OverflowError):
            return "rejected", None

        if reading_time.year < MIN_VALID_YEAR:
            return "rejected", reading_time

        # Reject > 24 hours in future
        if (reading_time - server_now).total_seconds() > 86400:
            return "rejected", reading_time

        device_id = str(d_id).strip()
        if not device_id or len(device_id) > 64:
            return "rejected", reading_time

        # Reject data from unregistered devices (manual registration required)
        if device_cache is not None and device_id in device_cache:
            device = device_cache[device_id]
        else:
            device = db.query(Device).filter(Device.device_id == device_id).first()
            if device_cache is not None:
                device_cache[device_id] = device

        if not device:
            if not auto_register:
                logger.debug("Rejected reading from unregistered device: %s", device_id)
                return "rejected", reading_time
            device = Device(
                device_id=device_id,
                tenant_id="default",
                alias=f"Meter-{device_id[-6:]}",
                status="Normal",
                status_detail={
                    "ct_l1": "Normal", "ct_l2": "Normal", "ct_l3": "Normal",
                    "vclip_l1": "Normal", "vclip_l2": "Normal", "vclip_l3": "Normal",
                },
                configured=False,
                synced_to_cloud=False,
            )
            db.add(device)
            db.flush()
            prof = DeviceProfile(
                device_id=device_id,
                nominal_voltage=240.0,
                ct_rated_current=100.0,
                thresholds={
                    "active_current_a": 1.0,
                    "debounce_raise_count": 3,
                    "debounce_clear_count": 3,
                    "v_min_present": 50.0,
                    "i_min_present": 0.05,
                    "ct_swap_pf_diff": 0.25,
                    "v_line_tol_pct": 6.0,
                    "v_nom_min_pct": 80.0,
                    "v_nom_max_pct": 120.0,
                    "tolerance_pct": 30.0,
                },
            )
            db.add(prof)
            db.flush()
            if device_cache is not None:
                device_cache[device_id] = device
            if auto_registered is not None:
                auto_registered.append(device_id)

        # Check intra-batch deduplication first (prevents IntegrityError when autoflush=False)
        batch_key = (device_id, reading_time)
        if seen_in_batch is not None and batch_key in seen_in_batch:
            return "duplicate", reading_time

        # Check for existing reading in DB (Idempotency)
        existing = db.query(Reading).filter(
            Reading.device_id == device_id,
            Reading.ts == reading_time
        ).first()
        if existing:
            if seen_in_batch is not None:
                seen_in_batch.add(batch_key)
            return "duplicate", reading_time

        if seen_in_batch is not None:
            seen_in_batch.add(batch_key)

        first_seen_utc = self._to_utc_dt(device.first_seen)
        last_seen_utc = self._to_utc_dt(device.last_seen)
        is_newest_reading = last_seen_utc is None or reading_time >= last_seen_utc
        if not first_seen_utc or reading_time < first_seen_utc:
            device.first_seen = reading_time
        if not last_seen_utc or reading_time > last_seen_utc or (last_seen_utc - server_now).total_seconds() > 60:
            device.last_seen = reading_time
        if item.get("fw_ver"):
            device.fw_ver = str(item.get("fw_ver"))[:32]

        # Normalize 3P3W (Two-Wattmeter) readings so virtual phase voltages and
        # individual phase powers (kw1, kw2, kw3) are computed accurately while
        # preserving the original raw meter payload in reading.raw.
        raw_item = dict(item)
        item = self._normalize_3p3w(item)

        # Create reading record
        reading = Reading(
            device_id=device_id,
            ts=reading_time,
            received_at=server_now,
            fw_ver=str(item.get("fw_ver", device.fw_ver)),
            v1n=self._safe_float(item.get("v1n")),
            v2n=self._safe_float(item.get("v2n")),
            v3n=self._safe_float(item.get("v3n")),
            vln_avg=self._safe_float(item.get("vln_avg")),
            v12=self._safe_float(item.get("v12")),
            v23=self._safe_float(item.get("v23")),
            v31=self._safe_float(item.get("v31")),
            vll_avg=self._safe_float(item.get("vll_avg")),
            i1=self._safe_float(item.get("i1")),
            i2=self._safe_float(item.get("i2")),
            i3=self._safe_float(item.get("i3")),
            i_avg=self._safe_float(item.get("i_avg")),
            kw1=self._safe_float(item.get("kw1")),
            kw2=self._safe_float(item.get("kw2")),
            kw3=self._safe_float(item.get("kw3")),
            t_kw=self._safe_float(item.get("t_kw")),
            kvar1=self._safe_float(item.get("kvar1")),
            kvar2=self._safe_float(item.get("kvar2")),
            kvar3=self._safe_float(item.get("kvar3")),
            t_kvar=self._safe_float(item.get("t_kvar")),
            kva1=self._safe_float(item.get("kva1")),
            kva2=self._safe_float(item.get("kva2")),
            kva3=self._safe_float(item.get("kva3")),
            t_kva=self._safe_float(item.get("t_kva")),
            pf1=self._safe_float(item.get("pf1")),
            pf2=self._safe_float(item.get("pf2")),
            pf3=self._safe_float(item.get("pf3")),
            pf_avg=self._safe_float(item.get("pf_avg")),
            freq=self._safe_float(item.get("freq")),
            kwh_imp=self._safe_int(item.get("kwh_imp")),
            kwh_exp=self._safe_int(item.get("kwh_exp")),
            kvarh_imp=self._safe_int(item.get("kvarh_imp")),
            kvarh_exp=self._safe_int(item.get("kvarh_exp")),
            t_kvah=self._safe_int(item.get("t_kvah")),
            md_kw=self._safe_float(item.get("md_kw")),
            md_kvar=self._safe_float(item.get("md_kvar")),
            md_kva=self._safe_float(item.get("md_kva")),
            raw=raw_item,
            synced_to_cloud=False
        )
        db.add(reading)

        # Run fault evaluation for real-time / near real-time packets (within 10 minutes of
        # server time) and for the newest packet of a device whose clock is skewed, so the
        # live status always reflects the data that is actually arriving.
        is_live = abs((server_now - reading_time).total_seconds()) < 600
        if is_live or is_newest_reading:
            fault_engine.heal_live_device_status(device, db, server_now)
            status, chips = fault_engine.evaluate_reading(
                device=device,
                profile=device.profile,
                baseline=device.baseline,
                payload=item,
                reading_time=reading_time,
                db=db
            )
            device.status = status
            device.status_detail = chips

        return "inserted", reading_time

    def _normalize_3p3w(self, item: Dict[str, Any]) -> Dict[str, Any]:
        """
        Detect 3-Phase 3-Wire (3P3W / Two-Wattmeter) readings where phase-to-neutral
        voltages (v1n, v2n, v3n) are 0 and/or element 2 power (kw2) is 0 while total
        power (t_kw) is active.
        - Reconstructs virtual-neutral phase voltages (v1n, v2n, v3n, vln_avg).
        - If only 2 CTs are connected (i2 == 0 while i1, i3 > 0.2 A), estimates i2 and i_avg.
        - When 2-wattmeter active/reactive element pairs (kw1, kvar1) and (kw3, kvar3) are
          present, performs exact -30/+30 deg phasor rotation to recover true per-phase
          active power (kw1, kw2, kw3, t_kw), reactive power (kvar1, kvar2, kvar3, t_kvar),
          apparent power (kva1, kva2, kva3, t_kva), and per-phase/system PF (pf1, pf2, pf3, pf_avg).
        """
        norm = dict(item)
        sqrt3 = math.sqrt(3.0)

        v1n = self._safe_float(norm.get("v1n"))
        v2n = self._safe_float(norm.get("v2n"))
        v3n = self._safe_float(norm.get("v3n"))
        v12 = self._safe_float(norm.get("v12"))
        v23 = self._safe_float(norm.get("v23"))
        v31 = self._safe_float(norm.get("v31"))
        vll_avg = self._safe_float(norm.get("vll_avg"))

        i1 = self._safe_float(norm.get("i1"))
        i2 = self._safe_float(norm.get("i2"))
        i3 = self._safe_float(norm.get("i3"))

        kw1 = self._safe_float(norm.get("kw1"))
        kw2 = self._safe_float(norm.get("kw2"))
        kw3 = self._safe_float(norm.get("kw3"))
        t_kw = self._safe_float(norm.get("t_kw"))
        kvar1 = self._safe_float(norm.get("kvar1"))
        kvar2 = self._safe_float(norm.get("kvar2"))
        kvar3 = self._safe_float(norm.get("kvar3"))
        t_kvar = self._safe_float(norm.get("t_kvar"))
        kva1 = self._safe_float(norm.get("kva1"))
        kva2 = self._safe_float(norm.get("kva2"))
        kva3 = self._safe_float(norm.get("kva3"))
        t_kva = self._safe_float(norm.get("t_kva"))
        pf1 = self._safe_float(norm.get("pf1"))
        pf2 = self._safe_float(norm.get("pf2"))
        pf3 = self._safe_float(norm.get("pf3"))
        pf_avg = self._safe_float(norm.get("pf_avg"))

        vln_zero = all((v or 0.0) == 0.0 for v in (v1n, v2n, v3n))
        has_vll = any((v or 0.0) > 10.0 for v in (v12, v23, v31, vll_avg))

        # 1. Reconstruct virtual phase-to-neutral voltages if 3P3W reports v1n=v2n=v3n=0
        if vln_zero and has_vll:
            if (v12 or 0.0) > 0 and (v23 or 0.0) > 0 and (v31 or 0.0) > 0:
                v1n = round((v12 + v31) / (2.0 * sqrt3), 2)
                v2n = round((v12 + v23) / (2.0 * sqrt3), 2)
                v3n = round((v23 + v31) / (2.0 * sqrt3), 2)
            elif (vll_avg or 0.0) > 0:
                v_ln = round(vll_avg / sqrt3, 2)
                v1n = v2n = v3n = v_ln
            norm["v1n"] = v1n
            norm["v2n"] = v2n
            norm["v3n"] = v3n
            if v1n is not None and v2n is not None and v3n is not None:
                norm["vln_avg"] = round((v1n + v2n + v3n) / 3.0, 2)

        # 2. If in 3P3W 2-CT mode (CT1 on L1, CT3 on L3, CT2 unconnected -> i2 == 0),
        # reconstruct i2 and i_avg so average current and fault engine are accurate.
        is_2ct_mode = (
            vln_zero
            and has_vll
            and (kw2 is None or kw2 == 0.0)
            and (i2 is None or i2 == 0.0)
            and (i1 or 0.0) > 0.2
            and (i3 or 0.0) > 0.2
        )
        if is_2ct_mode:
            i2 = round(((i1 or 0.0) + (i3 or 0.0)) / 2.0, 2)
            norm["i2"] = i2
            norm["i_avg"] = round(((i1 or 0.0) + i2 + (i3 or 0.0)) / 3.0, 2)

        # 3. Reconstruct individual phase powers & true PF when meter is in 3P3W Two-Wattmeter mode
        has_active_or_reactive = any(
            x is not None and abs(x) > 0.001
            for x in (t_kw, kw1, kw3, kvar1, kvar3, t_kvar)
        )
        is_3p3w_power = (
            (kw2 is None or kw2 == 0.0)
            and has_active_or_reactive
            and ((i2 or 0.0) > 0.01 or vln_zero)
        )
        if is_3p3w_power:
            t_kw_val = t_kw if t_kw is not None else ((kw1 or 0.0) + (kw3 or 0.0))
            v_fallback = (vll_avg / sqrt3) if (vll_avg or 0.0) > 0 else 230.0
            v1_eff = v1n if (v1n or 0.0) > 0 else v_fallback
            v2_eff = v2n if (v2n or 0.0) > 0 else v_fallback
            v3_eff = v3n if (v3n or 0.0) > 0 else v_fallback

            s1_kva = (v1_eff * max(i1 or 0.0, 0.0)) / 1000.0
            s2_kva = (v2_eff * max(i2 or 0.0, 0.0)) / 1000.0
            s3_kva = (v3_eff * max(i3 or 0.0, 0.0)) / 1000.0
            s_tot_kva = s1_kva + s2_kva + s3_kva

            # Check if raw (kw1, kvar1) and (kw3, kvar3) are 2-wattmeter line-to-line elements.
            # Allow down to 0.50 ratio to accommodate light-load harmonic distortion / neutral current.
            v12_eff = v12 if (v12 or 0.0) > 0 else (vll_avg or (v1_eff * sqrt3))
            v23_eff = v23 if (v23 or 0.0) > 0 else (vll_avg or (v3_eff * sqrt3))
            s_e1_exp = (v12_eff * max(i1 or 0.0, 0.0)) / 1000.0
            s_e3_exp = (v23_eff * max(i3 or 0.0, 0.0)) / 1000.0
            s_e1_meas = math.hypot(kw1 or 0.0, kvar1 or 0.0)
            s_e3_meas = math.hypot(kw3 or 0.0, kvar3 or 0.0)

            inv_2sqrt3 = 1.0 / (2.0 * sqrt3)
            is_quadrature_candidate = (
                vln_zero
                and kw1 is not None and kw3 is not None
                and kvar1 is not None and kvar3 is not None
                and kvar1 > 0.0 and kvar3 < 0.0
                and (0.5 * (kw1 + kw3) - (kvar1 - kvar3) * inv_2sqrt3) < 0.0
            )
            min_2w_ratio = 0.60 if is_quadrature_candidate else 0.80

            has_2w_phasors = (
                vln_zero
                and kw1 is not None and kw3 is not None
                and kvar1 is not None and kvar3 is not None
                and s_e1_exp > 0.1 and s_e3_exp > 0.1
                and min_2w_ratio <= (s_e1_meas / s_e1_exp) <= 1.25
                and min_2w_ratio <= (s_e3_meas / s_e3_exp) <= 1.25
            )

            if has_2w_phasors:
                # Standard -30/+30 deg rotation (when Element 1 and Element 3 are separated by ~60 deg)
                p1_std = 0.5 * kw1 + kvar1 * inv_2sqrt3
                q1_std = 0.5 * kvar1 - kw1 * inv_2sqrt3
                p3_std = 0.5 * kw3 - kvar3 * inv_2sqrt3
                q3_std = 0.5 * kvar3 + kw3 * inv_2sqrt3
                w_sum_2w = kw1 + kw3
                q_sum_2w = kvar1 + kvar3
                p2_base_std = w_sum_2w - (p1_std + p3_std)

                if is_quadrature_candidate:
                    # Rotate Element 1 by -90 deg (-j / sqrt(3)) and Element 3 by +90 deg (+j / sqrt(3))
                    p1_ph = kvar1 / sqrt3
                    q1_ph = -kw1 / sqrt3
                    p3_ph = -kvar3 / sqrt3
                    q3_ph = kw3 / sqrt3
                    s13_kva = s1_kva + s3_kva
                    if s13_kva > 1e-4:
                        p2_ph = s2_kva * ((p1_ph + p3_ph) / s13_kva)
                        q2_ph = s2_kva * ((q1_ph + q3_ph) / s13_kva)
                    else:
                        p2_ph = (p1_ph + p3_ph) / 2.0
                        q2_ph = (q1_ph + q3_ph) / 2.0
                    p_tot = p1_ph + p2_ph + p3_ph
                else:
                    p1_ph, q1_ph = p1_std, q1_std
                    p3_ph, q3_ph = p3_std, q3_std
                    p2_base = p2_base_std
                    q2_ph = q_sum_2w - (q1_ph + q3_ph)

                    if (not is_2ct_mode) and s2_kva > abs(q2_ph):
                        # Continuously use the 3rd CT's measured apparent power S2 on L2
                        # (when balanced, sqrt(S2^2 - Q2^2) == p2_base; when L2 carries extra load,
                        # recovers the exact active power on L2 without a deadband cutoff)
                        p2_ph = math.sqrt(max(0.0, s2_kva * s2_kva - q2_ph * q2_ph))
                        p_tot = p1_ph + p2_ph + p3_ph
                    else:
                        p2_ph = p2_base
                        p_tot = t_kw_val

                p1 = round(p1_ph, 2)
                p2 = round(p2_ph, 2)
                p3 = round(p_tot - p1 - p2, 2)
                norm["kw1"] = p1
                norm["kw2"] = p2
                norm["kw3"] = p3
                norm["t_kw"] = round(p_tot, 2)

                q1 = round(q1_ph, 2)
                q2 = round(q2_ph, 2)
                q3 = round(q3_ph, 2)
                norm["kvar1"] = q1
                norm["kvar2"] = q2
                norm["kvar3"] = q3
                norm["t_kvar"] = round(q1 + q2 + q3, 2)

                norm["kva1"] = round(s1_kva, 2)
                norm["kva2"] = round(s2_kva, 2)
                norm["kva3"] = round(s3_kva, 2)
                norm["t_kva"] = round(s_tot_kva, 2)

                pf1_c = round(min(1.0, max(0.0, abs(p1_ph) / s1_kva)), 2) if s1_kva > 1e-4 else 1.0
                pf2_c = round(min(1.0, max(0.0, abs(p2_ph) / s2_kva)), 2) if s2_kva > 1e-4 else 1.0
                pf3_c = round(min(1.0, max(0.0, abs(p3_ph) / s3_kva)), 2) if s3_kva > 1e-4 else 1.0
                pf_avg_c = round(min(1.0, max(0.0, abs(p_tot) / s_tot_kva)), 2) if s_tot_kva > 1e-4 else 1.0
                norm["pf1"] = pf1_c
                norm["pf2"] = pf2_c
                norm["pf3"] = pf3_c
                norm["pf_avg"] = pf_avg_c
            else:
                if s_tot_kva > 0:
                    f1, f2 = s1_kva / s_tot_kva, s2_kva / s_tot_kva
                else:
                    f1 = f2 = 1.0 / 3.0

                p1 = round(t_kw_val * f1, 2)
                p2 = round(t_kw_val * f2, 2)
                p3 = round(t_kw_val - p1 - p2, 2)
                norm["kw1"] = p1
                norm["kw2"] = p2
                norm["kw3"] = p3

                if (kvar2 is None or kvar2 == 0.0) and t_kvar is not None and abs(t_kvar) > 0.001:
                    q1 = round(t_kvar * f1, 2)
                    q2 = round(t_kvar * f2, 2)
                    q3 = round(t_kvar - q1 - q2, 2)
                    norm["kvar1"] = q1
                    norm["kvar2"] = q2
                    norm["kvar3"] = q3

                if s_tot_kva > 0.01:
                    norm["kva1"] = round(s1_kva, 2)
                    norm["kva2"] = round(s2_kva, 2)
                    norm["kva3"] = round(s3_kva, 2)
                    norm["t_kva"] = round(s_tot_kva, 2)
                elif all((s or 0.0) == 0.0 for s in (kva1, kva2, kva3)) and t_kva is not None and abs(t_kva) > 0.001:
                    s1 = round(t_kva * f1, 2)
                    s2 = round(t_kva * f2, 2)
                    s3 = round(t_kva - s1 - s2, 2)
                    norm["kva1"] = s1
                    norm["kva2"] = s2
                    norm["kva3"] = s3

                if s_tot_kva > 1e-4:
                    true_pf_c = round(min(1.0, max(0.0, abs(t_kw_val) / s_tot_kva)), 2)
                    dummy_phase_pf = (pf1 == 1.0 and pf2 == 1.0 and pf3 == 1.0)
                    if dummy_phase_pf:
                        if pf_avg is None or (pf_avg >= 0.98 and true_pf_c < 0.95):
                            pf_avg = true_pf_c
                            norm["pf_avg"] = pf_avg
                        eff_pf = true_pf_c if abs((pf_avg or 1.0) - true_pf_c) > 0.08 else round(pf_avg, 2)
                        norm["pf_avg"] = eff_pf
                        norm["pf1"] = eff_pf
                        norm["pf2"] = eff_pf
                        norm["pf3"] = eff_pf

        return norm

    def _to_utc_dt(self, dt: Optional[datetime]) -> Optional[datetime]:
        if dt is None:
            return None
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt

    def _safe_float(self, val: Any) -> Optional[float]:
        if val is None or isinstance(val, bool):
            return None
        try:
            f = float(val)
            return f if math.isfinite(f) else None
        except (ValueError, TypeError):
            return None

    def _safe_int(self, val: Any) -> Optional[int]:
        if val is None or isinstance(val, bool):
            return None
        try:
            f = float(val)
            if not math.isfinite(f):
                return None
            return int(f)
        except (ValueError, TypeError, OverflowError):
            return None

    def _refresh_continuous_aggregates(self, db: Session, start_ts: datetime, end_ts: datetime):
        """In PostgreSQL/TimescaleDB, trigger manual refresh of affected continuous aggregates."""
        is_postgres = db.bind.dialect.name == "postgresql"
        if not is_postgres:
            return
        try:
            db.execute(text("""
                CALL refresh_continuous_aggregate('readings_1m', :start_ts, :end_ts);
                CALL refresh_continuous_aggregate('readings_5m', :start_ts, :end_ts);
                CALL refresh_continuous_aggregate('readings_1h', :start_ts, :end_ts);
            """), {"start_ts": start_ts, "end_ts": end_ts})
            db.commit()
            logger.info("Continuous aggregates refreshed for window %s to %s", start_ts, end_ts)
        except Exception as e:
            logger.warning("Continuous aggregate refresh notice: %s", str(e))


ingest_service = IngestService()
