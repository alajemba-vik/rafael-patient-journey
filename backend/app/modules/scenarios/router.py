from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.modules.scenarios import service
from app.modules.scenarios.schemas import ScenarioKey, ScenarioOut, ScenarioRun

router = APIRouter(prefix="/scenarios", tags=["scenarios"])


@router.get("")
def list_scenarios() -> list[ScenarioOut]:
    return service.list_scenarios()


@router.post("/{key}/runs", status_code=status.HTTP_201_CREATED)
def start_scenario(key: ScenarioKey, db: Session = Depends(get_db)) -> ScenarioRun:
    return service.start_scenario(db, key)
