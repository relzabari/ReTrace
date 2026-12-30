import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from geoalchemy2.functions import ST_AsGeoJSON, ST_MakePoint, ST_SetSRID
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.access import (
    exercise_access,
    exercise_scope,
    participant_access,
    participant_scope,
    session_access,
)
from app.core.auth import get_current_user, require_admin, require_manager
from app.db.session import get_db
from app.models.models import (
    AppUser,
    DeviceSession,
    Exercise,
    ExerciseMember,
    ExerciseEvent,
    ExerciseStatus,
    LocationPoint,
    Participant,
    UserRole,
)
from app.schemas.api import (
    BulkExerciseAccessGrant,
    DeviceSessionCreate,
    DemoExerciseCreate,
    ExerciseAccessGrant,
    EventCreate,
    ExerciseCreate,
    ExerciseUpdate,
    LocationBatch,
    ParticipantCreate,
    WebEventCreate,
)
from app.services.demo_exercise import (
    create_demo_exercise,
    reconstruct_demo_config,
    update_demo_exercise,
)

router = APIRouter(prefix="/api/v1")
PARTICIPANT_ROLES = {"רבשץ", "כיתת כוננות", "חמל", "מנהל תרגיל"}
USER_PARTICIPANT_ROLES = {"כיתת כוננות", "חמל"}
CLOSING_GRACE_PERIOD = timedelta(minutes=2)


def maybe_complete_exercise(db: Session, exercise: Exercise) -> bool:
    if exercise.status != ExerciseStatus.ENDING:
        return False
    unfinished_sessions = db.scalar(
        select(func.count(DeviceSession.id)).where(
            DeviceSession.exercise_id == exercise.id,
            DeviceSession.ended_at.is_(None),
        )
    )
    closing_started_at = exercise.closing_started_at or datetime.now(timezone.utc)
    grace_expired = (
        datetime.now(timezone.utc) >= closing_started_at + CLOSING_GRACE_PERIOD
    )
    if unfinished_sessions == 0 or grace_expired:
        exercise.status = ExerciseStatus.COMPLETED
        return True
    return False


def validate_event_time(occurred_at: datetime, exercise_created_at: datetime) -> None:
    if occurred_at.tzinfo is None or occurred_at.utcoffset() is None:
        raise HTTPException(422, "Event time must include a timezone")
    event_time = occurred_at.astimezone(timezone.utc)
    created_at = exercise_created_at.astimezone(timezone.utc)
    now = datetime.now(timezone.utc)
    if event_time < created_at:
        raise HTTPException(422, "Event time cannot be earlier than exercise creation")
    if event_time > now:
        raise HTTPException(422, "Event time cannot be later than the current time")


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.post(
    "/exercises",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_manager)],
)
def create_exercise(
    payload: ExerciseCreate,
    current_user: AppUser = Depends(require_manager),
    db: Session = Depends(get_db),
):
    exercise = Exercise(name=payload.name, timezone=payload.timezone)
    db.add(exercise)
    db.flush()
    db.add(ExerciseMember(exercise_id=exercise.id, user_id=current_user.id))
    db.commit()
    db.refresh(exercise)
    return {
        "id": exercise.id,
        "name": exercise.name,
        "status": exercise.status,
        "isDemo": exercise.is_demo,
        "createdAt": exercise.created_at,
    }


