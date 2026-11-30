"""Load a synthetic demo day: patients, practitioners, care teams and appointments.

Every person and number here is invented. Run from backend/:

    uv run python -m scripts.seed_demo            # replace the demo data with a fresh set
    uv run python -m scripts.seed_demo --remove   # remove the demo data only
    uv run python -m scripts.seed_demo --attach me@example.org

It asks before writing; `--yes` skips the question.

What it creates, around today in the Institute's time zone:
- 6 practitioners and 2 coordinators that can't log in (no identity-provider account), so
  their names appear in lists and agendas;
- 16 patients, each with a coordinator and two or three practitioners in their care team;
- yesterday's appointments (done or missed), today's at every stage of the waiting room,
  and the next five working days;
- an open pathway per patient, led by their coordinator, with its intake (and for some a
  three-month review) recorded: care plan goals and disciplines, and the assessment day's
  main test scores;
- an adapted physical activity class and a yoga class at 18:00 on the next working days,
  each with a few enrolled patients;
- a clinical profile per patient (cancer site, treatments with dates, social life and
  habits);
- a few tasks per care-team member (book a review, call back, send a document);
- a short conversation with the care team for some patients, and patient and practitioner
  ratings for most finished sessions.

`--attach EMAIL` adds an existing practitioner or coordinator login to the demo care teams
and gives them sessions today, so a real account sees the demo when it logs in. Reception
and admin accounts see every patient already and need nothing.

Demo rows are recognised by their `@demo.rafael.invalid` email addresses and by belonging to
demo patients or staff, so `--remove` never touches anything else. This is an operations
script: unlike module code, it writes several modules' tables directly.
"""

import argparse
import random
import uuid
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import ColumnElement, delete, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.audit import AuditEvent
from app.config import get_settings
from app.db import Base, SessionLocal, load_all_models
from app.modules.care_team.models import CareAssignment
from app.modules.identity_access.models import Role, User
from app.modules.notifications.models import Notification
from app.modules.pathways.models import (
    DISCIPLINES,
    AssessmentScore,
    AssessmentTest,
    CarePathway,
    Goal,
    Message,
    MilestoneKind,
    PathwayMilestone,
    Task,
    TaskPriority,
    TaskStatus,
)
from app.modules.patients.models import (
    CancerSite,
    ClinicalProfile,
    Patient,
    Treatment,
    TreatmentKind,
    TreatmentStatus,
    WorkSituation,
)
from app.modules.questionnaires.models import SessionEvaluation
from app.modules.scheduling.models import (
    Appointment,
    AppointmentStatus,
    CancelReason,
    GroupEnrollment,
    GroupSession,
)
from app.modules.scheduling.service import institute_time_zone

DEMO_DOMAIN = "demo.rafael.invalid"
DEMO_SUBJECT_PREFIX = "demo-seed:"
AUDIT_TABLE = AuditEvent.__tablename__

STAFF = [
    ("Inès Moreau", Role.COORDINATOR, "Coordination"),
    ("Paul Garnier", Role.COORDINATOR, "Coordination"),
    ("Claire Lemoine", Role.PROFESSIONAL, "Sophrologie"),
    ("Malo Bertin", Role.PROFESSIONAL, "Activité physique adaptée"),
    ("Nadia Rahmani", Role.PROFESSIONAL, "Psychologie"),
    ("Julie Faure", Role.PROFESSIONAL, "Naturopathie"),
    ("Marc Dubreuil", Role.PROFESSIONAL, "Yoga"),
    ("Léa Fontaine", Role.PROFESSIONAL, "Art-thérapie"),
]

PATIENTS = [
    ("Camille", "Aubert"), ("Thomas", "Bonnet"), ("Sophie", "Chevalier"), ("Nicolas", "Durand"),
    ("Élodie", "Fabre"), ("Julien", "Gauthier"), ("Manon", "Henry"), ("Antoine", "Joly"),
    ("Sarah", "Lambert"), ("Lucas", "Marchand"), ("Chloé", "Noël"), ("Hélène", "Perrin"),
    ("Mathieu", "Roche"), ("Nathalie", "Simon"), ("Pierre", "Vidal"), ("Amélie", "Weber"),
]  # fmt: skip

