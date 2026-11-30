from enum import StrEnum

from pydantic import BaseModel

from app.modules.identity_access.service import Role


class ScenarioKey(StrEnum):
    RECEPTION_DAY = "reception_day"
    BOOKING = "booking"
    CARE_PATHWAY = "care_pathway"
    PRACTITIONER_DAY = "practitioner_day"
    PATIENT_PORTAL = "patient_portal"


class ScenarioOut(BaseModel):
    """A scenario a tester can start. Its title and steps are in the frontend's locale files."""

    key: ScenarioKey
    role: Role


class ScenarioRun(BaseModel):
    """A started scenario: the tester is logged in as `role`; their data carries `code`."""

    access_token: str
    token_type: str = "bearer"
    role: Role
    code: str
