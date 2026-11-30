"""Account rules: only admins create and list accounts.

The identity provider is replaced by a fake, so no Supabase is needed. All data is synthetic.
"""

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import auth
from app.audit import AuditEvent
from app.config import get_settings
from app.modules.identity_access.models import User
from app.modules.identity_access.service import Role

NEW_STAFF = {
    "email": "Morgan.Accueil@example.com",
    "full_name": "Morgan Accueil",
    "password": "synthetic-password-1",
    "role": "secretary",
}
NON_ADMIN_ROLES = [Role.PATIENT, Role.SECRETARY, Role.PROFESSIONAL, Role.COORDINATOR]


@pytest.fixture(autouse=True)
def fake_identity_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auth, "create_account", lambda email, password: str(uuid.uuid4()))


def add_user(db: Session, role: Role, email: str = "existing@example.com") -> User:
    user = User(auth_subject=str(uuid.uuid4()), email=email, full_name="Alex Synthetic", role=role)
    db.add(user)
    db.commit()
    return user


# --- create ---------------------------------------------------------------


def test_admin_creates_account_and_it_is_audited(db, client_as):
    response = client_as(Role.ADMIN).post("/api/v1/auth/users", json=NEW_STAFF)

    assert response.status_code == 201
    assert response.json()["email"] == "morgan.accueil@example.com"
    assert response.json()["role"] == "secretary"
    assert db.scalar(select(AuditEvent.action)) == "user.create"


@pytest.mark.parametrize("role", NON_ADMIN_ROLES)
def test_non_admin_cannot_create_accounts(db, client_as, role):
    response = client_as(role).post("/api/v1/auth/users", json=NEW_STAFF)

    assert response.status_code == 403
    assert db.scalar(select(User)) is None


def test_duplicate_email_is_refused_whatever_its_case(db, client_as):
    add_user(db, Role.SECRETARY, email="morgan.accueil@example.com")

    response = client_as(Role.ADMIN).post("/api/v1/auth/users", json=NEW_STAFF)

    assert response.status_code == 409


# --- list -----------------------------------------------------------------


def test_admin_lists_accounts(db, client_as):
    add_user(db, Role.PROFESSIONAL)

    body = client_as(Role.ADMIN).get("/api/v1/auth/users").json()

    assert [u["email"] for u in body] == ["existing@example.com"]


@pytest.mark.parametrize("role", NON_ADMIN_ROLES)
def test_non_admin_cannot_list_accounts(db, client_as, role):
    response = client_as(role).get("/api/v1/auth/users")

    assert response.status_code == 403


# --- care staff -----------------------------------------------------------


@pytest.mark.parametrize("role", [Role.COORDINATOR, Role.PROFESSIONAL, Role.SECRETARY, Role.ADMIN])
def test_care_staff_list_shows_practitioners_and_coordinators(db, client_as, role):
    add_user(db, Role.PROFESSIONAL, "pro@example.com")
    add_user(db, Role.COORDINATOR, "coord@example.com")
    add_user(db, Role.PATIENT, "patient@example.com")

    body = client_as(role).get("/api/v1/auth/care-staff").json()

    assert sorted(u["email"] for u in body) == ["coord@example.com", "pro@example.com"]


def test_care_staff_list_is_refused_to_patients(db, client_as):
    role = Role.PATIENT
    response = client_as(role).get("/api/v1/auth/care-staff")

    assert response.status_code == 403


def test_admin_reads_the_audit_trail_newest_first_and_it_is_audited(db, client_as):
    actor = add_user(db, Role.PROFESSIONAL, "pro@example.com")
    patient_id = uuid.uuid4()
    db.add(AuditEvent(actor_id=actor.id, action="patient.read", patient_id=patient_id))
    db.add(AuditEvent(actor_id=actor.id, action="message.read.denied", patient_id=uuid.uuid4()))
    db.commit()

    everything = client_as(Role.ADMIN).get("/api/v1/auth/audit-events").json()
    one_patient = client_as(Role.ADMIN).get(
        "/api/v1/auth/audit-events", params={"patient_id": str(patient_id)}
    )

    assert {e["action"] for e in everything} == {"patient.read", "message.read.denied"}
    assert everything[0]["actor_role"] == "professional"
    assert [e["action"] for e in one_patient.json()] == ["patient.read"]
    assert db.scalars(select(AuditEvent.action).where(AuditEvent.action == "audit.read")).all()