NOTES = [
    "Prévient d’un retard d’environ 10 minutes.",
    "Vient accompagnée de sa fille.",
    "Souhaite un rendez-vous en fin de matinée la prochaine fois.",
    "A rappelé pour confirmer sa venue.",
]

# Administrative questions only: demo messages carry no health details.
CONVERSATIONS = [
    (
        "Bonjour, puis-je décaler ma séance de jeudi à la semaine prochaine ?",
        "Bonjour, c’est noté : je vous propose mardi à 10 h, cela vous convient-il ?",
    ),
    (
        "Bonjour, je serai en retard d’un quart d’heure demain matin.",
        "Merci de nous prévenir, à demain.",
    ),
    (
        "Où se trouve la salle pour l’atelier du mercredi ?",
        "Au premier étage, deuxième porte à gauche en sortant de l’ascenseur.",
    ),
]
GOALS = [
    "Retrouver de l’énergie au quotidien",
    "Mieux dormir",
    "Reprendre une activité physique régulière",
    "Reprendre le travail à temps partiel",
]
PLANS = [
    "Activité physique adaptée deux fois par semaine, sophrologie toutes les deux semaines.",
    "Séances de psychologie mensuelles, yoga hebdomadaire.",
    "Naturopathie et art-thérapie, point avec la coordinatrice dans trois mois.",
]

# Today's sessions, in minutes from the moment the seed runs, so whenever it runs the board
# shows people finished, in session, waiting, late and still to come.
TODAY_OFFSETS = [-240, -180, -120, -75, -50, -35, -20, -10, -5, 10, 25, 60, 120, 180]
SESSION = timedelta(minutes=45)
REVIEW = timedelta(minutes=60)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--remove", action="store_true", help="only remove the demo data")
    parser.add_argument("--attach", action="append", default=[], metavar="EMAIL")
    parser.add_argument("--yes", action="store_true", help="don't ask before writing")
    args = parser.parse_args()

    url = make_url(get_settings().database_url)
    target = url.database if url.drivername.startswith("sqlite") else f"{url.host}/{url.database}"
    if not args.yes and input(f"Write demo data to {target}? [y/N] ").strip().lower() != "y":
        raise SystemExit("Nothing written.")

    load_all_models()
    with SessionLocal() as db:
        removed = remove_demo_data(db)
        if args.remove:
            db.commit()
            print(f"Removed {removed} demo patients and their data from {target}.")
            return
        counts = seed(db, attach=args.attach, rng=random.Random(42))
        db.commit()
    print(f"Seeded {target}: " + ", ".join(f"{n} {what}" for what, n in counts.items()) + ".")


def remove_demo_data(db: Session) -> int:
    """Delete every demo patient and staff member, and every row about a demo patient in any
    module (appointments, pathways and their milestones, questionnaire answers…), so nothing
    is left pointing at a deleted patient. The audit log is kept: it is never rewritten."""
    staff_ids = list(
        db.scalars(
            select(User.id).where(
                # Seeded staff, and the accounts of test-scenario runs.
                User.auth_subject.startswith(DEMO_SUBJECT_PREFIX) | _is_demo_email(User.email)
            )
        )
    )
    # A scenario run's patients have no email: they are the ones its accounts registered.
    registered_by_demo = select(AuditEvent.patient_id).where(
        AuditEvent.action == "patient.create", AuditEvent.actor_id.in_(staff_ids)
    )
    patient_ids = list(
        db.scalars(
            select(Patient.id).where(
                _is_demo_email(Patient.email) | Patient.id.in_(registered_by_demo)
            )
        )
    )
    if patient_ids or staff_ids:
        # Notifications point at people and appointments by id: drop those about the demo.
        demo_appointments = select(Appointment.id).where(
            Appointment.patient_id.in_(patient_ids) | Appointment.professional_id.in_(staff_ids)
        )
        db.execute(
            delete(Notification).where(
                Notification.recipient_id.in_(staff_ids)
                | Notification.subject_id.in_(patient_ids)
                | Notification.subject_id.in_(demo_appointments)
            )
        )
    if patient_ids:
        _delete_rows_about_patients(db, patient_ids)
    if staff_ids:
        demo_groups = select(GroupSession.id).where(GroupSession.professional_id.in_(staff_ids))
        db.execute(delete(GroupEnrollment).where(GroupEnrollment.session_id.in_(demo_groups)))
        db.execute(delete(GroupSession).where(GroupSession.professional_id.in_(staff_ids)))
        db.execute(
            delete(Task).where(Task.created_by.in_(staff_ids) | Task.assigned_to.in_(staff_ids))
        )
        db.execute(delete(Appointment).where(Appointment.professional_id.in_(staff_ids)))
        db.execute(delete(CareAssignment).where(CareAssignment.professional_id.in_(staff_ids)))
        db.execute(delete(User).where(User.id.in_(staff_ids)))
    return len(patient_ids)


