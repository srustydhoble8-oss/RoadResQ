import os
import subprocess
import sys
import textwrap
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


PASSPORT_CHECK = textwrap.dedent(
    """
    from backend.app import app
    from backend.auth import create_password_hash
    from backend.create_admin import create_administrator
    from backend.models import (
        AuditLog, Incident, IncidentLocation, IncidentVerification,
        Role, User, UserRole,
    )
    from backend.orm import SessionLocal, engine
    from sqlalchemy import select

    app.config.update(TESTING=True)
    operator_id = create_administrator(
        "operator@example.test", "Test Operator", "test-operator-password-2026"
    )
    client = app.test_client()
    csrf = client.get("/api/v1/auth/csrf").get_json()["csrf_token"]
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "operator@example.test", "password": "test-operator-password-2026"},
        headers={"X-CSRF-Token": csrf},
    )
    assert login.status_code == 200
    csrf = login.get_json()["csrf_token"]
    write_headers = {"X-CSRF-Token": csrf}

    created = client.post(
        "/api/v1/incidents",
        json={
            "user_name": "TEST REPORTER",
            "description": "TEST ONLY incident",
            "road_name": "TEST ROAD",
            "latitude": None,
            "longitude": None,
            "location_source": "not_captured",
        },
        headers=write_headers,
    )
    assert created.status_code == 201
    incident_id = created.get_json()["incident_id"]
    assert client.get("/api/v1/incidents/999999/passport").status_code == 404
    passport_response = client.get(f"/api/v1/incidents/{incident_id}/passport")
    assert passport_response.status_code == 200
    passport = passport_response.get_json()
    assert passport["passport_id"] == f"RRQ-{incident_id}"
    assert passport["created_at"] and passport["updated_at"]
    assert passport["location"]["latitude"] is None
    assert passport["location"]["longitude"] is None
    assert passport["location"]["source"] == "not_captured"
    assert passport["location"]["verification_status"] == "Pending Verification"
    assert passport["verification_history"][0]["status"] == "Pending Verification"
    assert passport["location_history"] == []

    assert client.post(
        f"/api/v1/incidents/{incident_id}/verify-location",
        json={"verified": True},
        headers=write_headers,
    ).status_code == 400
    assert client.post(
        "/api/v1/incidents",
        json={"user_name": "TEST", "description": "missing longitude", "latitude": 19},
        headers=write_headers,
    ).status_code == 400
    assert client.post(
        "/api/v1/incidents",
        json={"user_name": "TEST", "description": "invalid latitude", "latitude": 91, "longitude": 72},
        headers=write_headers,
    ).status_code == 400
    assert client.post(
        "/api/v1/incidents",
        json={"user_name": "TEST", "description": "boolean coordinate", "latitude": True, "longitude": 72},
        headers=write_headers,
    ).status_code == 400
    assert client.post(
        "/api/v1/incidents",
        json={"user_name": "TEST", "description": "mislabelled source", "latitude": 19, "longitude": 72, "location_source": "not_captured"},
        headers=write_headers,
    ).status_code == 400
    gps_created = client.post(
        "/api/v1/incidents",
        json={
            "user_name": "TEST GPS REPORTER",
            "description": "TEST ONLY GPS incident",
            "latitude": 19.076,
            "longitude": 72.8777,
            "gps_accuracy": 8.5,
            "location_source": "browser_gps",
        },
        headers=write_headers,
    )
    assert gps_created.status_code == 201
    gps_passport = client.get(
        f"/api/v1/incidents/{gps_created.get_json()['incident_id']}/passport"
    ).get_json()
    assert gps_passport["location"]["source"] == "browser_gps"
    assert gps_passport["location"]["gps_accuracy"] == 8.5
    simulated_created = client.post(
        "/api/v1/incidents",
        json={
            "user_name": "TEST SIMULATOR",
            "description": "TEST ONLY simulated event",
            "latitude": None,
            "longitude": None,
            "location_source": "simulated",
        },
        headers=write_headers,
    )
    assert simulated_created.status_code == 201
    simulated_passport = client.get(
        f"/api/v1/incidents/{simulated_created.get_json()['incident_id']}/passport"
    ).get_json()
    assert simulated_passport["location"]["source"] == "simulated"
    assert client.patch(
        f"/api/v1/incidents/{incident_id}/location",
        json={"latitude": 19, "longitude": 72, "location_source": "manual_coordinates"},
    ).status_code == 403
    assert client.patch(
        f"/api/v1/incidents/{incident_id}/location",
        json={"latitude": 19, "longitude": 72, "location_source": "manual_coordinates", "gps_accuracy": 5},
        headers=write_headers,
    ).status_code == 400
    assert client.patch(
        f"/api/v1/incidents/{incident_id}/location",
        json={"latitude": 19},
        headers=write_headers,
    ).status_code == 400
    saved = client.patch(
        f"/api/v1/incidents/{incident_id}/location",
        json={
            "latitude": 19.076,
            "longitude": 72.8777,
            "location_source": "manual_coordinates",
            "road_name": "TEST ROAD",
            "landmark": "TEST LANDMARK",
        },
        headers=write_headers,
    )
    assert saved.status_code == 200
    passport = client.get(f"/api/v1/incidents/{incident_id}/passport").get_json()
    assert passport["location"]["source"] == "manual_coordinates"
    assert passport["location"]["gps_accuracy"] is None
    assert len(passport["location_history"]) == 1
    assert passport["location_history"][0]["recorded_by"] == operator_id

    assert client.post(
        f"/api/v1/incidents/{incident_id}/verify-location",
        json={"verification_status": "Requires Correction"},
        headers=write_headers,
    ).status_code == 400
    decision = client.post(
        f"/api/v1/incidents/{incident_id}/verify-location",
        json={"verification_status": "Verified"},
        headers=write_headers,
    )
    assert decision.status_code == 200
    passport = decision.get_json()["passport"]
    assert passport["location"]["verification_status"] == "Verified"
    assert passport["location"]["verified"] is True
    assert passport["verification_history"][0]["verifier_id"] == operator_id
    assert passport["verification_history"][0]["verifier_name"] == "Test Operator"
    assert passport["updated_at"] >= passport["created_at"]

    corrected = client.patch(
        f"/api/v1/incidents/{incident_id}/location",
        json={
            "latitude": 19.077,
            "longitude": 72.878,
            "location_source": "manual_map",
            "gps_accuracy": None,
            "landmark": "Corrected test landmark",
        },
        headers=write_headers,
    )
    assert corrected.status_code == 200
    passport = client.get(f"/api/v1/incidents/{incident_id}/passport").get_json()
    assert passport["location"]["verification_status"] == "Pending Verification"
    assert passport["location"]["verified"] is False
    assert len(passport["location_history"]) == 2
    assert passport["verification_history"][0]["notes"] == "Location information changed; verification is required again."
    assert client.post(
        f"/api/v1/incidents/{incident_id}/verify-location",
        json={"verification_status": "Verified"},
        headers=write_headers,
    ).status_code == 200
    rejected = client.post(
        f"/api/v1/incidents/{incident_id}/verify-location",
        json={"verification_status": "Rejected", "notes": "TEST ONLY: location needs review"},
        headers=write_headers,
    )
    assert rejected.status_code == 200
    assert rejected.get_json()["passport"]["location"]["verification_status"] == "Rejected"
    assert client.post(
        f"/api/v1/incidents/{incident_id}/verify-location",
        json={"verification_status": "Verified"},
        headers=write_headers,
    ).status_code == 409
    assert client.post(
        f"/api/v1/incidents/{incident_id}/verify-location",
        json={"verified": False},
        headers=write_headers,
    ).status_code == 200

    cleared = client.patch(
        f"/api/v1/incidents/{incident_id}/location",
        json={"latitude": None, "longitude": None, "gps_accuracy": None, "location_source": "cleared"},
        headers=write_headers,
    )
    assert cleared.status_code == 200
    assert client.post(
        f"/api/v1/incidents/{incident_id}/verify-location",
        json={"verified": True},
        headers=write_headers,
    ).status_code == 400
    assert client.patch(
        f"/api/v1/incidents/{incident_id}/location",
        json={"unknown_field": "ignored"},
        headers=write_headers,
    ).status_code == 400
    assert client.patch(
        f"/api/v1/incidents/{incident_id}",
        json={"road_name": "bypass history"},
        headers=write_headers,
    ).status_code == 400

    with SessionLocal.begin() as db:
        analyst_role = db.scalar(select(Role).where(Role.name == "analyst"))
        analyst = User(
            email="analyst@example.test",
            display_name="Test Analyst",
            password_hash=create_password_hash("test-analyst-password-2026"),
        )
        db.add(analyst)
        db.flush()
        db.add(UserRole(user_id=analyst.id, role_id=analyst_role.id))
        analyst_id = analyst.id
    analyst_client = app.test_client()
    csrf = analyst_client.get("/api/v1/auth/csrf").get_json()["csrf_token"]
    login = analyst_client.post(
        "/api/v1/auth/login",
        json={"email": "analyst@example.test", "password": "test-analyst-password-2026"},
        headers={"X-CSRF-Token": csrf},
    )
    assert login.status_code == 200
    analyst_headers = {"X-CSRF-Token": login.get_json()["csrf_token"]}
    assert analyst_client.get(f"/api/v1/incidents/{incident_id}/passport").status_code == 403
    assert analyst_client.patch(
        f"/api/v1/incidents/{incident_id}/location",
        json={"latitude": 19, "longitude": 72, "location_source": "manual_coordinates"},
        headers=analyst_headers,
    ).status_code == 403
    assert analyst_client.post(
        f"/api/v1/incidents/{incident_id}/verify-location",
        json={"verification_status": "Verified"},
        headers=analyst_headers,
    ).status_code == 403

    with SessionLocal() as db:
        incident = db.get(Incident, incident_id)
        assert incident.location_verified is False
        assert incident.latitude is None and incident.longitude is None
        assert db.scalar(select(IncidentLocation).where(IncidentLocation.incident_id == incident_id)) is not None
        verification_rows = db.scalars(
            select(IncidentVerification).where(IncidentVerification.incident_id == incident_id)
        ).all()
        assert len(verification_rows) >= 6
        assert any(row.verifier_id == operator_id and row.verification_status == "Rejected" for row in verification_rows)
        assert db.scalar(
            select(AuditLog).where(
                AuditLog.action == "incident_location_verification_changed",
                AuditLog.entity_id == str(incident_id),
            )
        ) is not None
    engine.dispose()
    """
)


def test_rescue_passport_location_history_and_verification_isolated(tmp_path):
    env = os.environ.copy()
    env["ROADRESQ_DB_PATH"] = str(tmp_path / "passport-test.db")
    env.pop("ROADRESQ_DATABASE_URL", None)
    env["FLASK_SECRET_KEY"] = "isolated-passport-test-key"
    env["ROADRESQ_AUTO_MIGRATE"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    result = subprocess.run(
        [sys.executable, "-B", "-c", PASSPORT_CHECK],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
