import os
from contextlib import contextmanager

from sqlalchemy import URL, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from backend.database import DB_PATH


def get_database_url():
    configured = os.environ.get("ROADRESQ_DATABASE_URL")
    if configured:
        return configured
    return URL.create("sqlite", database=str(DB_PATH))


def create_database_engine(url=None):
    database_url = url or get_database_url()
    options = {"pool_pre_ping": True}
    if str(database_url).startswith("sqlite:"):
        options["connect_args"] = {"check_same_thread": False}
    engine = create_engine(database_url, **options)

    if engine.dialect.name == "sqlite":
        @event.listens_for(engine, "connect")
        def enable_foreign_keys(connection, _record):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


engine = create_database_engine()
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)


@contextmanager
def session_scope():
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
