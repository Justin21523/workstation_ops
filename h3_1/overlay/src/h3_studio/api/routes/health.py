# backend/src/h3_studio/api/routes/health.py
from importlib.metadata import PackageNotFoundError, version
from typing import Literal

from alembic.migration import MigrationContext
from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import Engine, text

from h3_studio.versioning import API_CONTRACT_VERSION, BACKEND_BUILD, git_revision

router = APIRouter(tags=["system"])


class DatabaseHealth(BaseModel):
    reachable: bool
    schema_revision: str | None


class HealthResponse(BaseModel):
    status: Literal["ok"]
    app: str
    version: str
    database: DatabaseHealth


class BuildInfoResponse(BaseModel):
    product_version: str
    backend_package_version: str
    backend_build: str
    git_revision: str
    api_contract_version: str
    database_revision: str | None


@router.get("/health", response_model=HealthResponse)
def health(request: Request) -> HealthResponse:
    engine: Engine = request.app.state.engine
    settings = request.app.state.settings
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
        revision = MigrationContext.configure(connection).get_current_revision()
    return HealthResponse(
        status="ok",
        app=settings.app_name,
        version=settings.app_version,
        database=DatabaseHealth(reachable=True, schema_revision=revision),
    )


@router.get("/build-info", response_model=BuildInfoResponse)
def build_info(request: Request) -> BuildInfoResponse:
    engine: Engine = request.app.state.engine
    with engine.connect() as connection:
        revision = MigrationContext.configure(connection).get_current_revision()
    try:
        package_version = version("h3-production-studio-backend")
    except PackageNotFoundError:
        package_version = "0.3.0"
    return BuildInfoResponse(
        product_version=request.app.state.settings.app_version,
        backend_package_version=package_version,
        backend_build=BACKEND_BUILD,
        git_revision=git_revision(),
        api_contract_version=API_CONTRACT_VERSION,
        database_revision=revision,
    )
