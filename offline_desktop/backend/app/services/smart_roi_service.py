"""
Pure Deterministic Smart ROI Calculation Service (Offline Desktop Edition — Zero AI / Web Search).
"""
from datetime import datetime, timezone, timedelta
from typing import Dict, Any
from sqlalchemy.orm import Session
from sqlalchemy import desc

from app.db.models import Device, DeviceProfile, Reading
from app.services.query_service import query_service
from app.services.excel_report_service import lookup_iec_efficiencies

MOTOR_MARKET_BENCHMARKS = {
    0.75: {"hp": 1.0, "ie2_price": "₹6,000 - ₹8,500", "ie3_price": "₹8,000 - ₹11,000", "ie4_price": "₹12,000 - ₹16,000", "ie3_eff": 82.5, "ie4_eff": 85.7},
    1.5: {"hp": 2.0, "ie2_price": "₹8,500 - ₹12,000", "ie3_price": "₹11,000 - ₹15,000", "ie4_price": "₹16,000 - ₹22,000", "ie3_eff": 85.3, "ie4_eff": 88.2},
    2.2: {"hp": 3.0, "ie2_price": "₹11,000 - ₹15,000", "ie3_price": "₹14,000 - ₹19,000", "ie4_price": "₹20,000 - ₹27,000", "ie3_eff": 86.7, "ie4_eff": 89.5},
    3.7: {"hp": 5.0, "ie2_price": "₹14,000 - ₹18,000", "ie3_price": "₹18,000 - ₹23,000", "ie4_price": "₹26,000 - ₹34,000", "ie3_eff": 88.3, "ie4_eff": 90.9},
    5.5: {"hp": 7.5, "ie2_price": "₹18,000 - ₹24,000", "ie3_price": "₹23,000 - ₹30,000", "ie4_price": "₹32,000 - ₹42,000", "ie3_eff": 89.6, "ie4_eff": 91.9},
    7.5: {"hp": 10.0, "ie2_price": "₹22,000 - ₹28,000", "ie3_price": "₹28,000 - ₹36,000", "ie4_price": "₹38,000 - ₹48,000", "ie3_eff": 90.4, "ie4_eff": 92.6},
    11.0: {"hp": 15.0, "ie2_price": "₹28,000 - ₹36,000", "ie3_price": "₹35,000 - ₹45,000", "ie4_price": "₹48,000 - ₹60,000", "ie3_eff": 91.4, "ie4_eff": 93.3},
    15.0: {"hp": 20.0, "ie2_price": "₹36,000 - ₹46,000", "ie3_price": "₹45,000 - ₹56,000", "ie4_price": "₹60,000 - ₹75,000", "ie3_eff": 92.1, "ie4_eff": 93.9},
    18.5: {"hp": 25.0, "ie2_price": "₹44,000 - ₹55,000", "ie3_price": "₹54,000 - ₹68,000", "ie4_price": "₹72,000 - ₹90,000", "ie3_eff": 92.6, "ie4_eff": 94.2},
    22.0: {"hp": 30.0, "ie2_price": "₹52,000 - ₹65,000", "ie3_price": "₹65,000 - ₹82,000", "ie4_price": "₹85,000 - ₹108,000", "ie3_eff": 93.0, "ie4_eff": 94.5},
    30.0: {"hp": 40.0, "ie2_price": "₹68,000 - ₹85,000", "ie3_price": "₹85,000 - ₹108,000", "ie4_price": "₹112,000 - ₹140,000", "ie3_eff": 93.6, "ie4_eff": 94.9},
    37.0: {"hp": 50.0, "ie2_price": "₹82,000 - ₹102,000", "ie3_price": "₹102,000 - ₹128,000", "ie4_price": "₹135,000 - ₹170,000", "ie3_eff": 93.9, "ie4_eff": 95.2},
    45.0: {"hp": 60.0, "ie2_price": "₹98,000 - ₹122,000", "ie3_price": "₹122,000 - ₹152,000", "ie4_price": "₹160,000 - ₹200,000", "ie3_eff": 94.2, "ie4_eff": 95.4},
    55.0: {"hp": 75.0, "ie2_price": "₹120,000 - ₹150,000", "ie3_price": "₹150,000 - ₹188,000", "ie4_price": "₹198,000 - ₹248,000", "ie3_eff": 94.6, "ie4_eff": 95.7},
    75.0: {"hp": 100.0, "ie2_price": "₹160,000 - ₹200,000", "ie3_price": "₹200,000 - ₹250,000", "ie4_price": "₹260,000 - ₹325,000", "ie3_eff": 95.0, "ie4_eff": 96.0},
    90.0: {"hp": 120.0, "ie2_price": "₹195,000 - ₹245,000", "ie3_price": "₹245,000 - ₹305,000", "ie4_price": "₹315,000 - ₹395,000", "ie3_eff": 95.2, "ie4_eff": 96.1},
}


