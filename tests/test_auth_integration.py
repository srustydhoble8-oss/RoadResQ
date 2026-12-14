import os
import subprocess
import sys
import textwrap
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


AUTH_CHECK = textwrap.dedent(
    """
    from backend.app import app
    from backend.create_admin import create_administrator
    from backend.models import Ambulance, Role, User, UserRole
    from backend.orm import SessionLocal, engine
    from backend.auth import create_password_hash
    from sqlalchemy import select

    app.config.update(TESTING=True)
    create_administrator("admin@example.test", "TEST ADMIN", "test-admin-password-2026")
    with SessionLocal() as db:
        db.add(
            Ambulance(
                code="TEST-AMB-1",
                type="Test",
                location="Not available",
                eta_to_scene=0,
                status="Offline",
                provider="TEST ONLY",
                partner_id="TEST-AMB-1",
                api_key_hash="SECRET_TEST_HASH",
                availability_status="Unknown",
                connection_status="Unconnected",
            )
        )
        analyst_role = db.scalar(select(Role).where(Role.name == "analyst"))
        analyst = User(
            email="analyst@example.test",
            display_name="TEST ANALYST",
            password_hash=create_password_hash("test-analyst-password-2026"),
        )
        db.add(analyst)
        db.flush()
        db.add(UserRole(user_id=analyst.id, role_id=analyst_role.id))
        db.commit()

    client = app.test_client()
    assert client.get("/api/v1/health").status_code == 200
    assert client.get("/api/v1/openapi.json").status_code == 200
    assert client.get("/api/v1/dashboard").status_code == 401
    assert client.get("/api/v1/auth/session").get_json()["user"] is None
    csrf = client.get("/api/v1/auth/csrf").get_json()["csrf_token"]
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "admin@example.test", "password": "test-admin-password-2026"},
        headers={"X-CSRF-Token": csrf},
    )
    assert login.status_code == 200
    csrf = login.get_json()["csrf_token"]
    assert client.get("/api/v1/auth/session").status_code == 200
    dashboard = client.get("/api/v1/dashboard").get_json()
    assert "api_key_hash" not in dashboard["ambulances"][0]
    assert "driver_name" not in dashboard["ambulances"][0]
    assert "api_key_hash" not in client.get("/api/v1/ambulances").get_data(as_text=True)
    created = client.post(
        "/api/v1/incidents",
        json={"user_name": "TEST ONLY", "description": "auth integration test", "road_name": "TEST ONLY"},
        headers={"X-CSRF-Token": csrf},
    )
    assert created.status_code == 201
    incident_id = created.get_json()["incident_id"]
    assert client.get("/api/v1/incidents?page=1&per_page=1").get_json()["pagination"]["total"] == 1
    assert client.patch(
        f"/api/v1/incidents/{incident_id}/location",
        json={"latitude": None, "longitude": None},
    ).status_code == 403
    assert client.get(f"/api/v1/incidents/{incident_id}/passport").status_code == 200
    assert client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200
    assert client.get("/api/dashboard-data").status_code == 401

    analyst_client = app.test_client()
    csrf = analyst_client.get("/api/v1/auth/csrf").get_json()["csrf_token"]
    analyst_login = analyst_client.post(
        "/api/v1/auth/login",
        json={"email": "analyst@example.test", "password": "test-analyst-password-2026"},
        headers={"X-CSRF-Token": csrf},
    )
    assert analyst_login.status_code == 200
    assert analyst_client.get("/api/v1/dashboard").status_code == 403
    assert analyst_client.get("/api/v1/analytics/overview").status_code == 200

    limited_client = app.test_client()
    csrf = limited_client.get("/api/v1/auth/csrf").get_json()["csrf_token"]
    remote = {"REMOTE_ADDR": "192.0.2.10"}
    for _ in range(5):
        response = limited_client.post(
            "/api/v1/auth/login",
            json={"email": "nobody@example.test", "password": "invalid"},
            headers={"X-CSRF-Token": csrf},
            environ_overrides=remote,
        )
        assert response.status_code == 401
    assert limited_client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@example.test", "password": "invalid"},
        headers={"X-CSRF-Token": csrf},
        environ_overrides=remote,
    ).status_code == 429
    engine.dispose()
    """
)


def test_session_auth_csrf_roles_and_versioned_routes(tmp_path):
    env = os.environ.copy()
    env["ROADRESQ_DB_PATH"] = str(tmp_path / "auth-test.db")
    env.pop("ROADRESQ_DATABASE_URL", None)
    env["FLASK_SECRET_KEY"] = "isolated-test-key-not-for-deployment"
    env["ROADRESQ_AUTO_MIGRATE"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    result = subprocess.run(
        [sys.executable, "-B", "-c", AUTH_CHECK],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr


def test_production_requires_shared_rate_limit_storage(tmp_path):
    env = os.environ.copy()
    env["ROADRESQ_DB_PATH"] = str(tmp_path / "production-check.db")
    env.pop("ROADRESQ_DATABASE_URL", None)
    env["ROADRESQ_ENV"] = "production"
    env["FLASK_SECRET_KEY"] = "isolated-production-check-key"
    env["RATELIMIT_STORAGE_URI"] = "memory://"
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    result = subprocess.run(
        [sys.executable, "-B", "-c", "import backend.app"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0
    assert "Configure a shared RATELIMIT_STORAGE_URI for production." in result.stderr
