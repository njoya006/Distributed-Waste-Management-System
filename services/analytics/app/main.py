from fastapi import FastAPI

from app import health, volume
from app.config import get_settings
from app.db import get_engine
from app.errors import register_error_handlers
from app.readmodel import MemoryReadModel, PostgresReadModel, ReadModel
from app.requestid import register_request_id


def default_read_model() -> ReadModel:
    if get_settings().read_model_backend == "memory":
        return MemoryReadModel()
    return PostgresReadModel(get_engine())


def create_app(read_model: ReadModel | None = None) -> FastAPI:
    app = FastAPI(
        title="DWMS Analytics Service",
        version="0.3.0",
        summary="Waste-volume analytics (Feature 45). Contract: docs/api/analytics.yaml",
    )
    app.state.read_model = read_model if read_model is not None else default_read_model()
    register_error_handlers(app)
    register_request_id(app)
    app.include_router(health.router)
    app.include_router(volume.router)
    return app


app = create_app()
