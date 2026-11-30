"""Test scenarios: off by default; on, each run logs the tester in on its own data.

The identity provider is replaced by a fake, so no Supabase is needed. All data is synthetic.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import auth
from app.audit import AuditEvent
from app.config import get_settings
from app.main import app
from app.modules.identity_access import service as identity
from app.modules.identity_access.models import User
from app.modules.identity_access.service import CurrentUser, Role
from app.modules.pathways import service as pathways
from app.modules.patients import service as patients
from app.modules.questionnaires import service as questionnaires
from app.modules.scenarios import service
from app.modules.scheduling import service as scheduling
from app.modules.scheduling.service import AppointmentStatus
from scripts.seed_demo import remove_demo_data

SCENARIO_ROLES = {
    "reception_day": "secretary",
    "booking": "secretary",
    "care_pathway": "coordinator",
    "practitioner_day": "professional",
    "patient_portal": "patient",
}
# Mid-afternoon in Paris: "earlier today" and "later today" both exist.
AFTERNOON = datetime(2026, 11, 30, 14, 5, tzinfo=UTC)


class _Afternoon(datetime):
    @classmethod
    def now(cls, tz=None):
        return AFTERNOON.astimezone(tz) if tz else AFTERNOON.replace(tzinfo=None)


@pytest.fixture
def client(db: Session) -> TestClient:
    return TestClient(app)


@pytest.fixture
def scenarios_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "quick_login_password", "synthetic-demo-password")
    monkeypatch.setattr(auth, "create_account", lambda email, password: str(uuid.uuid4()))
    monkeypatch.setattr(auth, "sign_in", lambda email, password: f"token:{email}")
    for module in (service, scheduling):
        monkeypatch.setattr(module, "datetime", _Afternoon)


def start(client: TestClient, db: Session, key: str) -> tuple[dict, CurrentUser]:
    """Start a scenario; return the run and the account the tester is logged in as."""
    run = client.post(f"/api/v1/scenarios/{key}/runs").json()
    email = run["access_token"].removeprefix("token:")
    tester = db.scalar(select(User).where(User.email == email))
    return run, CurrentUser(id=tester.id, role=tester.role)


def todays_statuses(db: Session) -> list[AppointmentStatus]:
    day = AFTERNOON.replace(hour=0, minute=0)
    return [a.status for a in scheduling.list_between(db, day, day + timedelta(days=1))]


def test_scenarios_are_off_by_default(client):
    listed = client.get("/api/v1/scenarios")
    started = client.post("/api/v1/scenarios/reception_day/runs")

    assert listed.json() == []
    assert started.status_code == 403


def test_scenarios_are_listed_with_the_role_the_tester_gets(client, scenarios_on):
    body = client.get("/api/v1/scenarios").json()

    assert {s["key"]: s["role"] for s in body} == SCENARIO_ROLES


@pytest.mark.parametrize(("key", "role"), SCENARIO_ROLES.items())
def test_starting_a_scenario_logs_the_tester_in_with_its_role(db, client, scenarios_on, key, role):
    response = client.post(f"/api/v1/scenarios/{key}/runs")

    assert response.status_code == 201
    assert response.json()["role"] == role
    assert response.json()["access_token"].startswith(f"token:{role}.")


def test_an_unknown_scenario_is_refused(client, scenarios_on):
    response = client.post("/api/v1/scenarios/unknown/runs")

    assert response.status_code == 422


def test_two_runs_do_not_share_patients(db, client, scenarios_on):
    first, _ = start(client, db, "booking")
    second, _ = start(client, db, "booking")

    names = patients.get_names(db, set(db.scalars(select(scheduling.Appointment.patient_id))))

    assert first["code"] != second["code"]
    assert len(names) == 2
    assert {name.split()[-1] for name in names.values()} == {first["code"], second["code"]}


def test_reception_day_has_a_patient_waiting_and_others_still_expected(db, client, scenarios_on):
    start(client, db, "reception_day")

    statuses = todays_statuses(db)

    assert sorted(statuses) == ["arrived", "scheduled", "scheduled", "scheduled"]


def test_care_pathway_has_a_patient_to_take_on_and_a_flagged_need(db, client, scenarios_on):
    _, coordinator = start(client, db, "care_pathway")

    unassigned = patients.list_patients(db, coordinator, unassigned=True)
    needs = pathways.list_open_needs(db, coordinator)

    assert [p.first_name for p in unassigned] == ["Camille"]
    assert len(needs) == 1
    assert len(pathways.list_led_pathways(db, coordinator)) == 1


def test_practitioner_day_has_a_finished_session_and_a_patient_waiting(db, client, scenarios_on):
    _, practitioner = start(client, db, "practitioner_day")

    mine = scheduling.list_my_appointments(db, practitioner, None, None)

    assert sorted(todays_statuses(db)) == ["arrived", "done", "scheduled"]
    assert {a.professional_id for a in mine} == {practitioner.id}


def test_patient_portal_has_a_questionnaire_due_a_session_to_rate_and_a_message(
    db, client, scenarios_on
):
    _, patient = start(client, db, "patient_portal")

    due = questionnaires.list_due(db, patient)
    to_rate = questionnaires.list_sessions_to_rate(db, patient)
    messages = pathways.list_my_messages(db, patient)

    assert len(due) == 1
    assert len(to_rate) == 1
    assert len(messages) == 1


def test_demo_accounts_are_never_admins(db, scenarios_on):
    with pytest.raises(identity.ForbiddenError):
        identity.create_demo_account(db, "Alex Synthetic", Role.ADMIN)


def test_demo_accounts_are_refused_while_the_switch_is_off(db):
    with pytest.raises(identity.ForbiddenError):
        identity.create_demo_account(db, "Alex Synthetic", Role.SECRETARY)


def test_the_demo_cleanup_removes_a_run_and_its_patients(db, client, scenarios_on):
    start(client, db, "patient_portal")

    remove_demo_data(db)
    db.commit()

    assert db.scalar(select(User.id)) is None
    assert db.scalar(select(scheduling.Appointment.id)) is None
    assert patients.get_names(db, set(db.scalars(select(AuditEvent.patient_id)))) == {}