def _delete_rows_about_patients(db: Session, patient_ids: list[uuid.UUID]) -> None:
    """Children before parents: a table with a `patient_id` column, and the rows of other
    tables that belong to those (a milestone of a demo patient's pathway)."""
    for table in reversed(Base.metadata.sorted_tables):
        if table.name == AUDIT_TABLE:
            continue
        if "patient_id" in table.c:
            db.execute(table.delete().where(table.c.patient_id.in_(patient_ids)))
            continue
        for foreign_key in table.foreign_keys:
            parent = foreign_key.column.table
            if "patient_id" in parent.c:
                owned = select(foreign_key.column).where(parent.c.patient_id.in_(patient_ids))
                db.execute(table.delete().where(foreign_key.parent.in_(owned)))
    db.execute(delete(Patient).where(Patient.id.in_(patient_ids)))


def seed(db: Session, attach: list[str], rng: random.Random) -> dict[str, int]:
    coordinators, practitioners = _add_staff(db)
    attached = _find_attached(db, attach)
    practitioners += [u for u in attached if u.role == Role.PROFESSIONAL]
    coordinators += [u for u in attached if u.role == Role.COORDINATOR]
    patients = _add_patients(db, rng)
    teams = _add_care_teams(db, patients, coordinators, practitioners, rng)
    appointments = _add_appointments(db, teams, attached, rng)
    pathways = _add_pathways(db, teams, rng)
    messages = _add_messages(db, patients, teams, rng)
    ratings = _add_session_ratings(db, rng)
    groups = _add_group_sessions(db, practitioners, patients, rng)
    profiles = _add_clinical_profiles(db, teams, rng)
    tasks = _add_tasks(db, teams, rng)
    return {
        "staff": len(STAFF),
        "patients": len(patients),
        "care-team links": sum(len(team) for team in teams.values()),
        "appointments": appointments,
        "pathways": pathways,
        "messages": messages,
        "session ratings": ratings,
        "group sessions": groups,
        "clinical profiles": profiles,
        "tasks": tasks,
    }


def _add_staff(db: Session) -> tuple[list[User], list[User]]:
    coordinators, practitioners = [], []
    for full_name, role, discipline in STAFF:
        user = User(
            auth_subject=f"{DEMO_SUBJECT_PREFIX}{uuid.uuid4()}",
            email=f"{_slug(full_name)}@{DEMO_DOMAIN}",
            full_name=full_name,
            role=role,
            discipline=None if role == Role.COORDINATOR else discipline,
        )
        db.add(user)
        (coordinators if role == Role.COORDINATOR else practitioners).append(user)
    db.flush()
    return coordinators, practitioners


def _find_attached(db: Session, emails: list[str]) -> list[User]:
    attached = []
    for email in emails:
        user = db.scalar(select(User).where(User.email == email.lower()))
        if user is None or user.role not in {Role.PROFESSIONAL, Role.COORDINATOR}:
            raise SystemExit(f"{email}: no practitioner or coordinator account with this email.")
        attached.append(user)
    return attached


