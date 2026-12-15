import getpass
import re
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import func, select

from backend.auth import create_password_hash
from backend.models import AuditLog, Role, User, UserRole
from backend.orm import SessionLocal


ROOT = Path(__file__).resolve().parents[1]


def create_administrator(email, display_name, password):
    normalized_email = email.strip().lower()
    if len(normalized_email) > 320 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", normalized_email):
        raise ValueError("Enter a valid email address.")
    if not display_name.strip():
        raise ValueError("Display name is required.")
    if len(display_name.strip()) > 160:
        raise ValueError("Display name must be 160 characters or fewer.")
    password_hash = create_password_hash(password)

    with SessionLocal() as db:
        if db.scalar(select(User.id).where(func.lower(User.email) == normalized_email)) is not None:
            raise ValueError("An account already exists for that email.")
        admin_role = db.scalar(select(Role).where(Role.name == "administrator"))
        if admin_role is None:
            raise RuntimeError("The administrator role is missing; run the Alembic migration first.")
        user = User(
            email=normalized_email,
            display_name=display_name.strip(),
            password_hash=password_hash,
            is_active=True,
        )
        db.add(user)
        db.flush()
        db.add(UserRole(user_id=user.id, role_id=admin_role.id))
        db.add(
            AuditLog(
                action="account_created",
                entity_type="user",
                entity_id=str(user.id),
                details_json='{"provisioned_via":"cli","role":"administrator"}',
            )
        )
        db.commit()
        return user.id


def main():
    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    email = input("Administrator email: ")
    display_name = input("Administrator display name: ")
    password = getpass.getpass("Password (12+ characters, three character classes): ")
    confirmation = getpass.getpass("Confirm password: ")
    if password != confirmation:
        raise SystemExit("Passwords do not match.")
    try:
        user_id = create_administrator(email, display_name, password)
    except ValueError as error:
        raise SystemExit(str(error)) from error
    print(f"Administrator account created (user id {user_id}).")


if __name__ == "__main__":
    main()