def calculate_roi_metrics(
    avg_kw: float,
    current_eff: float,
    candidate_eff: float,
    candidate_kw: float,
    rated_kw: float,
    annual_hours: float,
    tariff: float,
    motor_investment: float,
    installation_cost: float,
) -> Dict[str, Any]:
    avg_kw = max(0.0, float(avg_kw))
    current_eff = max(10.0, min(100.0, float(current_eff)))
    candidate_eff = max(10.0, min(100.0, float(candidate_eff)))
    candidate_kw = max(0.1, float(candidate_kw))
    rated_kw = max(0.1, float(rated_kw))
    annual_hours = max(0.0, float(annual_hours))
    tariff = max(0.0, float(tariff))
    motor_investment = max(0.0, float(motor_investment))
    installation_cost = max(0.0, float(installation_cost))

    shaft_kw = avg_kw * (current_eff / 100.0)
    candidate_input_kw = shaft_kw / (candidate_eff / 100.0) if candidate_eff > 0 else avg_kw
    saving_kw = max(0.0, avg_kw - candidate_input_kw)

    annual_saving_kwh = round(saving_kw * annual_hours, 2)
    annual_saving_cost = round(annual_saving_kwh * tariff, 2)
    monthly_saving_cost = round(annual_saving_cost / 12.0, 2)
    monthly_saving_kwh = round(annual_saving_kwh / 12.0, 2)

    total_investment = round(motor_investment + installation_cost, 2)
    simple_payback_years = round(total_investment / annual_saving_cost, 2) if annual_saving_cost > 0 else 0.0
    simple_payback_months = round(simple_payback_years * 12.0, 1)
    co2_reduction_tons = round((annual_saving_kwh * 0.82) / 1000.0, 2)
    five_year_net_savings = round((annual_saving_cost * 5.0) - total_investment, 2)
    ten_year_lifecycle_savings = round((annual_saving_cost * 10.0) - total_investment, 2)

    return {
        "saving_kw": round(saving_kw, 3),
        "candidate_input_kw": round(candidate_input_kw, 2),
        "annual_saving_kwh": annual_saving_kwh,
        "annual_saving_cost": annual_saving_cost,
        "monthly_saving_cost": monthly_saving_cost,
        "monthly_saving_kwh": monthly_saving_kwh,
        "total_investment": total_investment,
        "simple_payback_years": simple_payback_years,
        "simple_payback_months": simple_payback_months,
        "co2_reduction_tons": co2_reduction_tons,
        "five_year_net_savings": five_year_net_savings,
        "ten_year_lifecycle_savings": ten_year_lifecycle_savings,
    }


