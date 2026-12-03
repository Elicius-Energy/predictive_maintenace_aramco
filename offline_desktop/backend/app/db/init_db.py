from app.db.base import Base, get_engine, SessionLocal
from app.db.models import Tenant, User


def init_db():
    eng = get_engine()
    Base.metadata.create_all(bind=eng)
    db = SessionLocal()
    try:
        if not db.query(Tenant).filter_by(tenant_id="default").first():
            db.add(Tenant(tenant_id="default", name="LEDL Offline Desktop", is_active=True))
        if not db.query(User).filter_by(username="offline_admin").first():
            db.add(User(username="offline_admin", password_hash="offline", role="admin", tenant_id="default", is_active=True))
        db.commit()
    finally:
        db.close()
