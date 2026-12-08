"""Idempotent integrity event ingest — batch-optimized + quiz grading on submit."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import get_db, require_roles
from app.db.models import ExamSession, IntegrityEvent, Question
from app.modules.schemas import EventBatch, SyncResult

router = APIRouter(prefix="/sync", tags=["sync"])

ALLOWED_TYPES = frozenset(
    {
        "gesture_risk",
        "gaze_away",
        "multi_face",
        "no_face",
        "app_violation",
        "android_env_anomaly",
        "android_snapshot",
        "heartbeat",
        "submit",
    }
)

_SOFT_RISK_TYPES = frozenset({"heartbeat", "submit", "android_snapshot"})


def _grade_submit(db: Session, session: ExamSession, answers: dict) -> None:
    """Score answers against question.correct_index and persist Pass/Fail."""
    from app.db.models import Exam
    from app.modules.grading import apply_score_result

    rows = list(db.scalars(select(Question).where(Question.exam_id == session.exam_id)).all())
    if not rows:
        session.quiz_score = 0
        session.quiz_max_score = 0
        session.quiz_percent = 0.0
        exam = db.get(Exam, session.exam_id)
        apply_score_result(session, exam)
        return
    correct = 0
    max_pts = 0
    for q in rows:
        pts = int(q.points or 1)
        max_pts += pts
        chosen = answers.get(q.id)
        if chosen is None:
            chosen = answers.get(str(q.id))
        try:
            if chosen is not None and int(chosen) == int(q.correct_index):
                correct += pts
        except (TypeError, ValueError):
            continue
    session.quiz_score = correct
    session.quiz_max_score = max_pts
    session.quiz_percent = round((100.0 * correct / max_pts), 1) if max_pts else 0.0
    exam = db.get(Exam, session.exam_id)
    apply_score_result(session, exam)


@router.post("/events", response_model=SyncResult, status_code=status.HTTP_202_ACCEPTED)
def sync_events(
    body: EventBatch,
    db: Session = Depends(get_db),
    claims: dict = Depends(require_roles("student", "admin")),
) -> SyncResult:
    session = db.get(ExamSession, body.session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if session.student_id != claims["sub"] and claims.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Forbidden")

    rejected = 0
    candidates: list[dict] = []
    seen_ids: set[str] = set()
    submit_payload: dict | None = None

    for event in body.events:
        if event.type not in ALLOWED_TYPES:
            rejected += 1
            continue
        if event.event_id in seen_ids:
            continue
        seen_ids.add(event.event_id)
        if event.type == "submit":
            submit_payload = event.payload or {}
        candidates.append(
            {
                "id": str(uuid.uuid4()),
                "session_id": body.session_id,
                "event_id": event.event_id,
                "type": event.type,
                "ts": event.ts,
                "severity": event.severity,
                "payload_json": json.dumps(event.payload, separators=(",", ":")),
            }
        )

    if not candidates:
        return SyncResult(accepted=0, duplicates=0, rejected=rejected)

    existing = set(
        db.scalars(
            select(IntegrityEvent.event_id).where(
                IntegrityEvent.session_id == body.session_id,
                IntegrityEvent.event_id.in_([c["event_id"] for c in candidates]),
            )
        ).all()
    )
    duplicates = len(existing)
    to_insert = [c for c in candidates if c["event_id"] not in existing]

    if to_insert:
        db_url = get_settings().database_url
        if db_url.startswith("sqlite"):
            stmt = sqlite_insert(IntegrityEvent).values(to_insert)
            stmt = stmt.on_conflict_do_nothing(index_elements=["session_id", "event_id"])
            db.execute(stmt)
        elif "postgres" in db_url:
            from sqlalchemy.dialects.postgresql import insert as pg_insert

            stmt = pg_insert(IntegrityEvent).values(to_insert)
            stmt = stmt.on_conflict_do_nothing(index_elements=["session_id", "event_id"])
            db.execute(stmt)
        else:
            db.bulk_insert_mappings(IntegrityEvent, to_insert)

    # Only grade the first real submit — ignore retries that would overwrite the score.
    if submit_payload is not None and session.status != "submitted":
        session.status = "submitted"
        session.submitted_at = datetime.now(UTC)
        answers = submit_payload.get("answers") or {}
        if isinstance(answers, dict):
            _grade_submit(db, session, answers)
        name = str(submit_payload.get("student_name") or "").strip()
        if name and not (getattr(session, "display_name", None) or "").strip():
            session.display_name = name[:200]

    if to_insert:
        risk_sevs = [c["severity"] for c in to_insert if c["type"] not in _SOFT_RISK_TYPES]
        if risk_sevs:
            peak = max(risk_sevs)
            if peak > float(session.last_risk_score or 0):
                session.last_risk_score = peak
        for c in to_insert:
            try:
                payload = json.loads(c["payload_json"] or "{}")
            except Exception:
                continue
            name = str(payload.get("student_name") or "").strip()
            if name and not (getattr(session, "display_name", None) or "").strip():
                session.display_name = name[:200]
            if payload.get("android_paired") is True:
                session.android_paired = True
            if c["type"] == "heartbeat" and payload.get("source") == "android_paired":
                session.android_paired = True

    db.commit()
    return SyncResult(accepted=len(to_insert), duplicates=duplicates, rejected=rejected)
