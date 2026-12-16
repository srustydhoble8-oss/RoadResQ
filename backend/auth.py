import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import Blueprint, g, jsonify, request, session
from sqlalchemy import select
from werkzeug.security import check_password_hash, generate_password_hash

from backend.models import AuditLog, AuthenticationSession, Role, User, UserRole
from backend.rate_limit import limiter
from backend.orm import SessionLocal


auth_blueprint = Blueprint("auth", __name__, url_prefix="/api/v1/auth")
SESSION_COOKIE_KEY = "roadresq_session_token"
CSRF_SESSION_KEY = "roadresq_csrf_token"
SESSION_DURATION = timedelta(hours=8)
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

ROLE_RULES = {
    "auth.logout": {"administrator","dispatcher","responder","hospital_partner","ambulance_partner","analyst"},
    "admin_accounts.account_roles": {"administrator"},
    "admin_accounts.create_account": {"administrator"},
    "admin_accounts.create_partner_resource_link": {"administrator"},
    "dashboard": {"administrator", "dispatcher", "responder"},
    "v1_incidents": {"administrator", "dispatcher", "responder"},
    "create_incident": {"administrator", "dispatcher", "responder"},
    "incident_detail": {"administrator", "dispatcher", "responder", "hospital_partner", "ambulance_partner"},
    "update_incident": {"administrator", "dispatcher", "responder"},
    "passport": {"administrator", "dispatcher", "responder", "hospital_partner", "ambulance_partner"},
    "location": {"administrator", "dispatcher", "responder"},
    "verify_location": {"administrator", "dispatcher", "responder"},
    "timeline": {"administrator", "dispatcher", "responder", "hospital_partner", "ambulance_partner"},
    "status": {"administrator", "dispatcher", "responder"},
    "nearby_hospitals": {"administrator", "dispatcher", "responder"},
    "hospital_matches": {"administrator", "dispatcher", "responder"},
    "dispatch": {"administrator", "dispatcher"},
    "select_hospital": {"administrator", "dispatcher", "responder"},
    "assign_ambulance": {"administrator", "dispatcher"},
    "nearby_ambulances": {"administrator", "dispatcher"},
    "ambulance_status": {"administrator", "dispatcher", "ambulance_partner"},
    "get_ambulance_location": {"administrator", "dispatcher", "ambulance_partner"},
    "get_ambulance_tracking": {"administrator", "dispatcher", "ambulance_partner"},
    "prepare_notification": {"administrator", "dispatcher"},
    "simulated_acknowledgement": {"administrator", "hospital_partner"},
    "hospital_ack": {"administrator", "hospital_partner"},
    "resolve": {"administrator", "dispatcher"},
    "hospitals": {"administrator", "dispatcher", "responder", "analyst"},
    "verify_hospital": {"administrator"},
    "ambulances": {"administrator", "dispatcher"},
    "simulate": {"administrator", "responder"},
    "register_device": {"administrator"},
    "register_partner_ambulance": {"administrator"},
    "devices": {"administrator", "responder"},
    "telemetry": {"administrator", "responder"},
    "analytics": {"administrator", "analyst"},
    "analytics_report": {"administrator", "analyst"},
    "device_telemetry_history": {"administrator", "responder", "analyst"},
    "ambulance_location": {"administrator", "dispatcher"},
    "partner_ambulance_location": set(),
    "partner_ambulance_availability": set(),
    "hospital_partner_dashboard": {"hospital_partner"},
    "hospital_partner_ack": {"hospital_partner"},
    "hospital_partner_decline": {"hospital_partner"},
    "hospital_partner_readiness": {"hospital_partner"},
    "ambulance_partner_dashboard": {"ambulance_partner"},
    "ambulance_partner_location": {"ambulance_partner"},
    "ambulance_partner_availability": {"ambulance_partner"},
    "ambulance_partner_status": {"ambulance_partner"},
    "ambulance_partner_accept_assignment": {"ambulance_partner"},
    "ambulance_partner_reject_assignment": {"ambulance_partner"},
}