def _add_patients(db: Session, rng: random.Random) -> list[Patient]:
    patients = []
    for index, (first_name, last_name) in enumerate(PATIENTS):
        patient = Patient(
            first_name=first_name,
            last_name=last_name,
            birth_date=date(rng.randint(1950, 1995), rng.randint(1, 12), rng.randint(1, 28)),
            email=f"{_slug(f'{first_name} {last_name}')}@{DEMO_DOMAIN}",
            # 06 39 98 xx xx: a range ARCEP keeps for films and fiction, never given to anyone.
            phone=f"063998{index:04d}",
        )
        db.add(patient)
        patients.append(patient)
    db.flush()
    return patients


def _add_care_teams(
    db: Session,
    patients: list[Patient],
    coordinators: list[User],
    practitioners: list[User],
    rng: random.Random,
) -> dict[uuid.UUID, list[User]]:
    """Each patient: one coordinator and two or three practitioners."""
    teams = {}
    for index, patient in enumerate(patients):
        team = [coordinators[index % len(coordinators)]]
        team += rng.sample(practitioners, k=rng.choice([2, 3]))
        for member in team:
            db.add(CareAssignment(patient_id=patient.id, professional_id=member.id))
        teams[patient.id] = team
    db.flush()
    return teams


def _add_appointments(
    db: Session,
    teams: dict[uuid.UUID, list[User]],
    attached: list[User],
    rng: random.Random,
) -> int:
    """No practitioner and no patient is ever booked twice at the same time."""
    time_zone = institute_time_zone()
    today = datetime.now(time_zone).date()
    now = datetime.now(UTC)
    taken: dict[uuid.UUID, list[tuple[datetime, datetime]]] = {}
    # An attached real login may already have sessions: demo ones go around them.
    existing = db.execute(
        select(Appointment.professional_id, Appointment.starts_at, Appointment.ends_at).where(
            Appointment.professional_id.in_([member.id for member in attached]),
            Appointment.status != AppointmentStatus.CANCELLED,
        )
    )
    for member_id, starts, ends in existing:
        taken.setdefault(member_id, []).append((_utc(starts), _utc(ends)))
    patient_ids = list(teams)
    count = 0

    def is_free(person_id: uuid.UUID, starts: datetime, ends: datetime) -> bool:
        return all(ends <= s or starts >= e for s, e in taken.get(person_id, []))

    def book_at(patient_id: uuid.UUID, member: User, starts: datetime) -> None:
        nonlocal count
        ends = starts + (REVIEW if member.role == Role.COORDINATOR else SESSION)
        if not (is_free(member.id, starts, ends) and is_free(patient_id, starts, ends)):
            return
        for person_id in (member.id, patient_id):
            taken.setdefault(person_id, []).append((starts, ends))
        appointment = Appointment(
            patient_id=patient_id,
            professional_id=member.id,
            starts_at=starts,
            ends_at=ends,
            created_by=member.id,
        )
        _set_stage(appointment, now, rng)
        db.add(appointment)
        count += 1

    def book(patient_id: uuid.UUID, member: User, day: date, hour: int, minute: int) -> None:
        book_at(
            patient_id,
            member,
            datetime.combine(day, time(hour, minute), tzinfo=time_zone).astimezone(UTC),
        )

    # Rounded to five minutes, as people book; only what still falls on today's date.
    anchor = now.replace(minute=now.minute - now.minute % 5, second=0, microsecond=0)
    today_starts = [anchor + timedelta(minutes=m) for m in TODAY_OFFSETS]
    today_starts = [s for s in today_starts if s.astimezone(time_zone).date() == today]

    # Today: every patient once, so the board shows each stage of the waiting room.
    for patient_id, starts in zip(patient_ids, today_starts, strict=False):
        book_at(patient_id, rng.choice(teams[patient_id]), starts)
    for member in attached:  # an attached login gets a full morning
        own = [p for p in patient_ids if member in teams[p]]
        for patient_id, hour in zip(own, (9, 10, 11, 14, 15), strict=False):
            book(patient_id, member, today, hour, 30)

    for day in (_working_day(today, -1), *(_working_day(today, n) for n in range(1, 6))):
        for patient_id in rng.sample(patient_ids, k=8):
            book(patient_id, rng.choice(teams[patient_id]), day, rng.randint(9, 17), 0)
    db.flush()
    return count