def get_smart_roi_context(device_id: str, db: Session) -> Dict[str, Any]:
    device = db.query(Device).filter(Device.device_id == device_id).first()
    if not device:
        raise ValueError(f"Device {device_id} not found")

    profile = device.profile or DeviceProfile(device_id=device_id)
    now = datetime.now(timezone.utc)
    t_start = now - timedelta(hours=24)
    summary = query_service.get_period_summary(device_id, t_start, now, db)
    if not summary.get("samples_count"):
        latest_reading = (
            db.query(Reading)
            .filter(Reading.device_id == device_id)
            .order_by(desc(Reading.ts))
            .first()
        )
        if latest_reading:
            t_end = latest_reading.ts if latest_reading.ts.tzinfo else latest_reading.ts.replace(tzinfo=timezone.utc)
            t_start = t_end - timedelta(hours=24)
            summary = query_service.get_period_summary(device_id, t_start, t_end, db)

    has_telemetry = bool(summary.get("samples_count"))
    raw_avg_kw = summary.get("avg_kw")
    avg_kw = round(float(raw_avg_kw), 2) if (has_telemetry and raw_avg_kw is not None) else 4.72
    raw_max_kw = summary.get("max_kw")
    max_kw = round(float(raw_max_kw), 2) if (has_telemetry and raw_max_kw is not None) else round(avg_kw * 1.3, 2)

    raw_pf = summary.get("weighted_pf") if summary.get("weighted_pf") is not None else summary.get("avg_pf")
    weighted_pf = round(float(raw_pf if (has_telemetry and raw_pf is not None) else 0.81), 2)
    running_hours = float(summary.get("running_hours") or 0.0)
    duration_hours = float(summary.get("duration_hours") or 24.0)

    rated_kw = float(profile.motor_rating_kw or 22.0)
    ie1, ie2, ie3, ie4 = lookup_iec_efficiencies(rated_kw)
    current_eff = float(profile.rated_efficiency_pct or ie2)
    loading_pct = round(min(100.0, max(0.0, (avg_kw / rated_kw * 100.0))), 1)

    duty_ratio = min(1.0, max(0.0, running_hours / duration_hours)) if (has_telemetry and duration_hours > 0) else 0.57
    projected_annual_hours = round(7200.0 * duty_ratio, 0)
    duty_pct = round(duty_ratio * 100.0, 1)

    if loading_pct < 40.0:
        loading_status = "severely_underloaded"
        loading_badge = f"Underloaded ({loading_pct}%) - Right-Sizing High Priority"
        loading_note = (
            f"The motor currently operates at only {loading_pct}% of rated capacity ({avg_kw} kW on a {rated_kw} kW motor). "
            f"At under 40% load, induction motor efficiency drops sharply and power factor degrades to {weighted_pf}. "
            "Right-sizing to an appropriately rated motor will operate in the peak 65-80% efficiency zone."
        )
    elif loading_pct < 60.0:
        loading_status = "lightly_loaded"
        loading_badge = f"Lightly Loaded ({loading_pct}%)"
        loading_note = f"Motor runs at {loading_pct}% capacity. Upgrading to IE4 or downsizing by one frame size offers strong ROI."
    else:
        loading_status = "optimally_loaded"
        loading_badge = f"Optimally Loaded ({loading_pct}%)"
        loading_note = f"Motor operates at healthy loading ({loading_pct}%). Direct replacement with IE4 Super Premium motor is recommended."

    target_kw = max(avg_kw * 1.35, max_kw * 1.1)
    standard_sizes = [0.75, 1.1, 1.5, 2.2, 3.7, 5.5, 7.5, 11.0, 15.0, 18.5, 22.0, 30.0, 37.0, 45.0, 55.0, 75.0]
    right_size_kw = next((k for k in standard_sizes if k >= target_kw), rated_kw)
    if right_size_kw >= rated_kw and rated_kw > 11.0:
        right_size_kw = max([k for k in standard_sizes if k < rated_kw] or [rated_kw])

    _, _, _, right_size_ie4 = lookup_iec_efficiencies(right_size_kw)

    presets = [
        {
            "id": "ie3_upgrade",
            "name": f"IE3 Premium Upgrade ({rated_kw:.1f} kW)",
            "candidate_rating_kw": rated_kw,
            "candidate_efficiency_pct": ie3,
            "estimated_investment": float(profile.motor_investment or round(rated_kw * 2500, -2)),
            "installation_cost": float(profile.installation_cost or 5000.0),
            "description": f"Direct drop-in replacement with LEDL/industry IE3 motor ({ie3}% efficiency). Same frame size.",
        },
        {
            "id": "ie4_upgrade",
            "name": f"IE4 Super Premium Upgrade ({rated_kw:.1f} kW)",
            "candidate_rating_kw": rated_kw,
            "candidate_efficiency_pct": ie4,
            "estimated_investment": float(profile.motor_investment or round(rated_kw * 3500, -2)),
            "installation_cost": float(profile.installation_cost or 5000.0),
            "description": f"Highest efficiency standard ({ie4}% efficiency).",
        },
        {
            "id": "right_size_ie4",
            "name": f"Smart Right-Sizing: {right_size_kw:.1f} kW IE4",
            "candidate_rating_kw": right_size_kw,
            "candidate_efficiency_pct": right_size_ie4,
            "estimated_investment": float(round(right_size_kw * 3800, -2)),
            "installation_cost": float(profile.installation_cost or 5000.0),
            "description": (
                f"Downsize from {rated_kw:.1f} kW to {right_size_kw:.1f} kW IE4. "
                f"Increases loading from {loading_pct}% to {round((avg_kw/right_size_kw)*100, 1)}%."
            ),
            "recommended": loading_pct < 45.0,
        },
    ]

    default_tariff = float(profile.electricity_tariff or 10.0)
    default_hours = float(profile.annual_operating_hours or projected_annual_hours or 4500.0)
    active_preset = presets[2] if loading_pct < 45.0 else presets[1]

    initial_roi = calculate_roi_metrics(
        avg_kw=avg_kw,
        current_eff=current_eff,
        candidate_eff=active_preset["candidate_efficiency_pct"],
        candidate_kw=active_preset["candidate_rating_kw"],
        rated_kw=rated_kw,
        annual_hours=default_hours,
        tariff=default_tariff,
        motor_investment=active_preset["estimated_investment"],
        installation_cost=active_preset["installation_cost"],
    )

    return {
        "device": {
            "device_id": device.device_id,
            "alias": device.alias,
            "motor_make": profile.motor_make or "LEDL",
            "motor_rating_kw": rated_kw,
            "rated_current_amps": profile.rated_current_amps,
            "rated_efficiency_pct": current_eff,
            "machine_name": profile.machine_name or "Compressor / Drive Motor",
            "machine_model_no": profile.machine_model_no or "",
            "location": profile.location or "Plant Floor",
        },
        "telemetry_metrics": {
            "avg_kw": avg_kw,
            "max_kw": max_kw,
            "loading_pct": loading_pct,
            "loading_status": loading_status,
            "loading_badge": loading_badge,
            "loading_note": loading_note,
            "weighted_pf": weighted_pf,
            "running_hours": running_hours,
            "duration_hours": duration_hours,
            "duty_pct": duty_pct,
            "projected_annual_loaded_hours": projected_annual_hours,
            "energy_study_kwh": summary.get("energy_kwh", 0.0),
        },
        "iec_standards": {
            "ie1_standard": ie1,
            "ie2_high": ie2,
            "ie3_premium": ie3,
            "ie4_super_premium": ie4,
        },
        "presets": presets,
        "default_subjective_inputs": {
            "selected_preset_id": active_preset["id"],
            "motor_investment": active_preset["estimated_investment"],
            "installation_cost": active_preset["installation_cost"],
            "electricity_tariff": default_tariff,
            "annual_operating_hours": default_hours,
            "candidate_efficiency_pct": active_preset["candidate_efficiency_pct"],
            "candidate_rating_kw": active_preset["candidate_rating_kw"],
        },
        "initial_calculated_roi": initial_roi,
    }
