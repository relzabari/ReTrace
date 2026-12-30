from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from sqlalchemy import text

from app.api.auth_routes import router as auth_router
from app.api.export_routes import router as export_router
from app.api.routes import router
from app.db.session import Base, engine
from app.models import models  # noqa: F401

app = FastAPI(title="Exercise Platform Prototype", version="0.2.0")


@app.on_event("startup")
def startup() -> None:
    Base.metadata.create_all(bind=engine)
    # Add ownership to legacy participants. Never infer it from names or device IDs.
    with engine.begin() as connection:
        connection.execute(text("""
            ALTER TABLE exercise_participants ADD COLUMN IF NOT EXISTS user_id UUID
            REFERENCES app_users(id) ON DELETE SET NULL
        """))
        connection.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_exercise_participants_user_id
            ON exercise_participants(user_id)
        """))
    # Lightweight migration for installations created before participant roles
    # were introduced. New installations already receive this column via ORM.
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                ALTER TABLE exercise_participants
                ADD COLUMN IF NOT EXISTS role VARCHAR(40)
                NOT NULL DEFAULT 'כיתת כוננות'
                """
            )
        )
        connection.execute(
            text(
                """
                ALTER TABLE exercises
                ADD COLUMN IF NOT EXISTS closing_started_at TIMESTAMPTZ
                """
            )
        )
        connection.execute(
            text(
                """
                ALTER TABLE exercises
                ADD COLUMN IF NOT EXISTS is_demo BOOLEAN NOT NULL DEFAULT FALSE
                """
            )
        )
        connection.execute(
            text(
                """
                ALTER TABLE exercises
                ADD COLUMN IF NOT EXISTS demo_config JSONB
                """
            )
        )
        connection.execute(
            text(
                """
                ALTER TABLE device_sessions
                ADD COLUMN IF NOT EXISTS ended_at TIMESTAMPTZ
                """
            )
        )
        connection.execute(
            text(
                """
                ALTER TABLE exercise_events
                ALTER COLUMN participant_id DROP NOT NULL,
                ALTER COLUMN device_session_id DROP NOT NULL
                """
            )
        )

    from app.services.video_export import recover_video_exports

    recover_video_exports()


app.include_router(router)
app.include_router(auth_router)
app.include_router(export_router)


@app.get("/", include_in_schema=False)
def prototype_web() -> FileResponse:
    return FileResponse(Path(__file__).parent / "static" / "index.html")


@app.get("/retrace.png", include_in_schema=False)
def retrace_icon() -> FileResponse:
    return FileResponse(Path(__file__).parent / "static" / "retrace.png", media_type="image/png")


@app.get("/android-qr.svg", include_in_schema=False)
def android_qr() -> FileResponse:
    return FileResponse(Path(__file__).parent / "static" / "android-qr.svg", media_type="image/svg+xml")


@app.get("/reset-password", include_in_schema=False)
def reset_password_page() -> FileResponse:
    return FileResponse(Path(__file__).parent / "static" / "reset-password.html")


@app.get("/video-render/{job_id}", include_in_schema=False)
def video_render_page(job_id: str) -> FileResponse:
    return FileResponse(Path(__file__).parent / "static" / "video-render.html")