def _add_pathways(db: Session, teams: dict[uuid.UUID, list[User]], rng: random.Random) -> int:
    """An open pathway per patient, led by the coordinator in their care team."""
    now = datetime.now(UTC)
    for patient_id, team in teams.items():
        coordinator = team[0]
        opened_at = now - timedelta(days=rng.randint(10, 150))
        pathway = CarePathway(
            patient_id=patient_id, coordinator_id=coordinator.id, opened_at=opened_at
        )
        db.add(pathway)
        db.flush()
        kinds = [(MilestoneKind.INTAKE, opened_at)]
        if now - opened_at > timedelta(days=91):
            kinds.append((MilestoneKind.REVIEW, opened_at + timedelta(days=91)))
        for step, (kind, recorded_at) in enumerate(kinds):
            db.add(
                PathwayMilestone(
                    pathway_id=pathway.id,
                    kind=kind,
                    recorded_at=recorded_at,
                    recorded_by=coordinator.id,
                    # A little better at the review than at intake.
                    **{
                        dimension: min(4, rng.randint(0, 2) + step)
                        for dimension in (
                            "physical",
                            "psychological",
                            "emotional",
                            "sexual",
                            "socio_professional",
                        )
                    },
                    symptoms=[
                        {"name": "Fatigue", "intensity": max(1, rng.randint(4, 8) - 2 * step)}
                    ],
                    goals=rng.choice(GOALS),
                    plan=rng.choice(PLANS),
                    goal_codes=[g.value for g in rng.sample(list(Goal), k=rng.randint(1, 3))],
                    discipline_codes=rng.sample(DISCIPLINES, k=rng.randint(2, 5)),
                )
            )
            # The assessment day's main tests, a little better at the review.
            for test, value in (
                (AssessmentTest.K10, rng.randint(18, 32) - 4 * step),
                (AssessmentTest.MNA_SCREENING, min(14, rng.randint(8, 13) + step)),
                (AssessmentTest.MARSHALL, min(8, rng.randint(1, 5) + 2 * step)),
                (AssessmentTest.SIT_TO_STAND, rng.randint(8, 14) + 2 * step),
            ):
                db.add(
                    AssessmentScore(
                        pathway_id=pathway.id,
                        kind=kind,
                        test=test,
                        value=value,
                        recorded_by=rng.choice(team).id,
                        recorded_at=recorded_at,
                    )
                )
    db.flush()
    return len(teams)


def _add_messages(
    db: Session, patients: list[Patient], teams: dict[uuid.UUID, list[User]], rng: random.Random
) -> int:
    """A question and its answer for every other patient. Demo patients can't log in, so the
    patient's side is written under their record's own id."""
    now = datetime.now(UTC)
    count = 0
    for patient in patients[::2]:
        question, answer = rng.choice(CONVERSATIONS)
        asked_at = now - timedelta(days=rng.randint(1, 6), hours=rng.randint(1, 8))
        sender = patient.user_id or patient.id
        db.add(Message(patient_id=patient.id, sender_id=sender, body=question, sent_at=asked_at))
        db.add(
            Message(
                patient_id=patient.id,
                sender_id=teams[patient.id][0].id,
                body=answer,
                sent_at=asked_at + timedelta(hours=2),
            )
        )
        count += 2
    db.flush()
    return count


def _add_group_sessions(
    db: Session, practitioners: list[User], patients: list[Patient], rng: random.Random
) -> int:
    """Classes at 18:00, after every demo appointment, so nobody is in two places at once."""
    time_zone = institute_time_zone()
    today = datetime.now(time_zone).date()
    leaders = [p for p in practitioners if p.discipline in {"Activité physique adaptée", "Yoga"}]
    count = 0
    for offset in (1, 3):
        day = _working_day(today, offset)
        starts_at = datetime.combine(day, time(18, 0), tzinfo=time_zone).astimezone(UTC)
        for leader in leaders:
            session = GroupSession(
                professional_id=leader.id,
                title=leader.discipline or "Atelier",
                starts_at=starts_at,
                ends_at=starts_at + timedelta(hours=1),
                capacity=12,
                created_by=leader.id,
            )
            db.add(session)
            db.flush()
            for patient in rng.sample(patients, k=rng.randint(4, 9)):
                db.add(
                    GroupEnrollment(
                        session_id=session.id, patient_id=patient.id, enrolled_at=datetime.now(UTC)
                    )
                )
            count += 1
    db.flush()
    return count


