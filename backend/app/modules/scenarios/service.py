"""Test scenarios: a tester picks one and is logged in on data made just for that run.

Each run creates its own accounts (reception, coordinator, practitioner, and a patient when
the scenario needs one) and its own synthetic patients, all carrying the run's code, so two
testers never work on the same rows. Everything is created through the other modules'
services, acting as the run's own accounts: the same rules, audit and notifications apply as
when people do it by hand.

Access policy: public, because it is used before anyone is logged in, and available only
while the demo password is configured (see `quick_login_password` in the settings). Off, it
lists nothing and starts nothing. Synthetic data only.
"""

import secrets
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import ConflictError, ForbiddenError
from app.modules.care_team import service as care_team
from app.modules.care_team.service import AssignmentCreate
from app.modules.identity_access import service as identity
from app.modules.identity_access.service import CurrentUser, Role, UserOut
from app.modules.pathways import service as pathways
from app.modules.pathways.service import (
    MessageCreate,
    MilestoneCreate,
    MilestoneKind,
    NeedCreate,
    PathwayOpen,
)
from app.modules.patients import service as patients
from app.modules.patients.service import PatientCreate
from app.modules.reception import service as reception
from app.modules.scenarios.schemas import ScenarioKey, ScenarioOut, ScenarioRun
from app.modules.scheduling import service as scheduling
from app.modules.scheduling.service import AppointmentCreate, AppointmentOut, AppointmentStatus

SESSION = timedelta(minutes=30)
QUARTER = timedelta(minutes=15)
BIRTH_DATE = date(1975, 3, 14)


@dataclass(frozen=True)
class _Cast:
    """The accounts of one run. `code` is in every name, so a tester recognises their data."""

    code: str
    secretary: UserOut
    coordinator: UserOut
    practitioner: UserOut


def list_scenarios() -> list[ScenarioOut]:
    if not _is_on():
        return []
    return [ScenarioOut(key=key, role=role) for key, (role, _) in _SCENARIOS.items()]


def start_scenario(db: Session, key: ScenarioKey) -> ScenarioRun:
    if not _is_on():
        raise ForbiddenError("Test scenarios are turned off")
    code = secrets.token_hex(3).upper()
    cast = _Cast(
        code=code,
        secretary=identity.create_demo_account(db, f"Accueil Démo {code}", Role.SECRETARY),
        coordinator=identity.create_demo_account(db, f"Coordination Démo {code}", Role.COORDINATOR),
        practitioner=identity.create_demo_account(
            db, f"Praticien Démo {code}", Role.PROFESSIONAL, "Sophrologie"
        ),
    )
    tester = _SCENARIOS[key][1](db, cast)
    token = identity.login(tester.email, get_settings().quick_login_password)
    return ScenarioRun(access_token=token, role=tester.role, code=code)


def _is_on() -> bool:
    return bool(get_settings().quick_login_password)


def _reception_day(db: Session, cast: _Cast) -> UserOut:
    """A morning at the desk: one patient to check in, one waiting, one late, one for later."""
    soon, waiting, late, later = (
        _add_patient(db, cast, name) for name in ("Camille", "Sacha", "Noa", "Alix")
    )
    _book(db, cast, soon, _today_in(minutes=15))
    arrived = _book(db, cast, waiting, _today_in(minutes=-30))
    _book(db, cast, late, _today_in(minutes=-75))
    _book(db, cast, later, _today_in(minutes=90))
    reception.change_status(db, _as(cast.secretary), arrived.id, AppointmentStatus.ARRIVED)
    return cast.secretary


def _booking(db: Session, cast: _Cast) -> UserOut:
    """One patient with an appointment tomorrow to move or cancel, one with nothing booked."""
    booked = _add_patient(db, cast, "Camille")
    _add_patient(db, cast, "Sacha")
    _book(db, cast, booked, _tomorrow_at(time(10, 0)))
    return cast.secretary


def _care_pathway(db: Session, cast: _Cast) -> UserOut:
    """A new patient nobody coordinates yet, and one already followed with a flagged need."""
    _add_patient(db, cast, "Camille", with_team=False)
    followed = _add_patient(db, cast, "Sacha")
    pathway_id = _open_pathway(db, cast, followed)
    pathways.raise_need(
        db,
        _as(cast.practitioner),
        pathway_id,
        NeedCreate(note="Besoin fictif : souhaite un accompagnement en nutrition."),
    )
    return cast.coordinator