@pytest.mark.parametrize(
    "role", [Role.PATIENT, Role.PROFESSIONAL, Role.COORDINATOR, Role.SECRETARY]
)
def test_only_admins_read_the_audit_trail_and_attempts_are_audited(db, client_as, role):
    response = client_as(role).get("/api/v1/auth/audit-events")

    assert response.status_code == 403
    assert db.scalar(select(AuditEvent.action)) == "audit.read.denied"


# --- quick login ------------------------------------------------------------

DEMO_PASSWORD = "synthetic-demo-password"


def turn_quick_login_on(monkeypatch: pytest.MonkeyPatch, emails: list[str]) -> None:
    monkeypatch.setattr(get_settings(), "quick_login_emails", emails)
    monkeypatch.setattr(get_settings(), "quick_login_password", DEMO_PASSWORD)
    monkeypatch.setattr(auth, "sign_in", lambda email, password: f"token:{email}:{password}")


def test_quick_login_lists_only_the_configured_accounts_without_emails(db, client_as, monkeypatch):
    add_user(db, Role.COORDINATOR, "coord@example.com")
    add_user(db, Role.ADMIN, "admin@example.com")
    turn_quick_login_on(monkeypatch, ["Coord@example.com"])

    body = client_as(Role.PATIENT).get("/api/v1/auth/quick-login/accounts").json()

    assert [(a["full_name"], a["role"]) for a in body] == [("Alex Synthetic", "coordinator")]
    assert "email" not in body[0]


def test_quick_login_signs_in_as_a_configured_account(db, client_as, monkeypatch):
    user = add_user(db, Role.SECRETARY, "accueil@example.com")
    turn_quick_login_on(monkeypatch, ["accueil@example.com"])

    response = client_as(Role.PATIENT).post(
        "/api/v1/auth/quick-login", json={"user_id": str(user.id)}
    )

    assert response.status_code == 200
    assert response.json()["access_token"] == f"token:accueil@example.com:{DEMO_PASSWORD}"


def test_quick_login_is_refused_for_an_account_that_is_not_configured(db, client_as, monkeypatch):
    admin = add_user(db, Role.ADMIN, "admin@example.com")
    turn_quick_login_on(monkeypatch, ["accueil@example.com"])

    response = client_as(Role.PATIENT).post(
        "/api/v1/auth/quick-login", json={"user_id": str(admin.id)}
    )

    assert response.status_code == 403


def test_quick_login_is_off_by_default(db, client_as):
    user = add_user(db, Role.SECRETARY, "accueil@example.com")

    accounts = client_as(Role.PATIENT).get("/api/v1/auth/quick-login/accounts")
    response = client_as(Role.PATIENT).post(
        "/api/v1/auth/quick-login", json={"user_id": str(user.id)}
    )

    assert accounts.json() == []
    assert response.status_code == 403


def test_quick_login_stays_off_when_only_the_accounts_are_configured(db, client_as, monkeypatch):
    user = add_user(db, Role.SECRETARY, "accueil@example.com")
    monkeypatch.setattr(get_settings(), "quick_login_emails", ["accueil@example.com"])

    response = client_as(Role.PATIENT).post(
        "/api/v1/auth/quick-login", json={"user_id": str(user.id)}
    )

    assert response.status_code == 403


def test_a_six_character_password_is_accepted(db, client_as):
    response = client_as(Role.ADMIN).post(
        "/api/v1/auth/users", json={**NEW_STAFF, "password": "123456"}
    )

    assert response.status_code == 201


def test_a_password_under_six_characters_is_refused(db, client_as):
    response = client_as(Role.ADMIN).post(
        "/api/v1/auth/users", json={**NEW_STAFF, "password": "12345"}
    )

    assert response.status_code == 422
    assert db.scalar(select(User)) is None
