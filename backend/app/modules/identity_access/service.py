"""Public API of identity_access. Other modules use `CurrentUser`, `Role` and `get_current_user`."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, auth
from app.config import get_settings
from app.db import get_db
from app.errors import ConflictError, ForbiddenError, UnauthorizedError
from app.modules.identity_access.models import Role, User
from app.modules.identity_access.schemas import (
    AuditEventOut,
    QuickLoginAccount,
    UserCreate,
    UserOut,
)

__all__ = [
    "DEMO_EMAIL_DOMAIN",
    "CurrentUser",
    "Role",
    "UserOut",
    "create_demo_account",
    "create_user",
    "get_current_user",
    "get_role",
    "get_users",
    "list_ids_with_role",
    "list_care_staff",
    "list_quick_login_accounts",
    "list_users",
    "login",
    "quick_login",
]

_bearer = HTTPBearer(auto_error=False)
# Reserved by the internet standards never to exist: no email can reach a real person. The
# demo data script recognises and removes demo rows by this ending.
DEMO_EMAIL_DOMAIN = "demo.rafael.invalid"


@dataclass(frozen=True)
class CurrentUser:
    id: uuid.UUID
    role: Role


def login(email: str, password: str) -> str:
    return auth.sign_in(email, password)


def list_quick_login_accounts(db: Session) -> list[QuickLoginAccount]:
    """The accounts the login page offers to sign in as without typing; none when it is off.

    Public on purpose: it is read before anyone is logged in, so it gives names and roles only.
    """
    emails = _quick_login_emails()
    if not emails:
        return []
    users = db.scalars(select(User).where(User.email.in_(emails)).order_by(User.full_name))
    return [QuickLoginAccount.model_validate(u) for u in users]


def quick_login(db: Session, user_id: uuid.UUID) -> str:
    """Sign in as one of the configured demo accounts with the shared demo password.

    Only the accounts named in the settings can be entered this way; every other account
    still needs its own password.
    """
    user = db.get(User, user_id)
    if user is None or user.email not in _quick_login_emails():
        raise ForbiddenError("Quick login is not available for this account")
    return auth.sign_in(user.email, get_settings().quick_login_password)


def create_demo_account(
    db: Session, full_name: str, role: Role, discipline: str | None = None
) -> UserOut:
    """A throwaway account for one test-scenario run, with the shared demo password.

    For the scenarios module. Refused unless the demo password is configured; admins are
    never created this way, since an admin could make accounts that outlive the demo.
    """
    password = get_settings().quick_login_password
    if not password or role == Role.ADMIN:
        raise ForbiddenError("Demo accounts are not available")
    email = f"{role.value}.{uuid.uuid4().hex[:12]}@{DEMO_EMAIL_DOMAIN}"
    account = User(
        auth_subject=auth.create_account(email, password),
        email=email,
        full_name=full_name,
        role=role,
        discipline=discipline,
    )
    db.add(account)
    db.flush()
    audit.record(db, account.id, "user.create", None)
    db.commit()
    return UserOut.model_validate(account)


def _quick_login_emails() -> set[str]:
    """Empty unless both the accounts and their shared password are configured."""
    settings = get_settings()
    if not settings.quick_login_password:
        return set()
    return {email.lower() for email in settings.quick_login_emails}


def get_user(db: Session, user_id: uuid.UUID) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise UnauthorizedError("Unknown user")
    return user


def create_user(db: Session, user: CurrentUser, data: UserCreate) -> UserOut:
    """Admins create every account, staff and patients alike, with an initial password."""
    if user.role != Role.ADMIN:
        raise ForbiddenError("Only admins can create accounts")
    email = data.email.lower()
    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise ConflictError("An account with this email already exists")

    subject = auth.create_account(email, data.password)
    account = User(
        auth_subject=subject,
        email=email,
        full_name=data.full_name,
        role=data.role,
        discipline=data.discipline,
    )
    db.add(account)
    db.flush()
    audit.record(db, user.id, "user.create", None)
    db.commit()
    return UserOut.model_validate(account)


def list_users(db: Session, user: CurrentUser) -> list[UserOut]:
    if user.role != Role.ADMIN:
        raise ForbiddenError("Only admins can list accounts")
    users = db.scalars(select(User).order_by(User.full_name))
    return [UserOut.model_validate(u) for u in users]


AUDIT_PAGE_SIZE = 200


def list_audit_events(
    db: Session,
    user: CurrentUser,
    patient_id: uuid.UUID | None = None,
    before: datetime | None = None,
) -> list[AuditEventOut]:
    """The audit trail for admins: newest first, a page at a time, optionally one patient's.

    Reading the trail is itself recorded, so who looked at it stays answerable.
    """
    if user.role != Role.ADMIN:
        audit.record(db, user.id, "audit.read.denied", patient_id)
        db.commit()
        raise ForbiddenError("Only admins can read the audit trail")
    events = audit.list_events(db, AUDIT_PAGE_SIZE, patient_id, before)
    actors = {
        u.id: u for u in db.scalars(select(User).where(User.id.in_({e.actor_id for e in events})))
    }
    audit.record(db, user.id, "audit.read", patient_id)
    db.commit()
    return [
        AuditEventOut(
            id=e.id,
            occurred_at=e.occurred_at
            if e.occurred_at.tzinfo
            else e.occurred_at.replace(tzinfo=UTC),
            actor_id=e.actor_id,
            actor_name=actors[e.actor_id].full_name if e.actor_id in actors else "",
            actor_role=actors[e.actor_id].role if e.actor_id in actors else None,
            action=e.action,
            patient_id=e.patient_id,
        )
        for e in events
    ]


def list_care_staff(db: Session, user: CurrentUser) -> list[UserOut]:
    """Practitioners and coordinators, to choose from when building a care team, sharing a
    patient's file with a colleague, or booking."""
    if user.role not in {Role.COORDINATOR, Role.PROFESSIONAL, Role.SECRETARY, Role.ADMIN}:
        raise ForbiddenError("You are not allowed to list staff")
    query = select(User).where(User.role.in_([Role.PROFESSIONAL, Role.COORDINATOR]))
    return [UserOut.model_validate(u) for u in db.scalars(query.order_by(User.full_name))]


def list_ids_with_role(db: Session, role: Role) -> list[uuid.UUID]:
    """For other modules: every account id with this role."""
    return list(db.scalars(select(User.id).where(User.role == role)))


def get_role(db: Session, user_id: uuid.UUID) -> Role | None:
    """The account's role, or None if there is no such account."""
    return db.scalar(select(User.role).where(User.id == user_id))


def get_users(db: Session, user_ids: list[uuid.UUID]) -> list[UserOut]:
    """Names and roles for a set of accounts, for other modules that display people."""
    users = db.scalars(select(User).where(User.id.in_(user_ids)).order_by(User.full_name))
    return [UserOut.model_validate(u) for u in users]


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> CurrentUser:
    """FastAPI dependency: the authenticated caller, or 401."""
    if credentials is None:
        raise UnauthorizedError("Missing bearer token")
    subject = auth.verify_token(credentials.credentials)
    user = db.scalar(select(User).where(User.auth_subject == subject))
    if user is None:
        raise UnauthorizedError("No account for this identity")
    return CurrentUser(id=user.id, role=user.role)
