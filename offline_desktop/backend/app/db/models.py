"""
SQLAlchemy ORM models for the Standalone Offline Desktop Application.
Matches the cloud schema while adding `synced_to_cloud` tracking on Reading and PowerStudy.
"""
from datetime import datetime, timezone
from sqlalchemy import (
    Column, Integer, BigInteger, String, Float, Boolean,
    DateTime, ForeignKey, PrimaryKeyConstraint, Index, Text, JSON
)
from sqlalchemy.orm import relationship
from app.db.base import Base


class Tenant(Base):
    __tablename__ = "tenants"

    tenant_id = Column(String(64), primary_key=True, index=True)
    name = Column(String(255), nullable=False)
    plan_tier = Column(String(50), default="enterprise", nullable=False)
    max_devices = Column(Integer, default=500, nullable=False)
    max_monthly_reports = Column(Integer, default=5000, nullable=False)
    daily_ai_queries = Column(Integer, default=0, nullable=False)
    retention_days = Column(Integer, default=3650, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    license_key = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    username = Column(String(100), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), default="offline", nullable=False)
    role = Column(String(50), default="admin", nullable=False)
    tenant_id = Column(String(64), default="default", nullable=False, index=True)
    is_active = Column(Boolean, default=True, nullable=False)
    must_change_password = Column(Boolean, default=False, nullable=False)
    session_version = Column(Integer, default=0, nullable=False)
    mfa_secret = Column(String(64), nullable=True)
    mfa_enabled = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class Device(Base):
    __tablename__ = "devices"

    device_id = Column(String(64), primary_key=True, index=True)
    tenant_id = Column(String(64), default="default", nullable=False, index=True)
    alias = Column(String(100), nullable=True)
    fw_ver = Column(String(32), nullable=True)
    first_seen = Column(DateTime(timezone=True), nullable=True)
    last_seen = Column(DateTime(timezone=True), nullable=True)
    expected_interval_s = Column(Integer, default=60, nullable=False)
    status = Column(String(50), default="Normal", nullable=False)
    status_detail = Column(JSON, default=dict, nullable=False)
    configured = Column(Boolean, default=False, nullable=False)
    synced_to_cloud = Column(Boolean, default=False, nullable=False)

    profile = relationship("DeviceProfile", back_populates="device", uselist=False, cascade="all, delete-orphan")
    baseline = relationship("DeviceBaseline", back_populates="device", uselist=False, cascade="all, delete-orphan")
    alerts = relationship("Alert", back_populates="device", cascade="all, delete-orphan")
    reports = relationship("Report", back_populates="device", cascade="all, delete-orphan")


class DeviceProfile(Base):
    __tablename__ = "device_profiles"

    device_id = Column(String(64), ForeignKey("devices.device_id", ondelete="CASCADE"), primary_key=True)
    nominal_voltage = Column(Float, default=240.0, nullable=False)
    ct_rated_current = Column(Float, default=100.0, nullable=False)
    customer_name = Column(String(255), default="", nullable=True)
    location = Column(String(255), default="Coimbatore", nullable=True)
    department = Column(String(255), default="Energy Audit Department", nullable=True)
    contact_person = Column(String(255), default="", nullable=True)
    contact_number = Column(String(100), default="", nullable=True)
    motor_make = Column(String(255), default="", nullable=True)
    motor_rating_kw = Column(Float, nullable=True)
    frame_size = Column(String(100), default="", nullable=True)
    rated_current_amps = Column(Float, nullable=True)
    rated_speed_rpm = Column(Float, nullable=True)
    rated_voltage = Column(Float, nullable=True)
    rated_efficiency_pct = Column(Float, nullable=True)
    motor_connection = Column(String(50), default="", nullable=True)
    motor_duty = Column(String(50), default="", nullable=True)
    insulation_class = Column(String(50), default="", nullable=True)
    motor_type = Column(String(100), default="", nullable=True)
    serial_number = Column(String(100), default="", nullable=True)
    machine_name = Column(String(255), default="Ring Frame 14", nullable=True)
    machine_make = Column(String(255), default="Lakshmi Machine Works", nullable=True)
    machine_model_no = Column(String(100), default="LR9/AXL", nullable=True)
    machine_count = Column(String(100), default="40s Ne", nullable=True)
    machine_tpi = Column(String(100), default="28.5", nullable=True)
    raw_material = Column(String(100), default="100% Combed Cotton", nullable=True)
    machine_rpm_max = Column(Float, default=18000.0, nullable=True)
    machine_rpm_avg = Column(Float, default=16500.0, nullable=True)
    no_of_spindles = Column(Integer, default=1200, nullable=True)
    doff_time_min = Column(Float, default=None, nullable=True)
    inverter_make = Column(String(255), default="", nullable=True)
    inverter_model = Column(String(255), default="", nullable=True)
    rep_name = Column(String(255), default="", nullable=True)
    rep_designation = Column(String(255), default="", nullable=True)
    rep_contact_number = Column(String(100), default="", nullable=True)
    rep_email = Column(String(255), default="", nullable=True)
    signatory_customer_name = Column(String(255), default="", nullable=True)
    signatory_designation = Column(String(255), default="", nullable=True)
    electricity_tariff = Column(Float, nullable=True)
    annual_operating_hours = Column(Float, nullable=True)
    motor_investment = Column(Float, default=0.0, nullable=False)
    installation_cost = Column(Float, default=0.0, nullable=False)
    replacement_motor_rating_kw = Column(Float, nullable=True)
    replacement_motor_efficiency_pct = Column(Float, nullable=True)
    idle_threshold_kw = Column(Float, nullable=True)
    thresholds = Column(JSON, default=dict, nullable=False)
    email_alerts_enabled = Column(Boolean, default=False, nullable=False)
    alert_email = Column(String(255), nullable=True)
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    device = relationship("Device", back_populates="profile")


