"""
SQLite WAL engine and dynamic session factory for the standalone offline desktop app.
Automatically switches engine if ELICIUS_OFFLINE_DATA_DIR changes during test runs.
"""
from sqlalchemy import create_engine, event
from sqlalchemy.orm import declarative_base, sessionmaker
from app.config import settings

Base = declarative_base()

_engines_by_path = {}


def get_engine():
    db_path = settings.DB_PATH
    if db_path not in _engines_by_path:
        eng = create_engine(
            f"sqlite:///{db_path}",
            connect_args={"check_same_thread": False, "timeout": 15},
        )

        @event.listens_for(eng, "connect")
        def _set_sqlite_pragma(dbapi_conn, _record):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA synchronous=NORMAL;")
            cur.execute("PRAGMA foreign_keys=ON;")
            cur.close()

        _engines_by_path[db_path] = eng
    return _engines_by_path[db_path]


def SessionLocal():
    maker = sessionmaker(autocommit=False, autoflush=False, bind=get_engine())
    return maker()
