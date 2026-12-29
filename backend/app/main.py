from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router as api_router, set_scheduler
from app.config import get_settings
from app.database import db_session, init_db
from app.logging_utils import get_logger
from app.workers.scheduler import DailyScheduler
from app.workflows.pipeline import PipelineOrchestrator

logger = get_logger("autotune.main")
scheduler = DailyScheduler()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    settings.ensure_directories()
    init_db()
    with db_session() as db:
        recovered = PipelineOrchestrator().recover_interrupted_runs(db)
        if recovered:
            logger.warning(f"Recovered {recovered} interrupted workflow run(s) from previous session.")
    set_scheduler(scheduler)
    if settings.scheduler_enabled:
        scheduler.start()
    logger.info(f"{settings.app_name} API ready on http://{settings.api_host}:{settings.api_port}")
    yield
    scheduler.stop()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        description="Zero-cost autonomous AI music generation and YouTube publishing backend.",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(api_router)

    @app.get("/")
    def root():
        return {
            "app": settings.app_name,
            "status": "running",
            "docs": "/docs",
            "api_health": "/api/health",
        }

    return app


app = create_app()