class DeviceBaseline(Base):
    __tablename__ = "device_baseline"

    device_id = Column(String(64), ForeignKey("devices.device_id", ondelete="CASCADE"), primary_key=True)
    captured_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    per_phase_pf = Column(JSON, default=dict, nullable=False)
    per_phase_current_share = Column(JSON, default=dict, nullable=False)
    tolerance_pct = Column(Float, default=30.0, nullable=False)

    device = relationship("Device", back_populates="baseline")


class Reading(Base):
    __tablename__ = "readings"

    device_id = Column(String(64), nullable=False, index=True)
    ts = Column(DateTime(timezone=True), nullable=False, index=True)
    received_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    fw_ver = Column(String(32), nullable=True)

    v1n = Column(Float, nullable=True)
    v2n = Column(Float, nullable=True)
    v3n = Column(Float, nullable=True)
    vln_avg = Column(Float, nullable=True)
    v12 = Column(Float, nullable=True)
    v23 = Column(Float, nullable=True)
    v31 = Column(Float, nullable=True)
    vll_avg = Column(Float, nullable=True)
    i1 = Column(Float, nullable=True)
    i2 = Column(Float, nullable=True)
    i3 = Column(Float, nullable=True)
    i_avg = Column(Float, nullable=True)
    kw1 = Column(Float, nullable=True)
    kw2 = Column(Float, nullable=True)
    kw3 = Column(Float, nullable=True)
    t_kw = Column(Float, nullable=True)
    kvar1 = Column(Float, nullable=True)
    kvar2 = Column(Float, nullable=True)
    kvar3 = Column(Float, nullable=True)
    t_kvar = Column(Float, nullable=True)
    kva1 = Column(Float, nullable=True)
    kva2 = Column(Float, nullable=True)
    kva3 = Column(Float, nullable=True)
    t_kva = Column(Float, nullable=True)
    pf1 = Column(Float, nullable=True)
    pf2 = Column(Float, nullable=True)
    pf3 = Column(Float, nullable=True)
    pf_avg = Column(Float, nullable=True)
    freq = Column(Float, nullable=True)
    kwh_imp = Column(BigInteger, nullable=True)
    kwh_exp = Column(BigInteger, nullable=True)
    kvarh_imp = Column(BigInteger, nullable=True)
    kvarh_exp = Column(BigInteger, nullable=True)
    t_kvah = Column(BigInteger, nullable=True)
    md_kw = Column(Float, nullable=True)
    md_kvar = Column(Float, nullable=True)
    md_kva = Column(Float, nullable=True)
    temperature = Column(Float, nullable=True)
    rpm = Column(Float, nullable=True)
    raw = Column(JSON, nullable=True)
    synced_to_cloud = Column(Boolean, default=False, nullable=False, index=True)

    __table_args__ = (
        PrimaryKeyConstraint("device_id", "ts"),
        Index("idx_readings_device_ts", "device_id", "ts"),
        Index("idx_readings_unsynced", "synced_to_cloud", "device_id", "ts"),
    )


class Alert(Base):
    __tablename__ = "alerts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    device_id = Column(String(64), ForeignKey("devices.device_id", ondelete="CASCADE"), nullable=False, index=True)
    type = Column(String(100), nullable=False)
    phase = Column(String(10), nullable=True)
    severity = Column(String(50), nullable=False)
    started_at = Column(DateTime(timezone=True), nullable=False, index=True)
    cleared_at = Column(DateTime(timezone=True), nullable=True, index=True)
    acknowledged_by = Column(String(100), nullable=True)
    acknowledged_at = Column(DateTime(timezone=True), nullable=True)
    details = Column(JSON, default=dict, nullable=False)

    device = relationship("Device", back_populates="alerts")


class Report(Base):
    __tablename__ = "reports"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(String(64), default="default", nullable=False, index=True)
    report_no = Column(String(100), unique=True, nullable=False, index=True)
    device_id = Column(String(64), ForeignKey("devices.device_id", ondelete="CASCADE"), nullable=False, index=True)
    created_by = Column(String(100), default="offline_admin", nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    params = Column(JSON, nullable=False)
    config_snapshot = Column(JSON, nullable=False)
    summary = Column(JSON, nullable=False)
    file_path = Column(String(512), nullable=False)

    device = relationship("Device", back_populates="reports")


class PowerStudy(Base):
    __tablename__ = "power_studies"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(String(64), default="default", nullable=False, index=True)
    study_code = Column(String(32), unique=True, nullable=False, index=True)
    device_id = Column(String(64), ForeignKey("devices.device_id", ondelete="CASCADE"), nullable=False, index=True)
    customer_name = Column(String(255), default="", nullable=False)
    status = Column(String(32), default="running", nullable=False, index=True)
    started_at = Column(DateTime(timezone=True), nullable=False, index=True)
    stopped_at = Column(DateTime(timezone=True), nullable=True)
    duration_seconds = Column(Integer, nullable=True)
    energy_kwh = Column(Float, nullable=True)
    running_hours = Column(Float, nullable=True)
    avg_kw = Column(Float, nullable=True)
    kwh_per_running_hour = Column(Float, nullable=True)
    started_by = Column(String(100), nullable=True)
    stopped_by = Column(String(100), nullable=True)
    summary_snapshot = Column(JSON, default=dict, nullable=False)
    synced_to_cloud = Column(Boolean, default=False, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    device = relationship("Device")