def _token_hash(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _csrf_matches(expected_hash):
    supplied = request.headers.get("X-CSRF-Token", "")
    return bool(supplied) and hmac.compare_digest(_token_hash(supplied), expected_hash)


def _anonymous_csrf_matches():
    expected = session.get(CSRF_SESSION_KEY, "")
    supplied = request.headers.get("X-CSRF-Token", "")
    return bool(expected and supplied) and hmac.compare_digest(expected, supplied)


def _load_auth_context():
    raw_token = session.get(SESSION_COOKIE_KEY)
    if not raw_token:
        return None

    with SessionLocal() as db:
        auth_session = db.scalar(
            select(AuthenticationSession).where(
                AuthenticationSession.token_hash == _token_hash(raw_token),
                AuthenticationSession.revoked_at.is_(None),
            )
        )
        if auth_session is None:
            return None

        expires_at = auth_session.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            auth_session.revoked_at = datetime.now(timezone.utc)
            db.commit()
            return None

        user = db.get(User, auth_session.user_id)
        if user is None or not user.is_active:
            return None
        roles = db.scalars(
            select(Role.name)
            .join(UserRole, UserRole.role_id == Role.id)
            .where(UserRole.user_id == user.id)
        ).all()
        return {
            "id": user.id,
            "email": user.email,
            "display_name": user.display_name,
            "roles": set(roles),
            "csrf_hash": auth_session.csrf_token_hash,
        }


def install_auth(app):
    app.register_blueprint(auth_blueprint)

    @app.before_request
    def require_authenticated_api():
        if request.endpoint in {"auth.csrf_token", "auth.login", "auth.current_session", "openapi_document", "health"}:
            return None
        if request.endpoint in {"partner_ambulance_location", "partner_ambulance_availability"}:
            if not request.path.startswith("/api/partners/ambulances/"):
                return jsonify(error="Authentication required"), 401
            return None
        if request.endpoint == "telemetry":
            identity = _load_auth_context()
            if identity is not None:
                g.current_user = identity
                if not identity["roles"].intersection({"administrator", "responder"}):
                    return jsonify(error="Your account is not authorized for this operation"), 403
                if request.method not in SAFE_METHODS and not _csrf_matches(identity["csrf_hash"]):
                    return jsonify(error="Valid X-CSRF-Token header required"), 403
            return None
        if request.endpoint in {"register_partner_ambulance"}:
            identity = _load_auth_context()
            if identity is None:
                session.clear()
                return jsonify(error="Authentication required"), 401
            g.current_user = identity
            if not identity["roles"].intersection({"administrator"}):
                return jsonify(error="Your account is not authorized for this operation"), 403
            if request.method not in SAFE_METHODS and not _csrf_matches(identity["csrf_hash"]):
                return jsonify(error="Valid X-CSRF-Token header required"), 403
            return None
        if not request.path.startswith("/api/"):
            return None

        identity = _load_auth_context()
        if identity is None:
            session.clear()
            return jsonify(error="Authentication required"), 401

        g.current_user = identity
        allowed_roles = ROLE_RULES.get(request.endpoint)
        if allowed_roles is None:
            return jsonify(error="This endpoint is not authorized"), 403
        if not allowed_roles or not identity["roles"].intersection(allowed_roles):
            return jsonify(error="Your account is not authorized for this operation"), 403

        if request.method not in SAFE_METHODS and not _csrf_matches(identity["csrf_hash"]):
            return jsonify(error="Valid X-CSRF-Token header required"), 403
        return None


def _user_summary(user, roles):
    return {
        "id": user.id,
        "email": user.email,
        "display_name": user.display_name,
        "roles": sorted(roles),
    }


@auth_blueprint.get("/csrf")
def csrf_token():
    token = session.get(CSRF_SESSION_KEY)
    if not token:
        token = secrets.token_urlsafe(32)
        session[CSRF_SESSION_KEY] = token
    return jsonify(csrf_token=token)


@auth_blueprint.post("/login")
@limiter.limit("5 per minute")
def login():
    if not _anonymous_csrf_matches():
        return jsonify(error="Valid X-CSRF-Token header required"), 403

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="A JSON object payload is required"), 400
    email = str(data.get("email", "")).strip().lower()
    password = data.get("password")
    if not email or not isinstance(password, str):
        return jsonify(error="Email and password are required"), 400

    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email))
        if user is None or not user.is_active or not check_password_hash(user.password_hash, password):
            return jsonify(error="Invalid email or password"), 401

        roles = db.scalars(
            select(Role.name)
            .join(UserRole, UserRole.role_id == Role.id)
            .where(UserRole.user_id == user.id)
        ).all()
        if not roles:
            return jsonify(error="This account has no assigned role"), 403

        raw_session_token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc)
        auth_session = AuthenticationSession(
            user_id=user.id,
            token_hash=_token_hash(raw_session_token),
            csrf_token_hash=_token_hash(csrf),
            created_at=now,
            last_seen_at=now,
            expires_at=now + SESSION_DURATION,
        )
        db.add(auth_session)
        db.add(AuditLog(actor_id=user.id, action="login", entity_type="authentication_session"))
        db.commit()
        result = _user_summary(user, roles)

    session.clear()
    session.permanent = True
    session[SESSION_COOKIE_KEY] = raw_session_token
    session[CSRF_SESSION_KEY] = csrf
    return jsonify(user=result, csrf_token=csrf)


@auth_blueprint.get("/session")
def current_session():
    user = getattr(g, "current_user", None) or _load_auth_context()
    if user is None:
        return jsonify(user=None)
    return jsonify(
        user={
            "id": user["id"],
            "email": user["email"],
            "display_name": user["display_name"],
            "roles": sorted(user["roles"]),
        }
    )


@auth_blueprint.post("/logout")
def logout():
    raw_token = session.get(SESSION_COOKIE_KEY)
    if raw_token:
        with SessionLocal() as db:
            auth_session = db.scalar(
                select(AuthenticationSession).where(
                    AuthenticationSession.token_hash == _token_hash(raw_token),
                    AuthenticationSession.revoked_at.is_(None),
                )
            )
            if auth_session is not None:
                auth_session.revoked_at = datetime.now(timezone.utc)
                db.add(AuditLog(actor_id=auth_session.user_id, action="logout", entity_type="authentication_session"))
                db.commit()
    session.clear()
    return jsonify(message="Signed out")


def create_password_hash(password):
    if not isinstance(password, str) or len(password) < 12:
        raise ValueError("Password must contain at least 12 characters.")
    if len(password) > 128:
        raise ValueError("Password must contain no more than 128 characters.")
    character_classes = (
        bool(re.search(r"[a-z]", password)),
        bool(re.search(r"[A-Z]", password)),
        bool(re.search(r"[0-9]", password)),
        bool(re.search(r"[^A-Za-z0-9]", password)),
    )
    if sum(character_classes) < 3:
        raise ValueError("Password must include at least three of: lowercase, uppercase, number, or symbol.")
    return generate_password_hash(password, method="scrypt")