def _practitioner_day(db: Session, cast: _Cast) -> UserOut:
    """A practitioner's day: a session just finished, a patient waiting, one still to come."""
    first, second = _add_patient(db, cast, "Camille"), _add_patient(db, cast, "Sacha")
    _open_pathway(db, cast, first)
    _finish(db, cast, _book(db, cast, second, _today_in(minutes=-75)))
    waiting = _book(db, cast, first, _today_in(minutes=-30))
    _book(db, cast, second, _today_in(minutes=60))
    reception.change_status(db, _as(cast.secretary), waiting.id, AppointmentStatus.ARRIVED)
    return cast.practitioner


def _patient_portal(db: Session, cast: _Cast) -> UserOut:
    """A patient with a questionnaire due, a session to rate, an appointment and a message."""
    account = identity.create_demo_account(db, f"Camille Démo {cast.code}", Role.PATIENT)
    patient_id = _add_patient(db, cast, "Camille", user_id=account.id)
    _open_pathway(db, cast, patient_id)
    _finish(db, cast, _book(db, cast, patient_id, _today_in(minutes=-75)))
    _book(db, cast, patient_id, _tomorrow_at(time(10, 0)))
    pathways.send_message(
        db,
        _as(cast.coordinator),
        patient_id,
        MessageCreate(body="Bonjour, bienvenue dans votre parcours. (Message fictif.)"),
    )
    return account


_SCENARIOS: dict[ScenarioKey, tuple[Role, Callable[[Session, _Cast], UserOut]]] = {
    ScenarioKey.RECEPTION_DAY: (Role.SECRETARY, _reception_day),
    ScenarioKey.BOOKING: (Role.SECRETARY, _booking),
    ScenarioKey.CARE_PATHWAY: (Role.COORDINATOR, _care_pathway),
    ScenarioKey.PRACTITIONER_DAY: (Role.PROFESSIONAL, _practitioner_day),
    ScenarioKey.PATIENT_PORTAL: (Role.PATIENT, _patient_portal),
}


def _as(account: UserOut) -> CurrentUser:
    return CurrentUser(id=account.id, role=account.role)


def _add_patient(
    db: Session,
    cast: _Cast,
    first_name: str,
    with_team: bool = True,
    user_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Reception registers the patient; the coordinator takes them on and adds the practitioner."""
    patient = patients.create_patient(
        db,
        _as(cast.secretary),
        PatientCreate(
            first_name=first_name,
            last_name=f"Démo {cast.code}",
            birth_date=BIRTH_DATE,
            user_id=user_id,
            allow_duplicate=True,
        ),
    )
    if with_team:
        for member in (cast.coordinator, cast.practitioner):
            care_team.create_assignment(
                db,
                _as(cast.coordinator),
                AssignmentCreate(patient_id=patient.id, professional_id=member.id),
            )
    return patient.id


def _open_pathway(db: Session, cast: _Cast, patient_id: uuid.UUID) -> uuid.UUID:
    """An open pathway with its intake recorded, so reviews and questionnaires are available."""
    coordinator = _as(cast.coordinator)
    pathway = pathways.open_pathway(db, coordinator, PathwayOpen(patient_id=patient_id))
    pathways.record_milestone(
        db,
        coordinator,
        pathway.id,
        MilestoneCreate(
            kind=MilestoneKind.INTAKE,
            physical=2,
            psychological=2,
            emotional=3,
            sexual=1,
            socio_professional=2,
            goals="Objectif fictif : reprendre une activité physique régulière.",
        ),
    )
    return pathway.id


def _book(db: Session, cast: _Cast, patient_id: uuid.UUID, starts_at: datetime) -> AppointmentOut:
    return scheduling.create_appointment(
        db,
        _as(cast.secretary),
        AppointmentCreate(
            patient_id=patient_id,
            professional_id=cast.practitioner.id,
            starts_at=starts_at,
            ends_at=starts_at + SESSION,
        ),
    )


def _finish(db: Session, cast: _Cast, appointment: AppointmentOut) -> None:
    """Through the waiting room, as on a real day: arrived, then done."""
    for status in (AppointmentStatus.ARRIVED, AppointmentStatus.DONE):
        reception.change_status(db, _as(cast.secretary), appointment.id, status)


def _today_in(minutes: int) -> datetime:
    """A quarter-hour start that many minutes from now. Scenarios show a day in progress, so
    just after midnight, when "earlier today" would be yesterday, they can't be set up."""
    now = datetime.now(UTC)
    start = now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0)
    start += timedelta(minutes=minutes)
    time_zone = scheduling.institute_time_zone()
    if start.astimezone(time_zone).date() < now.astimezone(time_zone).date():
        raise ConflictError("This scenario needs sessions earlier today: try again after 2:00")
    return start


def _tomorrow_at(at: time) -> datetime:
    time_zone = scheduling.institute_time_zone()
    tomorrow = datetime.now(time_zone).date() + timedelta(days=1)
    return datetime.combine(tomorrow, at, tzinfo=time_zone).astimezone(UTC)
