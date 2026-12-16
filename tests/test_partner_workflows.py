import os
import subprocess
import sys
import textwrap
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


PARTNER_CHECK = textwrap.dedent(
    """
    from backend.app import app
    from backend.create_admin import create_administrator
    from backend.models import Hospital, Ambulance, AmbulanceAssignment, Incident, Organization, OrganizationMember, OrganizationResourceLink, Role, User, UserRole
    from backend.orm import SessionLocal
    from backend.auth import create_password_hash

    app.config.update(TESTING=True)
    admin_id = create_administrator("admin-partner@example.test", "TEST ADMIN", "partner-admin-password-2026")
    with SessionLocal.begin() as db:
        hospital_role = db.scalar(__import__("sqlalchemy").select(Role).where(Role.name == "hospital_partner"))
        ambulance_role = db.scalar(__import__("sqlalchemy").select(Role).where(Role.name == "ambulance_partner"))
        hospital_partner = User(email="hospital-partner@example.test", display_name="TEST HOSPITAL", password_hash=create_password_hash("hospital-partner-password-2026"))
        ambulance_partner = User(email="ambulance-partner@example.test", display_name="TEST AMBULANCE", password_hash=create_password_hash("ambulance-partner-password-2026"))
        db.add_all([hospital_partner, ambulance_partner])
        db.flush()
        db.add_all([UserRole(user_id=hospital_partner.id, role_id=hospital_role.id), UserRole(user_id=ambulance_partner.id, role_id=ambulance_role.id)])
        hospital = Hospital(name="TEST Partner Hospital", distance_km=1, eta_mins=2, capability="Unknown", availability="Unknown", last_updated="2026-12-16", latitude=21.1, longitude=79.1, source="TEST ONLY", is_demo=False)
        ambulance = Ambulance(code="PARTNER-AMB-1", type="Test", location="Test", latitude=21.1, longitude=79.1, eta_to_scene=5, status="Available", availability_status="Available", provider="TEST ONLY", partner_id="PARTNER-1", connection_status="Connected")
        other_ambulance = Ambulance(code="PARTNER-AMB-2", type="Test", location="Test", latitude=21.2, longitude=79.2, eta_to_scene=5, status="Available", availability_status="Available", provider="TEST ONLY", partner_id="PARTNER-2", connection_status="Connected")
        incident = Incident(user_name="TEST", description="partner workflow test", road_name="TEST ROAD", direction="Unknown", carriageway="Unknown", landmark="Test", latitude=21.1, longitude=79.1, status="Pending Verification", source="TEST ONLY")
        accept_incident = Incident(user_name="TEST", description="assignment acceptance test", road_name="TEST ROAD", direction="Unknown", carriageway="Unknown", landmark="Test", latitude=21.1, longitude=79.1, status="Response Assigned", assigned_ambulance_id=None, source="TEST ONLY")
        reject_incident = Incident(user_name="TEST", description="assignment rejection test", road_name="TEST ROAD", direction="Unknown", carriageway="Unknown", landmark="Test", latitude=21.1, longitude=79.1, status="Response Assigned", assigned_ambulance_id=None, source="TEST ONLY")
        db.add_all([hospital, ambulance, other_ambulance, incident, accept_incident, reject_incident])
        db.flush()
        hospital_org = Organization(name="TEST Hospital Org", organization_type="hospital", status="Approved")
        ambulance_org = Organization(name="TEST Ambulance Org", organization_type="ambulance", status="Approved")
        db.add_all([hospital_org, ambulance_org])
        db.flush()
        db.add_all([
            OrganizationMember(organization_id=hospital_org.id, user_id=hospital_partner.id, member_role="hospital_partner"),
            OrganizationMember(organization_id=ambulance_org.id, user_id=ambulance_partner.id, member_role="ambulance_partner"),
            OrganizationResourceLink(organization_id=hospital_org.id, resource_type="hospital", resource_id=hospital.id),
            OrganizationResourceLink(organization_id=ambulance_org.id, resource_type="ambulance", resource_id=ambulance.id),
        ])
        accept_incident.assigned_ambulance_id = ambulance.id
        ambulance.status = "Assigned"
        ambulance.availability_status = "Unavailable"
        db.add(AmbulanceAssignment(incident_id=accept_incident.id, ambulance_id=ambulance.id, status="Assigned", reason="TEST assignment"))
        db.commit()
        ids = (hospital.id, ambulance.id, other_ambulance.id, incident.id, accept_incident.id, reject_incident.id)

    client = app.test_client()
    csrf = client.get("/api/v1/auth/csrf").get_json()["csrf_token"]
    login = client.post("/api/v1/auth/login", json={"email":"hospital-partner@example.test","password":"hospital-partner-password-2026"}, headers={"X-CSRF-Token":csrf})
    assert login.status_code == 200
    csrf = login.get_json()["csrf_token"]
    assert client.get("/api/v1/partners/hospital/dashboard").status_code == 200
    assert client.patch("/api/v1/incidents/999999/status", json={"status":"Resolved"}, headers={"X-CSRF-Token":csrf}).status_code == 403
    client.post("/api/v1/auth/logout", headers={"X-CSRF-Token":csrf})

    ambulance_client = app.test_client()
    csrf = ambulance_client.get("/api/v1/auth/csrf").get_json()["csrf_token"]
    login = ambulance_client.post("/api/v1/auth/login", json={"email":"ambulance-partner@example.test","password":"ambulance-partner-password-2026"}, headers={"X-CSRF-Token":csrf})
    assert login.status_code == 200
    csrf = login.get_json()["csrf_token"]
    assert ambulance_client.get("/api/v1/partners/ambulance/dashboard").status_code == 200
    own, other = ids[1], ids[2]
    assert ambulance_client.post(f"/api/v1/partners/ambulance/{own}/location", json={"latitude":21.11,"longitude":79.11}, headers={"X-CSRF-Token":csrf}).status_code == 200
    assert ambulance_client.post(f"/api/v1/partners/ambulance/{other}/location", json={"latitude":21.11,"longitude":79.11}, headers={"X-CSRF-Token":csrf}).status_code == 403
    assert ambulance_client.patch(f"/api/v1/partners/ambulance/{own}/availability", json={"availability_status":"Available"}, headers={"X-CSRF-Token":csrf}).status_code == 200
    assert ambulance_client.patch(f"/api/v1/partners/ambulance/{own}/status", json={"status":"En Route"}, headers={"X-CSRF-Token":csrf}).status_code == 200
    accept_id = ids[4]
    reject_id = ids[5]
    assert ambulance_client.post(f"/api/v1/partners/ambulance/{own}/assignments/{accept_id}/accept", json={}, headers={"X-CSRF-Token":csrf}).status_code == 200
    with SessionLocal.begin() as db:
        reject_incident = db.get(Incident, reject_id)
        reject_incident.assigned_ambulance_id = own
        db.add(AmbulanceAssignment(incident_id=reject_id, ambulance_id=own, status="Assigned", reason="TEST rejection assignment"))
    assert ambulance_client.post(
        f"/api/v1/partners/ambulance/{own}/assignments/{reject_id}/reject",
        json={"reason":"Vehicle unavailable"},
        headers={"X-CSRF-Token":csrf},
    ).status_code == 200
    """
)


def test_partner_workspaces_and_resource_ownership(tmp_path):
    env = os.environ.copy()
    env["ROADRESQ_DB_PATH"] = str(tmp_path / "partner-test.db")
    env.pop("ROADRESQ_DATABASE_URL", None)
    env["FLASK_SECRET_KEY"] = "isolated-partner-test-key"
    env["ROADRESQ_AUTO_MIGRATE"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    result = subprocess.run(
        [sys.executable, "-B", "-c", PARTNER_CHECK],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
