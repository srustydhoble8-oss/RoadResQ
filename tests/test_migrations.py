import sqlite3
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import URL, create_engine, inspect, text


ROOT = Path(__file__).resolve().parents[1]


def migrate_to_head(monkeypatch, database_path):
    database_url = URL.create("sqlite", database=str(database_path))
    monkeypatch.setenv("ROADRESQ_DATABASE_URL", database_url.render_as_string(hide_password=False))
    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")


def test_initial_migration_creates_foundation_schema(tmp_path, monkeypatch):
    database_path = tmp_path / "fresh.db"

    migrate_to_head(monkeypatch, database_path)

    engine = create_engine(URL.create("sqlite", database=str(database_path)))
    try:
        tables = set(inspect(engine).get_table_names())
        with engine.connect() as connection:
            roles = connection.execute(text("SELECT name FROM roles ORDER BY name")).scalars().all()
        assert {"users", "roles", "authentication_sessions", "incident_locations", "audit_logs"} <= tables
        assert roles == [
            "administrator",
            "ambulance_partner",
            "analyst",
            "dispatcher",
            "hospital_partner",
            "responder",
        ]
    finally:
        engine.dispose()


def test_initial_migration_preserves_existing_incidents(tmp_path, monkeypatch):
    database_path = tmp_path / "existing.db"
    connection = sqlite3.connect(database_path)
    connection.execute("CREATE TABLE incidents (id INTEGER PRIMARY KEY, user_name TEXT NOT NULL)")
    connection.execute("INSERT INTO incidents (id, user_name) VALUES (17, 'TEST ONLY')")
    connection.commit()
    connection.close()

    migrate_to_head(monkeypatch, database_path)

    connection = sqlite3.connect(database_path)
    try:
        preserved = connection.execute("SELECT id, user_name FROM incidents").fetchall()
        assert preserved == [(17, "TEST ONLY")]
    finally:
        connection.close()