@router.post(
    "/demo-exercises",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
def create_demo_exercise_route(
    payload: DemoExerciseCreate,
    current_user: AppUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    try:
        return create_demo_exercise(db, payload, current_user)
    except ValueError as error:
        db.rollback()
        raise HTTPException(422, str(error)) from error


@router.get("/demo-exercises/{exercise_id}")
def get_demo_exercise_definition(
    exercise_id: uuid.UUID,
    current_user: AppUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    exercise = exercise_access(db, exercise_id, current_user, manage=True)
    if not exercise.is_demo:
        raise HTTPException(409, "Exercise is not a demo exercise")
    if exercise.demo_config is None:
        try:
            exercise.demo_config = reconstruct_demo_config(db, exercise)
            db.commit()
        except ValueError as error:
            db.rollback()
            raise HTTPException(409, str(error)) from error
    return {"id": exercise.id, "config": exercise.demo_config}


@router.patch("/demo-exercises/{exercise_id}")
def update_demo_exercise_route(
    exercise_id: uuid.UUID,
    payload: DemoExerciseCreate,
    current_user: AppUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    exercise = exercise_access(db, exercise_id, current_user, manage=True)
    try:
        return update_demo_exercise(db, exercise, payload, current_user)
    except ValueError as error:
        db.rollback()
        raise HTTPException(422, str(error)) from error


@router.get("/exercises", dependencies=[Depends(get_current_user)])
def list_exercises(
    current_user: AppUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    exercises = db.scalars(
        select(Exercise)
        .where(exercise_scope(current_user))
        .order_by(Exercise.created_at.desc())
    ).all()
    statuses_changed = False
    for exercise in exercises:
        statuses_changed = maybe_complete_exercise(db, exercise) or statuses_changed
    if statuses_changed:
        db.commit()
    return {
        "items": [
            {
                "id": e.id,
                "name": e.name,
                "status": e.status,
                "isDemo": e.is_demo,
                "timezone": e.timezone,
                "actualStart": e.actual_start,
                "createdAt": e.created_at,
            }
            for e in exercises
        ]
    }


@router.get("/exercises/{exercise_id}", dependencies=[Depends(get_current_user)])
def get_exercise(
    exercise_id: uuid.UUID,
    current_user: AppUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    exercise = exercise_access(db, exercise_id, current_user)
    if maybe_complete_exercise(db, exercise):
        db.commit()
    return {
        "id": exercise.id,
        "name": exercise.name,
        "status": exercise.status,
        "isDemo": exercise.is_demo,
        "timezone": exercise.timezone,
        "actualStart": exercise.actual_start,
        "createdAt": exercise.created_at,
    }


@router.patch("/exercises/{exercise_id}", dependencies=[Depends(require_manager)])
def update_exercise(
    exercise_id: uuid.UUID,
    payload: ExerciseUpdate,
    current_user: AppUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    exercise = exercise_access(db, exercise_id, current_user)
    exercise.name = payload.name.strip()
    db.commit()
    db.refresh(exercise)
    return {"id": exercise.id, "name": exercise.name, "status": exercise.status}


@router.delete(
    "/exercises/{exercise_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_admin)],
)
def delete_exercise(
    exercise_id: uuid.UUID,
    current_user: AppUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    exercise = exercise_access(db, exercise_id, current_user)
    db.delete(exercise)
    db.commit()


@router.post(
    "/exercises/{exercise_id}/participants",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(get_current_user)],
)
def add_participant(
    exercise_id: uuid.UUID,
    payload: ParticipantCreate,
    current_user: AppUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    exercise = exercise_access(db, exercise_id, current_user)
    if exercise.status in (ExerciseStatus.ENDING, ExerciseStatus.COMPLETED):
        raise HTTPException(409, "Exercise is closed")
    if exercise.status == ExerciseStatus.DRAFT and current_user.role == UserRole.USER:
        raise HTTPException(403, "A user can only join an active exercise")
    if payload.role not in PARTICIPANT_ROLES:
        raise HTTPException(422, "Unknown participant role")
    if (
        current_user.role == UserRole.USER
        and payload.role not in USER_PARTICIPANT_ROLES
    ):
        raise HTTPException(
            403, "This participant role is not allowed for a USER account"
        )
    participant = Participant(
        exercise_id=exercise_id, user_id=current_user.id, **payload.model_dump()
    )
    db.add(participant)
    db.commit()
    db.refresh(participant)
    return {
        "id": participant.id,
        "exerciseId": exercise_id,
        "displayName": participant.display_name,
        "callsign": participant.callsign,
        "role": participant.role,
        "trackingMode": participant.tracking_mode,
    }


@router.get(
    "/exercises/{exercise_id}/participants", dependencies=[Depends(get_current_user)]
)
def list_participants(
    exercise_id: uuid.UUID,
    current_user: AppUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    exercise = exercise_access(db, exercise_id, current_user)
    participants = db.scalars(
        select(Participant)
        .where(Participant.exercise_id == exercise_id, participant_scope(current_user))
        .order_by(Participant.display_name)
    ).all()
    return {
        "items": [
            {
                "id": p.id,
                "userId": p.user_id if current_user.role != UserRole.USER else None,
                "displayName": p.display_name,
                "callsign": p.callsign,
                "role": p.role,
                "trackingMode": p.tracking_mode,
            }
            for p in participants
        ]
    }


@router.post(
    "/exercises/{exercise_id}/device-sessions",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(get_current_user)],
)
def create_device_session(
    exercise_id: uuid.UUID,
    payload: DeviceSessionCreate,
    current_user: AppUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    exercise = exercise_access(db, exercise_id, current_user)
    if exercise.status in (ExerciseStatus.ENDING, ExerciseStatus.COMPLETED):
        raise HTTPException(409, "Exercise is closed")
    if exercise.status == ExerciseStatus.DRAFT and current_user.role == UserRole.USER:
        raise HTTPException(403, "A user can only join an active exercise")
    participant = participant_access(
        db, exercise_id, payload.participant_id, current_user, write=True
    )
    session = DeviceSession(
        exercise_id=exercise_id,
        participant_id=payload.participant_id,
        device_id=payload.device_id,
        clock_offset_ms=payload.clock_offset_ms,
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return {
        "deviceSessionId": session.id,
        "exerciseId": exercise_id,
        "participantId": session.participant_id,
    }


@router.post("/exercises/{exercise_id}/start", dependencies=[Depends(require_manager)])
def start_exercise(
    exercise_id: uuid.UUID,
    current_user: AppUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    exercise = exercise_access(db, exercise_id, current_user)
    if exercise.status != ExerciseStatus.DRAFT:
        raise HTTPException(409, "Only a draft exercise can be started")
    exercise.status = ExerciseStatus.ACTIVE
    exercise.actual_start = datetime.now(timezone.utc)
    db.commit()
    return {
        "exerciseId": exercise.id,
        "status": exercise.status,
        "actualStart": exercise.actual_start,
    }


@router.post("/exercises/{exercise_id}/close", dependencies=[Depends(require_manager)])
def close_exercise(
    exercise_id: uuid.UUID,
    current_user: AppUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    exercise = exercise_access(db, exercise_id, current_user)
    if exercise.status != ExerciseStatus.ACTIVE:
        raise HTTPException(409, "Only an active exercise can be closed")
    exercise.status = ExerciseStatus.ENDING
    exercise.closing_started_at = datetime.now(timezone.utc)
    maybe_complete_exercise(db, exercise)
    db.commit()
    return {"exerciseId": exercise.id, "status": exercise.status}


@router.post(
    "/exercises/{exercise_id}/device-sessions/{device_session_id}/finish",
    dependencies=[Depends(get_current_user)],
)
def finish_device_session(
    exercise_id: uuid.UUID,
    device_session_id: uuid.UUID,
    current_user: AppUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    exercise = exercise_access(db, exercise_id, current_user)
    device_session = session_access(db, exercise_id, device_session_id, current_user)
    if exercise.status not in (ExerciseStatus.ENDING, ExerciseStatus.COMPLETED):
        raise HTTPException(409, "Exercise is not closing")
    if device_session.ended_at is None:
        device_session.ended_at = datetime.now(timezone.utc)
    maybe_complete_exercise(db, exercise)
    db.commit()
    return {"exerciseId": exercise.id, "status": exercise.status}


@router.post(
    "/exercises/{exercise_id}/locations/batch", dependencies=[Depends(get_current_user)]
)
def upload_locations(
    exercise_id: uuid.UUID,
    payload: LocationBatch,
    current_user: AppUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    exercise = exercise_access(db, exercise_id, current_user)
    if maybe_complete_exercise(db, exercise):
        db.commit()
    if exercise.status not in (ExerciseStatus.ACTIVE, ExerciseStatus.ENDING):
        raise HTTPException(409, "Exercise is not active")

    device_session = session_access(
        db, exercise_id, payload.device_session_id, current_user
    )

    rows = []
    for p in payload.points:
        rows.append(
            {
                "exercise_id": exercise_id,
                "participant_id": device_session.participant_id,
                "device_session_id": device_session.id,
                "sequence_number": p.sequence,
                "captured_at": p.captured_at,
                "location": ST_SetSRID(ST_MakePoint(p.longitude, p.latitude), 4326),
                "horizontal_accuracy": p.horizontal_accuracy,
                "speed": p.speed,
                "heading": p.heading,
                "battery_level": p.battery_level,
            }
        )

    stmt = (
        insert(LocationPoint)
        .values(rows)
        .on_conflict_do_nothing(constraint="uq_device_sequence")
        .returning(LocationPoint.sequence_number)
    )
    accepted_sequences = list(db.scalars(stmt))
    db.commit()

    return {
        "accepted": len(accepted_sequences),
        "duplicates": len(payload.points) - len(accepted_sequences),
        "highestAcceptedSequence": max(
            (p.sequence for p in payload.points), default=None
        ),
        "serverTime": datetime.now(timezone.utc),
    }


@router.post(
    "/exercises/{exercise_id}/events",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(get_current_user)],
)
def create_event(
    exercise_id: uuid.UUID,
    payload: EventCreate,
    current_user: AppUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    exercise = exercise_access(db, exercise_id, current_user)
    if exercise.status != ExerciseStatus.ACTIVE:
        raise HTTPException(409, "Exercise is not active")
    validate_event_time(payload.occurred_at, exercise.created_at)

    device_session = session_access(
        db, exercise_id, payload.device_session_id, current_user
    )
    participant = db.get(Participant, device_session.participant_id)
    if not participant:
        raise HTTPException(404, "Participant not found in exercise")

    event = ExerciseEvent(
        exercise_id=exercise_id,
        participant_id=participant.id,
        device_session_id=device_session.id,
        occurred_at=payload.occurred_at,
        location=ST_SetSRID(ST_MakePoint(payload.longitude, payload.latitude), 4326),
        reporter_name=participant.display_name,
        reporter_role=participant.role,
        description=payload.description.strip(),
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    return {
        "id": event.id,
        "exerciseId": exercise_id,
        "occurredAt": event.occurred_at,
        "latitude": payload.latitude,
        "longitude": payload.longitude,
        "reporterName": event.reporter_name,
        "reporterRole": event.reporter_role,
        "description": event.description,
    }


@router.post(
    "/exercises/{exercise_id}/events/web",
    status_code=status.HTTP_201_CREATED,
)
def create_web_event(
    exercise_id: uuid.UUID,
    payload: WebEventCreate,
    current_user: AppUser = Depends(require_manager),
    db: Session = Depends(get_db),
):
    description = payload.description.strip()
    if not description:
        raise HTTPException(422, "Event description cannot be blank")
    exercise = exercise_access(db, exercise_id, current_user)
    if exercise.status != ExerciseStatus.ACTIVE:
        raise HTTPException(409, "Exercise is not active")
    validate_event_time(payload.occurred_at, exercise.created_at)
    event = ExerciseEvent(
        exercise_id=exercise_id,
        participant_id=None,
        device_session_id=None,
        occurred_at=payload.occurred_at,
        location=ST_SetSRID(ST_MakePoint(payload.longitude, payload.latitude), 4326),
        reporter_name=current_user.email,
        reporter_role=current_user.role.value,
        description=description,
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    return {
        "id": event.id,
        "exerciseId": exercise_id,
        "participantId": None,
        "occurredAt": event.occurred_at,
        "latitude": payload.latitude,
        "longitude": payload.longitude,
        "reporterName": event.reporter_name,
        "reporterRole": event.reporter_role,
        "description": event.description,
    }


@router.get("/exercises/{exercise_id}/events", dependencies=[Depends(get_current_user)])
def list_events(
    exercise_id: uuid.UUID,
    current_user: AppUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    exercise = exercise_access(db, exercise_id, current_user)

    rows = db.execute(
        select(
            ExerciseEvent.id,
            ExerciseEvent.participant_id,
            ExerciseEvent.occurred_at,
            ExerciseEvent.reporter_name,
            ExerciseEvent.reporter_role,
            ExerciseEvent.description,
            ST_AsGeoJSON(ExerciseEvent.location).label("geojson"),
        )
        .where(
            ExerciseEvent.exercise_id == exercise_id,
            (
                ExerciseEvent.participant_id.in_(
                    select(Participant.id).where(
                        Participant.exercise_id == exercise_id,
                        participant_scope(current_user),
                    )
                )
                if current_user.role == UserRole.USER
                else True
            ),
        )
        .order_by(ExerciseEvent.occurred_at)
    ).all()

    import json

    items = []
    for row in rows:
        geometry = json.loads(row.geojson)
        longitude, latitude = geometry["coordinates"][:2]
        items.append(
            {
                "id": row.id,
                "participantId": row.participant_id,
                "occurredAt": row.occurred_at,
                "latitude": latitude,
                "longitude": longitude,
                "reporterName": row.reporter_name,
                "reporterRole": row.reporter_role,
                "description": row.description,
            }
        )
    return {"items": items}


@router.get(
    "/exercises/{exercise_id}/tracks/{participant_id}",
    dependencies=[Depends(get_current_user)],
)
def get_track(
    exercise_id: uuid.UUID,
    participant_id: uuid.UUID,
    current_user: AppUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    participant = participant_access(db, exercise_id, participant_id, current_user)

    rows = db.execute(
        select(
            LocationPoint.sequence_number,
            LocationPoint.captured_at,
            LocationPoint.horizontal_accuracy,
            LocationPoint.speed,
            LocationPoint.heading,
            ST_AsGeoJSON(LocationPoint.location).label("geojson"),
        )
        .where(
            LocationPoint.exercise_id == exercise_id,
            LocationPoint.participant_id == participant_id,
        )
        .order_by(LocationPoint.captured_at)
    ).all()

    import json

    points = []
    for row in rows:
        geometry = json.loads(row.geojson)
        longitude, latitude = geometry["coordinates"][:2]
        points.append(
            {
                "sequence": row.sequence_number,
                "capturedAt": row.captured_at,
                "latitude": latitude,
                "longitude": longitude,
                "accuracy": row.horizontal_accuracy,
                "speed": row.speed,
                "heading": row.heading,
            }
        )

    return {
        "participantId": participant_id,
        "displayName": participant.display_name,
        "count": len(points),
        "points": points,
    }


@router.get(
    "/exercises/{exercise_id}/map-bootstrap", dependencies=[Depends(get_current_user)]
)
def map_bootstrap(
    exercise_id: uuid.UUID,
    current_user: AppUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    exercise = exercise_access(db, exercise_id, current_user)
    if maybe_complete_exercise(db, exercise):
        db.commit()

    participants = db.scalars(
        select(Participant)
        .where(Participant.exercise_id == exercise_id, participant_scope(current_user))
        .order_by(Participant.display_name)
    ).all()

    counts = dict(
        db.execute(
            select(LocationPoint.participant_id, func.count(LocationPoint.id))
            .where(
                LocationPoint.exercise_id == exercise_id,
                LocationPoint.participant_id.in_(
                    select(Participant.id).where(
                        Participant.exercise_id == exercise_id,
                        participant_scope(current_user),
                    )
                ),
            )
            .group_by(LocationPoint.participant_id)
        ).all()
    )

    return {
        "exercise": {
            "id": exercise.id,
            "name": exercise.name,
            "status": exercise.status,
            "isDemo": exercise.is_demo,
            "actualStart": exercise.actual_start,
            "createdAt": exercise.created_at,
        },
        "participants": [
            {
                "id": p.id,
                "userId": p.user_id if current_user.role != UserRole.USER else None,
                "displayName": p.display_name,
                "callsign": p.callsign,
                "role": p.role,
                "trackingMode": p.tracking_mode,
                "pointCount": counts.get(p.id, 0),
            }
            for p in participants
        ],
    }


@router.get("/exercises/{exercise_id}/access")
def list_exercise_access(
    exercise_id: uuid.UUID,
    current_user: AppUser = Depends(require_manager),
    db: Session = Depends(get_db),
):
    exercise_access(db, exercise_id, current_user, manage=True)
    users = db.scalars(
        select(AppUser)
        .join(ExerciseMember, ExerciseMember.user_id == AppUser.id)
        .where(ExerciseMember.exercise_id == exercise_id)
        .order_by(AppUser.email)
    ).all()
    return {
        "items": [
            {"id": user.id, "email": user.email, "role": user.role} for user in users
        ]
    }


@router.get("/exercises/{exercise_id}/access/candidates")
def exercise_access_candidates(
    exercise_id: uuid.UUID,
    current_user: AppUser = Depends(require_manager),
    db: Session = Depends(get_db),
):
    exercise = exercise_access(db, exercise_id, current_user, manage=True)
    members = select(ExerciseMember.user_id).where(ExerciseMember.exercise_id == exercise_id)
    rows = db.execute(
        select(AppUser.id, AppUser.email, AppUser.id.in_(members) | (AppUser.role == UserRole.ADMIN))
        .where(AppUser.is_active.is_(True))
        .order_by(AppUser.email)
    )
    return {
        "exerciseName": exercise.name,
        "items": [
            {"id": uid, "email": email, "hasAccess": has_access}
            for uid, email, has_access in rows
        ],
    }


@router.post("/exercises/{exercise_id}/access/bulk")
def grant_bulk_exercise_access(
    exercise_id: uuid.UUID,
    payload: BulkExerciseAccessGrant,
    current_user: AppUser = Depends(require_manager),
    db: Session = Depends(get_db),
):
    exercise_access(db, exercise_id, current_user, manage=True)
    accounts = db.execute(
        select(AppUser.id, AppUser.role)
        .where(AppUser.id.in_(payload.user_ids), AppUser.is_active.is_(True))
        .with_for_update()
    ).all()
    if len(accounts) != len(payload.user_ids):
        raise HTTPException(409, "One or more accounts are no longer available")
    values = [
        {"exercise_id": exercise_id, "user_id": uid}
        for uid, role in accounts if role != UserRole.ADMIN
    ]
    if values:
        db.execute(insert(ExerciseMember).values(values).on_conflict_do_nothing())
        db.commit()
    return {"ok": True}


@router.post("/exercises/{exercise_id}/access")
def grant_exercise_access(
    exercise_id: uuid.UUID,
    payload: ExerciseAccessGrant,
    current_user: AppUser = Depends(require_manager),
    db: Session = Depends(get_db),
):
    exercise_access(db, exercise_id, current_user, manage=True)
    target = db.scalar(
        select(AppUser).where(AppUser.email == payload.email.strip().lower())
    )
    if target is None or not target.is_active:
        raise HTTPException(404, "Active user not found")
    participant = None
    if payload.participant_id is not None:
        participant = db.scalar(
            select(Participant)
            .where(Participant.id == payload.participant_id)
            .with_for_update()
        )
        if participant is None or participant.exercise_id != exercise_id:
            raise HTTPException(404, "Participant not found in exercise")
        if participant.user_id is not None and participant.user_id != target.id:
            raise HTTPException(409, "Participant already belongs to another user")
    if db.get(ExerciseMember, (exercise_id, target.id)) is None:
        db.add(ExerciseMember(exercise_id=exercise_id, user_id=target.id))
    if participant is not None:
        participant.user_id = target.id
    db.commit()
    return {"userId": target.id, "email": target.email}


@router.delete("/exercises/{exercise_id}/access/{user_id}", status_code=204)
def revoke_exercise_access(
    exercise_id: uuid.UUID,
    user_id: uuid.UUID,
    current_user: AppUser = Depends(require_manager),
    db: Session = Depends(get_db),
):
    exercise_access(db, exercise_id, current_user, manage=True)
    if user_id == current_user.id:
        raise HTTPException(409, "You cannot revoke your own exercise access")
    member = db.get(ExerciseMember, (exercise_id, user_id))
    if member is not None:
        db.delete(member)
        db.commit()
