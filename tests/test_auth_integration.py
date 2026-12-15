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
    from backend.models import AuditLog, Ambulance, Role, User, UserRole
    from backend.orm import SessionLocal, engine
    from backend.auth import create_password_hash
    from backend.rate_limit import limiter
    from sqlalchemy import select
    from unittest.mock import patch
    from urllib.error import URLError

    app.config.update(TESTING=True)
    assert limiter in app.extensions["limiter"]
    assert len(app.extensions["limiter"]) == 1
    admin_id = create_administrator("admin@example.test", "TEST ADMIN", "test-admin-password-2026")
    with SessionLocal() as db:
        bootstrap_audit = db.scalar(
            select(AuditLog).where(
                AuditLog.action == "account_created",
                AuditLog.entity_id == str(admin_id),
            )
        )
        assert bootstrap_audit is not None and bootstrap_audit.actor_id is None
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
    assert client.get("/").status_code == 200
    assert client.get("/static/script.js").status_code == 200
    assert client.get("/api/v1/health").status_code == 200
    assert client.get("/api/v1/openapi.json").status_code == 200
    assert client.get("/api/v1/dashboard").status_code == 401
    assert client.get("/api/v1/auth/session").get_json()["user"] is None
    csrf = client.get("/api/v1/auth/csrf").get_json()["csrf_token"]
    assert client.get("/api/v1/admin/account-roles").status_code == 401
    assert client.post("/api/v1/admin/accounts", json={}).status_code == 401
    csrf = client.get("/api/v1/auth/csrf").get_json()["csrf_token"]
    assert client.post(
        "/api/v1/auth/login",
        json=[1],
        headers={"X-CSRF-Token": csrf},
    ).status_code == 400
    assert client.post(
        "/api/v1/auth/login",
        json={"email": "admin@example.test", "password": "test-admin-password-2026"},
    ).status_code == 403
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "admin@example.test", "password": "test-admin-password-2026"},
        headers={"X-CSRF-Token": csrf},
    )
    assert login.status_code == 200
    cookie = login.headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie
    csrf = login.get_json()["csrf_token"]
    current_user = client.get("/api/v1/auth/session").get_json()["user"]
    assert current_user["email"] == "admin@example.test"
    assert client.get("/api/dashboard-data").status_code == 200
    available_roles = client.get("/api/v1/admin/account-roles").get_json()["roles"]
    assert {role["name"] for role in available_roles} == {
        "administrator", "dispatcher", "responder", "hospital_partner", "ambulance_partner", "analyst"
    }

    account_payload = {
        "display_name": "TEST DISPATCHER",
        "email": "dispatcher@example.test",
        "password": "test-dispatcher-password-2026",
        "role": "dispatcher",
    }
    assert client.post("/api/v1/admin/accounts", json=account_payload).status_code == 403
    created_account = client.post(
        "/api/v1/admin/accounts",
        json=account_payload,
        headers={"X-CSRF-Token": csrf},
    )
    assert created_account.status_code == 201, created_account.get_json()
    account_id = created_account.get_json()["account"]["id"]
    assert client.post(
        "/api/v1/admin/accounts",
        json={**account_payload, "email": "DISPATCHER@example.test"},
        headers={"X-CSRF-Token": csrf},
    ).status_code == 409
    assert client.post(
        "/api/v1/admin/accounts",
        json={**account_payload, "email": "weak@example.test", "password": "abcdefghijkl"},
        headers={"X-CSRF-Token": csrf},
    ).status_code == 400
    assert client.post(
        "/api/v1/admin/accounts",
        json={**account_payload, "email": "invalid-role@example.test", "role": "root"},
        headers={"X-CSRF-Token": csrf},
    ).status_code == 400
    with SessionLocal() as db:
        account = db.get(User, account_id)
        assert account.email == "dispatcher@example.test"
        assert account.password_hash != account_payload["password"]
        assert db.scalar(
            select(AuditLog).where(
                AuditLog.action == "account_created",
                AuditLog.entity_id == str(account_id),
            )
        ).actor_id == current_user["id"]

    provisioned_client = app.test_client()
    csrf = provisioned_client.get("/api/v1/auth/csrf").get_json()["csrf_token"]
    provisioned_login = provisioned_client.post(
        "/api/v1/auth/login",
        json={"email": "dispatcher@example.test", "password": account_payload["password"]},
        headers={"X-CSRF-Token": csrf},
    )
    assert provisioned_login.status_code == 200
    assert provisioned_login.get_json()["user"]["roles"] == ["dispatcher"]
    assert provisioned_client.get("/api/dashboard-data").status_code == 200
    assert provisioned_client.get("/api/v1/incidents").status_code == 200
    assert provisioned_client.get("/api/v1/auth/session").get_json()["user"]["email"] == "dispatcher@example.test"
    csrf = provisioned_login.get_json()["csrf_token"]
    assert provisioned_client.post(
        "/api/v1/auth/logout",
        headers={"X-CSRF-Token": csrf},
    ).status_code == 200
    assert provisioned_client.get("/api/dashboard-data").status_code == 401
    csrf = client.get("/api/v1/auth/csrf").get_json()["csrf_token"]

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
    assert client.post(
        "/api/v1/incidents",
        json=[1],
        headers={"X-CSRF-Token": csrf},
    ).status_code == 400
    assert client.get("/api/v1/incidents?page=1&per_page=1").get_json()["pagination"]["total"] == 1
    update = client.patch(
        f"/api/v1/incidents/{incident_id}",
        json={"description": "updated audit description"},
        headers={"X-CSRF-Token": csrf},
    )
    assert update.status_code == 200
    assert update.get_json()["incident"]["description"] == "updated audit description"
    assert client.patch(
        f"/api/v1/incidents/{incident_id}",
        json={"unknown_field": "ignored"},
        headers={"X-CSRF-Token": csrf},
    ).status_code == 400
    assert client.patch(
        f"/api/v1/incidents/{incident_id}/location",
        json={"latitude": 91, "longitude": 0},
        headers={"X-CSRF-Token": csrf},
    ).status_code == 400
    assert client.patch(
        f"/api/v1/incidents/{incident_id}/status",
        json={"status": "not-a-status"},
        headers={"X-CSRF-Token": csrf},
    ).status_code == 400
    assert client.patch(
        "/api/v1/incidents/999999/status",
        json={"status": "Resolved"},
        headers={"X-CSRF-Token": csrf},
    ).status_code == 404
    assert client.post(
        "/api/incidents/999999/dispatch",
        json={},
        headers={"X-CSRF-Token": csrf},
    ).status_code == 404
    assert client.post(
        f"/api/v1/incidents/{incident_id}/assignments/ambulance",
        json={"ambulance_id": 999999},
        headers={"X-CSRF-Token": csrf},
    ).status_code == 404
    assert client.post(
        f"/api/v1/incidents/{incident_id}/hospital-selection",
        json={"hospital_id": 999999},
        headers={"X-CSRF-Token": csrf},
    ).status_code == 404
    assert client.post(
        f"/api/v1/incidents/{incident_id}/notifications",
        json={},
        headers={"X-CSRF-Token": csrf},
    ).status_code == 404
    assert client.post(
        f"/api/v1/incidents/{incident_id}/acknowledgements",
        json={},
        headers={"X-CSRF-Token": csrf},
    ).status_code == 409
    assert client.post(
        f"/api/v1/incidents/{incident_id}/verify-location",
        json={"verified": False},
        headers={"X-CSRF-Token": csrf},
    ).status_code == 200
    assert client.get(f"/api/v1/incidents/{incident_id}").get_json()["status"] == "Pending Verification"
    assert client.post(
        f"/api/v1/incidents/{incident_id}/verify-location",
        json={"verified": "not-a-boolean"},
        headers={"X-CSRF-Token": csrf},
    ).status_code == 400
    assert client.get("/api/v1/incidents/999999/timeline").status_code == 404
    assert client.get(f"/api/v1/incidents/{incident_id}/timeline").status_code == 200
    assert client.get("/api/v1/ambulances/999999/tracking").status_code == 404
    assert client.get("/api/v1/ambulances/1/tracking").status_code == 200
    assert client.patch(
        f"/api/v1/incidents/{incident_id}/location",
        json={"latitude": None, "longitude": None},
    ).status_code == 403
    assert client.patch(
        "/api/v1/ambulances/1/status",
        json={"status": "Offline"},
        headers={"X-CSRF-Token": csrf},
    ).status_code == 200
    assert client.post(
        "/api/v1/devices/register",
        json={"device_id": "TEST-DEVICE-1", "name": "Test device"},
        headers={"X-CSRF-Token": csrf},
    ).status_code == 201
    assert client.post(
        "/api/v1/devices/register",
        json={"device_id": "TEST-DEVICE-1", "name": "Test device"},
        headers={"X-CSRF-Token": csrf},
    ).status_code == 409
    assert client.post(
        "/api/v1/devices/telemetry",
        json={"device_id": "UNREGISTERED-DEVICE", "value": 1},
        headers={"X-CSRF-Token": csrf},
    ).status_code == 404
    assert client.post(
        "/api/v1/devices/telemetry",
        json={"device_id": "TEST-DEVICE-1", "value": 1},
        headers={"X-CSRF-Token": csrf},
    ).status_code == 202
    assert client.post(
        "/api/v1/devices/telemetry",
        json=[1],
        headers={"X-CSRF-Token": csrf},
    ).status_code == 400
    assert client.get(f"/api/v1/incidents/{incident_id}/passport").status_code == 200
    assert client.get("/api/hospitals/nearby").status_code == 400
    assert client.get("/api/hospitals/nearby?latitude=91&longitude=0").status_code == 400
    assert client.get("/api/v1/ambulances/nearby").status_code == 400
    assert client.get("/api/v1/ambulances/nearby?latitude=91&longitude=0").status_code == 400
    assert client.get(f"/api/v1/incidents/{incident_id}/facility-matches").status_code == 400

    class OverpassResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return b'{"elements":[]}'

    with patch("backend.app.urllib.request.urlopen", return_value=OverpassResponse()):
        nearby = client.get("/api/hospitals/nearby?latitude=0&longitude=0")
    assert nearby.status_code == 200
    assert nearby.get_json()["facilities"] == []
    assert nearby.get_json()["latitude"] == 0

    with patch(
        "backend.app.urllib.request.urlopen",
        side_effect=[URLError("temporary outage"), OverpassResponse()],
    ) as urlopen:
        retried = client.get("/api/hospitals/nearby?latitude=20&longitude=20")
    assert retried.status_code == 200
    assert urlopen.call_count == 2

    with patch(
        "backend.app.urllib.request.urlopen",
        side_effect=URLError("source unavailable"),
    ) as urlopen:
        unavailable = client.get("/api/hospitals/nearby?latitude=30&longitude=30")
    assert unavailable.status_code == 503
    assert urlopen.call_count == 2

    assert client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": "invalid"}).status_code == 403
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
    assert analyst_client.patch(
        "/api/ambulances/1/status",
        json={"status": "Available"},
        headers={"X-CSRF-Token": analyst_login.get_json()["csrf_token"]},
    ).status_code == 403
    assert analyst_client.get("/api/v1/analytics/overview").status_code == 200
    assert analyst_client.get("/api/v1/admin/account-roles").status_code == 403
    assert analyst_client.post(
        "/api/v1/admin/accounts",
        json={"display_name": "TEST", "email": "unauthorized@example.test", "password": "test-password-2026", "role": "administrator"},
        headers={"X-CSRF-Token": analyst_login.get_json()["csrf_token"]},
    ).status_code == 403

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


def test_rate_limiter_import_is_not_shadowed_by_backend_module(tmp_path):
    env = os.environ.copy()
    env["ROADRESQ_DB_PATH"] = str(tmp_path / "import-test.db")
    env.pop("ROADRESQ_DATABASE_URL", None)
    env["FLASK_SECRET_KEY"] = "isolated-import-test-key"
    env["ROADRESQ_AUTO_MIGRATE"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    check = textwrap.dedent(
        f"""
        import sys
        from pathlib import Path

        root = Path({str(ROOT)!r})
        sys.path.insert(0, str(root / "backend"))
        from flask_limiter import Limiter
        import limits

        assert Path(limits.__file__).resolve().parent != (root / "backend").resolve()
        from backend.rate_limit import limiter
        from backend.app import app

        assert isinstance(limiter, Limiter)
        assert limiter in app.extensions["limiter"]
        assert "backend.limits" not in sys.modules
        """
    )
    result = subprocess.run(
        [sys.executable, "-B", "-c", check],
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
