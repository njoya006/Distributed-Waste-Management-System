from fastapi import FastAPI

from app import health


def create_app() -> FastAPI:
    app = FastAPI(
        title="DWMS Analytics Service",
        version="0.1.0",
        summary="Waste-volume analytics (Feature 45). Contract: docs/api/analytics.yaml",
    )
    app.include_router(health.router)
    return app


app = create_app()
