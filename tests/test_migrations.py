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
        assert {"users", "roles", "authentication_sessions", "incident_locations", "incident_verifications", "audit_logs"} <= tables
        incident_columns = {column["name"] for column in inspect(engine).get_columns("incidents")}
        assert "updated_at" in incident_columns
        device_columns = {column["name"] for column in inspect(engine).get_columns("devices")}
        telemetry_columns = {column["name"] for column in inspect(engine).get_columns("device_telemetry")}
        assert {"api_key_hash", "connection_status", "health_status", "last_error"} <= device_columns
        assert {"incident_id", "validation_status"} <= telemetry_columns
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
        assert "updated_at" in {row[1] for row in connection.execute("PRAGMA table_info(incidents)")}
    finally:
        connection.close()


def test_updated_at_migration_backfills_and_tracks_existing_incidents(tmp_path, monkeypatch):
    database_path = tmp_path / "timestamp.db"
    connection = sqlite3.connect(database_path)
    connection.execute(
        "CREATE TABLE incidents (id INTEGER PRIMARY KEY, user_name TEXT NOT NULL, created_at TEXT, status TEXT)"
    )
    connection.execute(
        "INSERT INTO incidents (id, user_name, created_at, status) VALUES (9, 'TEST ONLY', '2000-01-01 00:00:00', 'Pending Verification')"
    )
    connection.commit()
    connection.close()

    migrate_to_head(monkeypatch, database_path)

    connection = sqlite3.connect(database_path)
    try:
        original_updated = connection.execute(
            "SELECT updated_at FROM incidents WHERE id=9"
        ).fetchone()[0]
        assert original_updated == "2000-01-01 00:00:00"
        connection.execute("UPDATE incidents SET status='Verified' WHERE id=9")
        connection.commit()
        current_updated = connection.execute(
            "SELECT updated_at FROM incidents WHERE id=9"
        ).fetchone()[0]
        assert current_updated != original_updated
        assert connection.execute("SELECT user_name FROM incidents WHERE id=9").fetchone()[0] == "TEST ONLY"
        connection.execute(
            "INSERT INTO incidents (id, user_name, created_at, status) VALUES (10, 'NEW TEST ONLY', NULL, 'Pending Verification')"
        )
        connection.commit()
        inserted_updated = connection.execute(
            "SELECT updated_at FROM incidents WHERE id=10"
        ).fetchone()[0]
        assert inserted_updated is not None
    finally:
        connection.close()
