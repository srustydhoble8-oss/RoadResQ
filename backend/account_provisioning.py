import json
import re

from flask import Blueprint, g, jsonify, request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from backend.auth import create_password_hash
from backend.models import Ambulance, AuditLog, Hospital, Organization, OrganizationMember, OrganizationResourceLink, Role, User, UserRole
from backend.orm import SessionLocal


admin_blueprint = Blueprint("admin_accounts", __name__, url_prefix="/api/v1/admin")
EMAIL_PATTERN = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


@admin_blueprint.get("/account-roles")
def account_roles():
    with SessionLocal() as db:
        roles = db.scalars(select(Role).order_by(Role.name)).all()
    return jsonify(roles=[{"name": role.name, "description": role.description} for role in roles])


@admin_blueprint.post("/accounts")
def create_account():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="A JSON account payload is required"), 400

    display_name = data.get("display_name")
    email = data.get("email")
    password = data.get("password")
    role_name = data.get("role")
    if not isinstance(display_name, str) or not display_name.strip():
        return jsonify(error="Name is required"), 400
    display_name = display_name.strip()
    if len(display_name) > 160:
        return jsonify(error="Name must be 160 characters or fewer"), 400
    if not isinstance(email, str):
        return jsonify(error="A valid email address is required"), 400
    email = email.strip().lower()
    if len(email) > 320 or not EMAIL_PATTERN.fullmatch(email):
        return jsonify(error="A valid email address is required"), 400
    if not isinstance(role_name, str) or not role_name.strip():
        return jsonify(error="A role is required"), 400
    try:
        password_hash = create_password_hash(password)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400

    with SessionLocal() as db:
        role = db.scalar(select(Role).where(Role.name == role_name))
        if role is None:
            return jsonify(error="Select a valid account role"), 400
        if db.scalar(select(User.id).where(func.lower(User.email) == email)) is not None:
            return jsonify(error="An account already exists for that email"), 409

        try:
            user = User(
                email=email,
                display_name=display_name,
                password_hash=password_hash,
                is_active=True,
            )
            db.add(user)
            db.flush()
            db.add(UserRole(user_id=user.id, role_id=role.id, granted_by=g.current_user["id"]))
            db.add(
                AuditLog(
                    actor_id=g.current_user["id"],
                    action="account_created",
                    entity_type="user",
                    entity_id=str(user.id),
                    details_json=json.dumps({"email": email, "role": role.name}),
                )
            )
            db.commit()
        except IntegrityError:
            db.rollback()
            if db.scalar(select(User.id).where(func.lower(User.email) == email)) is not None:
                return jsonify(error="An account already exists for that email"), 409
            raise

        account = {
            "id": user.id,
            "display_name": user.display_name,
            "email": user.email,
            "role": role.name,
        }
    return jsonify(account=account, message="Account created successfully"), 201


@admin_blueprint.post("/partner-links")
def create_partner_resource_link():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="A JSON partner-link payload is required"), 400
    email = data.get("email")
    organization_name = data.get("organization_name")
    resource_type = data.get("resource_type")
    resource_id = data.get("resource_id")
    if not isinstance(email, str) or not isinstance(organization_name, str):
        return jsonify(error="Email and organization_name are required"), 400
    if resource_type not in {"hospital", "ambulance"}:
        return jsonify(error="resource_type must be hospital or ambulance"), 400
    if isinstance(resource_id, bool):
        return jsonify(error="resource_id must be a positive integer"), 400
    try:
        resource_id = int(resource_id)
    except (TypeError, ValueError):
        return jsonify(error="resource_id must be a positive integer"), 400
    if resource_id < 1:
        return jsonify(error="resource_id must be a positive integer"), 400

    with SessionLocal.begin() as db:
        user = db.scalar(select(User).where(func.lower(User.email) == email.strip().lower()))
        if user is None:
            return jsonify(error="Partner account not found"), 404
        role_name = f"{resource_type}_partner"
        role = db.scalar(select(Role).where(Role.name == role_name))
        if role is None:
            return jsonify(error="Partner role is unavailable"), 400
        if db.scalar(select(UserRole).where(UserRole.user_id == user.id, UserRole.role_id == role.id)) is None:
            db.add(UserRole(user_id=user.id, role_id=role.id, granted_by=g.current_user["id"]))
        resource = db.get(Hospital, resource_id) if resource_type == "hospital" else db.get(Ambulance, resource_id)
        if resource is None:
            return jsonify(error=f"{resource_type.title()} resource not found"), 404
        organization = db.scalar(
            select(Organization).where(
                func.lower(Organization.name) == organization_name.strip().lower(),
                Organization.organization_type == resource_type,
            )
        )
        if organization is None:
            organization = Organization(
                name=organization_name.strip(),
                organization_type=resource_type,
                status="Approved",
            )
            db.add(organization)
            db.flush()
        if db.scalar(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == organization.id,
                OrganizationMember.user_id == user.id,
            )
        ) is None:
            db.add(
                OrganizationMember(
                    organization_id=organization.id,
                    user_id=user.id,
                    member_role=role_name,
                )
            )
        existing_link = db.scalar(
            select(OrganizationResourceLink).where(
                OrganizationResourceLink.organization_id == organization.id,
                OrganizationResourceLink.resource_type == resource_type,
                OrganizationResourceLink.resource_id == resource_id,
            )
        )
        if existing_link is None:
            db.add(
                OrganizationResourceLink(
                    organization_id=organization.id,
                    resource_type=resource_type,
                    resource_id=resource_id,
                    is_primary=True,
                )
            )
        db.add(
            AuditLog(
                actor_id=g.current_user["id"],
                action="partner_resource_linked",
                entity_type="organization",
                entity_id=str(organization.id),
                details_json=json.dumps({"email": user.email, "resource_type": resource_type, "resource_id": resource_id}),
            )
        )
    return jsonify(message="Partner account linked to resource", organization_name=organization_name.strip(), resource_type=resource_type, resource_id=resource_id), 201
