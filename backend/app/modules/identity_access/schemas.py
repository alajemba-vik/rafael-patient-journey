import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.modules.identity_access.models import Role


class UserCreate(BaseModel):
    """A new login. The initial password is set by whoever creates the account."""

    email: EmailStr
    full_name: str = Field(min_length=1, max_length=255)
    # Six, the identity provider's own minimum, so demo accounts can share a short password
    # while the platform holds synthetic data only.
    password: str = Field(min_length=6, max_length=128)
    role: Role
    discipline: str | None = Field(default=None, max_length=120)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class QuickLoginAccount(BaseModel):
    """An account offered on the login page when quick login is on. No email: the page is public."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    full_name: str
    role: Role
    discipline: str | None = None


class QuickLoginRequest(BaseModel):
    user_id: uuid.UUID


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str
    role: Role
    discipline: str | None = None


class AuditEventOut(BaseModel):
    """Who did what, when, to which patient's data. Denied attempts end in ".denied"."""

    id: uuid.UUID
    occurred_at: datetime
    actor_id: uuid.UUID
    actor_name: str
    actor_role: Role | None
    action: str
    patient_id: uuid.UUID | None