SITES = [
    CancerSite.BREAST,
    CancerSite.PROSTATE,
    CancerSite.COLORECTAL,
    CancerSite.LUNG,
    CancerSite.OVARY,
    CancerSite.BLOOD,
    CancerSite.THYROID,
]
OCCUPATIONS = ["Enseignante", "Comptable", "Infirmier", "Graphiste", "Commerçante", "Retraité"]


def _add_clinical_profiles(
    db: Session, teams: dict[uuid.UUID, list[User]], rng: random.Random
) -> int:
    """Each patient: diagnosed one to two years ago, surgery then chemotherapy, and for some
    an ongoing hormone therapy or radiotherapy."""
    today = datetime.now(UTC).date()
    for patient_id, team in teams.items():
        diagnosed = today - timedelta(days=rng.randint(300, 700))
        drinks = rng.random() < 0.5
        db.add(
            ClinicalProfile(
                patient_id=patient_id,
                cancer_site=rng.choice(SITES),
                diagnosed_on=diagnosed,
                metastatic=rng.random() < 0.2,
                height_cm=rng.randint(155, 190),
                weight_kg=rng.randint(50, 95),
                allergies=rng.choice([None, "Pénicilline", "Aucune connue"]),
                occupation=rng.choice(OCCUPATIONS),
                work_situation=rng.choice(list(WorkSituation)),
                lives_alone=rng.random() < 0.3,
                has_dependants=rng.random() < 0.5,
                has_caregivers=True,
                caregivers=rng.choice(["Conjoint(e)", "Une fille", "Des amis proches"]),
                smoker=rng.random() < 0.2,
                drinks_alcohol=drinks,
                drinks_per_week=rng.randint(1, 6) if drinks else None,
                takes_supplements=rng.random() < 0.4,
                updated_at=datetime.now(UTC),
                updated_by=team[0].id,
            )
        )
        surgery = diagnosed + timedelta(days=rng.randint(20, 50))
        chemo_start = surgery + timedelta(days=30)
        chemo_end = chemo_start + timedelta(days=rng.randint(90, 150))
        db.add(
            Treatment(
                patient_id=patient_id,
                kind=TreatmentKind.SURGERY,
                status=TreatmentStatus.FINISHED,
                started_on=surgery,
                ended_on=surgery,
            )
        )
        db.add(
            Treatment(
                patient_id=patient_id,
                kind=TreatmentKind.CHEMOTHERAPY,
                status=TreatmentStatus.FINISHED,
                started_on=chemo_start,
                ended_on=min(chemo_end, today),
                details="Protocole fictif",
            )
        )
        if rng.random() < 0.5:
            db.add(
                Treatment(
                    patient_id=patient_id,
                    kind=TreatmentKind.HORMONE_THERAPY,
                    status=TreatmentStatus.ONGOING,
                    started_on=min(chemo_end + timedelta(days=30), today),
                )
            )
    db.flush()
    return len(teams)


TASK_TITLES = [
    ("Convocation bilan 3 mois", TaskPriority.MEDIUM),
    ("Rappeler pour l'atelier nutrition", TaskPriority.LOW),
    ("Envoyer le compte rendu au médecin traitant", TaskPriority.HIGH),
    ("Proposer un rendez-vous de sophrologie", TaskPriority.MEDIUM),
]


def _add_tasks(db: Session, teams: dict[uuid.UUID, list[User]], rng: random.Random) -> int:
    """For about half the patients: their coordinator asks a team member to do something,
    or notes it for themself; some already started or done."""
    now = datetime.now(UTC)
    count = 0
    for patient_id, team in teams.items():
        if rng.random() < 0.5:
            continue
        title, priority = rng.choice(TASK_TITLES)
        status = rng.choice(
            [TaskStatus.TODO, TaskStatus.TODO, TaskStatus.IN_PROGRESS, TaskStatus.DONE]
        )
        db.add(
            Task(
                title=title,
                patient_id=patient_id,
                created_by=team[0].id,
                assigned_to=rng.choice(team).id,
                priority=priority,
                status=status,
                due_on=_working_day(now.date(), rng.randint(1, 8)),
                created_at=now - timedelta(days=rng.randint(1, 6)),
                done_at=now if status == TaskStatus.DONE else None,
            )
        )
        count += 1
    db.flush()
    return count


