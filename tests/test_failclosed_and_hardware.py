import os
import subprocess
import sys
import textwrap
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


FINAL_SECURITY_CHECK = textwrap.dedent(
    """
    from backend.app import app
    from backend.create_admin import create_administrator
    from backend.models import Role, User, UserRole
    from backend.orm import SessionLocal
    from backend.auth import create_password_hash
    from sqlalchemy import select

    app.config.update(TESTING=True)
    create_administrator("final-admin@example.test", "TEST ADMIN", "final-admin-password-2026")
    with SessionLocal.begin() as db:
        responder_role = db.scalar(select(Role).where(Role.name == "responder"))
        responder = User(email="final-responder@example.test", display_name="TEST RESPONDER", password_hash=create_password_hash("final-responder-password-2026"))
        db.add(responder)
        db.flush()
        db.add(UserRole(user_id=responder.id, role_id=responder_role.id))

    client = app.test_client()
    assert client.get("/api/v1/not-an-endpoint").status_code == 401

    csrf = client.get("/api/v1/auth/csrf").get_json()["csrf_token"]
    login = client.post("/api/v1/auth/login", json={"email":"final-admin@example.test","password":"final-admin-password-2026"}, headers={"X-CSRF-Token":csrf})
    assert login.status_code == 200
    csrf = login.get_json()["csrf_token"]
    assert client.get("/api/v1/not-an-endpoint").status_code == 403
    assert client.post("/api/v1/devices/register", json={"device_id":"ESP32-FINAL-1","name":"TEST ESP32"}, headers={"X-CSRF-Token":csrf}).status_code == 201
    registered = client.post("/api/v1/devices/register", json={"device_id":"ESP32-FINAL-1","name":"Duplicate"}, headers={"X-CSRF-Token":csrf})
    assert registered.status_code == 409

    unauthenticated = app.test_client()
    assert unauthenticated.post("/api/devices/telemetry", json={"device_id":"ESP32-FINAL-1","accelerometer_z":1}).status_code == 401
    assert unauthenticated.post("/api/devices/telemetry", json={"device_id":"ESP32-FINAL-1","accelerometer_z":1,"latitude":91}, headers={"X-Device-Key":"wrong"}).status_code == 401
    assert unauthenticated.post("/api/devices/telemetry", json={"device_id":"MISSING","value":1}).status_code == 404

    responder_client = app.test_client()
    csrf = responder_client.get("/api/v1/auth/csrf").get_json()["csrf_token"]
    responder_login = responder_client.post("/api/v1/auth/login", json={"email":"final-responder@example.test","password":"final-responder-password-2026"}, headers={"X-CSRF-Token":csrf})
    assert responder_login.status_code == 200
    responder_csrf = responder_login.get_json()["csrf_token"]
    assert responder_client.post("/api/v1/devices/telemetry", json={"device_id":"ESP32-FINAL-1","accelerometer_z":1}, headers={"X-CSRF-Token":responder_csrf}).status_code == 202
    assert responder_client.post("/api/v1/devices/telemetry", json={"device_id":"ESP32-FINAL-1","latitude":91}, headers={"X-CSRF-Token":responder_csrf}).status_code == 400
    assert responder_client.get("/api/v1/devices/ESP32-FINAL-1/telemetry").status_code == 200
    """
)


def test_fail_closed_permissions_and_hardware_validation(tmp_path):
    env = os.environ.copy()
    env["ROADRESQ_DB_PATH"] = str(tmp_path / "final-security.db")
    env.pop("ROADRESQ_DATABASE_URL", None)
    env["FLASK_SECRET_KEY"] = "isolated-final-security-key"
    env["ROADRESQ_AUTO_MIGRATE"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    result = subprocess.run(
        [sys.executable, "-B", "-c", FINAL_SECURITY_CHECK],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
