"""Main FastAPI application for JARVIS."""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.config import get_settings
from backend.routers import auth as auth_router, calls, mcp as mcp_router, settings as settings_router, tasks
from database.session import init_db
from integrations.telephony import dispatch_reminder_call
from services.scheduler import get_scheduler

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize DB and persistent scheduler on startup; shutdown cleanly."""
    init_db()
    scheduler = get_scheduler()
    scheduler.set_call_dispatcher(dispatch_reminder_call)
    scheduler.start()
    scheduler.sync_pending_reminders()
    try:
        yield
    finally:
        scheduler.shutdown(wait=False)


def create_app() -> FastAPI:
    cfg = get_settings()
    app = FastAPI(
        title="JARVIS - Personal AI Calling Assistant",
        version="1.0.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health", tags=["health"])
    def health_check():
        return {"status": "ok", "app": cfg.app_name, "timezone": cfg.default_timezone}

    app.include_router(auth_router.router)
    app.include_router(tasks.router)
    app.include_router(calls.router)
    app.include_router(settings_router.router)
    app.include_router(mcp_router.router)

    if FRONTEND_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

        @app.get("/", include_in_schema=False)
        def serve_dashboard():
            return FileResponse(str(FRONTEND_DIR / "index.html"))

    return app


app = create_app()