def _add_session_ratings(db: Session, rng: random.Random) -> int:
    """Both sides' ratings for most finished demo sessions; a few left for the demo to fill."""
    demo_patients = select(Patient.id).where(_is_demo_email(Patient.email))
    done = db.scalars(
        select(Appointment).where(
            Appointment.status == AppointmentStatus.DONE, Appointment.patient_id.in_(demo_patients)
        )
    )
    count = 0
    for appointment in done:
        if rng.random() < 0.25:
            continue
        db.add(
            SessionEvaluation(
                appointment_id=appointment.id,
                patient_id=appointment.patient_id,
                professional_id=appointment.professional_id,
                patient_difficulty=rng.choice([1, 2, 2, 3]),
                patient_satisfaction=rng.choice([2, 3, 3, 4, 4]),
                patient_rated_at=_utc(appointment.ends_at),
                coping=rng.choice([2, 3, 3, 4]),
                practitioner_rated_at=_utc(appointment.ends_at),
            )
        )
        count += 1
    db.flush()
    return count


def _set_stage(appointment: Appointment, now: datetime, rng: random.Random) -> None:
    """A believable status and waiting-room times for when the appointment is, relative to now."""
    starts, ends = appointment.starts_at, appointment.ends_at
    if ends <= now - timedelta(minutes=15):
        status = rng.choices(
            [AppointmentStatus.DONE, AppointmentStatus.NO_SHOW, AppointmentStatus.CANCELLED],
            weights=[8, 1, 1],
        )[0]
    elif starts <= now:
        # Mostly with the practitioner; sometimes still waiting, or late and not here yet.
        status = rng.choices(
            [AppointmentStatus.IN_SESSION, AppointmentStatus.ARRIVED, AppointmentStatus.SCHEDULED],
            weights=[6, 2, 2],
        )[0]
    elif starts <= now + timedelta(minutes=30):
        status = AppointmentStatus.ARRIVED
    else:
        status = rng.choices(
            [AppointmentStatus.SCHEDULED, AppointmentStatus.CANCELLED], weights=[9, 1]
        )[0]
    appointment.status = status

    if status in {AppointmentStatus.ARRIVED, AppointmentStatus.IN_SESSION, AppointmentStatus.DONE}:
        arrival = min(starts, now) - timedelta(minutes=rng.randint(5, 20))
        appointment.arrived_at = arrival
    if status in {AppointmentStatus.IN_SESSION, AppointmentStatus.DONE}:
        appointment.called_in_at = min(starts + timedelta(minutes=rng.randint(0, 5)), now)
    if status == AppointmentStatus.CANCELLED:
        appointment.cancelled_at = min(starts - timedelta(days=1), now)
        appointment.cancel_reason = rng.choice(list(CancelReason))
    if rng.random() < 0.15:
        appointment.note = rng.choice(NOTES)


def _utc(value: datetime) -> datetime:
    """SQLite gives back naive datetimes; they are stored in UTC."""
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _working_day(day: date, offset: int) -> date:
    """`offset` working days from `day`, skipping weekends."""
    step = 1 if offset > 0 else -1
    for _ in range(abs(offset)):
        day += timedelta(days=step)
        while day.weekday() >= 5:
            day += timedelta(days=step)
    return day


def _is_demo_email(column: InstrumentedAttribute[str | None]) -> ColumnElement[bool]:
    return column.endswith(f"@{DEMO_DOMAIN}")


def _slug(name: str) -> str:
    plain = name.lower().translate(str.maketrans("éèêëàâîïôöûüç’ ", "eeeeaaiioouuc-."))
    return "".join(ch for ch in plain if ch.isalnum() or ch in ".-")


if __name__ == "__main__":
    main()
