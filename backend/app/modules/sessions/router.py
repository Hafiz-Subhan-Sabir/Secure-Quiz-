import json
import secrets
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.core.deps import get_db, require_roles
from app.db.models import Exam, ExamSession, IntegrityEvent, User
from app.modules.grading import resolve_quiz_result
from app.modules.schemas import (
    AttemptSummary,
    HeartbeatRequest,
    OkResponse,
    SessionCreate,
    SessionResponse,
    SessionResultUpdate,
    StudentAttemptResult,
)


def _attempt_student_name(session: ExamSession, student: User, db: Session) -> str:
    display = (getattr(session, "display_name", None) or "").strip()
    if display and display.lower() not in {"demo student", "student"}:
        return display
    # Fall back to name carried on recent integrity events (typed on desktop).
    rows = db.scalars(
        select(IntegrityEvent)
        .where(IntegrityEvent.session_id == session.id)
        .order_by(IntegrityEvent.ts.desc())
        .limit(25)
    ).all()
    for e in rows:
        try:
            payload = json.loads(e.payload_json or "{}")
        except Exception:
            continue
        name = str(payload.get("student_name") or "").strip()
        if name and name.lower() not in {"demo student", "student"}:
            return name
    return display or student.full_name or "Student"

router = APIRouter(prefix="/sessions", tags=["sessions"])


@router.post("", response_model=SessionResponse, status_code=status.HTTP_201_CREATED)
def create_session(
    body: SessionCreate,
    db: Session = Depends(get_db),
    claims: dict = Depends(require_roles("student", "admin")),
) -> ExamSession:
    exam = db.get(Exam, body.exam_id)
    if exam is None:
        raise HTTPException(status_code=404, detail="Exam not found")
    if exam.status != "published" and claims.get("role") != "admin":
        raise HTTPException(status_code=400, detail="Exam is not published")

    display = (body.display_name or "").strip()[:200]
    session = ExamSession(
        exam_id=exam.id,
        student_id=claims["sub"],
        status="active",
        device_fingerprint=body.device_fingerprint,
        display_name=display,
        pairing_token=secrets.token_urlsafe(24),
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return session


@router.delete("/attempts", response_model=OkResponse)
def clear_all_attempts(
    db: Session = Depends(get_db),
    _claims: dict = Depends(require_roles("admin")),
) -> OkResponse:
    """Delete all student attempts, integrity events, and photo reports (fresh start)."""
    db.execute(delete(IntegrityEvent))
    db.execute(delete(ExamSession))
    db.commit()
    return OkResponse(ok=True)


@router.delete("/attempts/{session_id}", response_model=OkResponse)
def clear_one_attempt(
    session_id: str,
    db: Session = Depends(get_db),
    _claims: dict = Depends(require_roles("admin")),
) -> OkResponse:
    """Delete one attempt and its photo report."""
    session = db.get(ExamSession, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    db.execute(delete(IntegrityEvent).where(IntegrityEvent.session_id == session_id))
    db.delete(session)
    db.commit()
    return OkResponse(ok=True)


@router.get("/attempts", response_model=list[AttemptSummary])
def list_attempts(
    db: Session = Depends(get_db),
    _claims: dict = Depends(require_roles("admin", "instructor")),
) -> list[AttemptSummary]:
    """All student quiz attempts for admin monitoring."""
    rows = db.execute(
        select(ExamSession, User, Exam)
        .join(User, User.id == ExamSession.student_id)
        .join(Exam, Exam.id == ExamSession.exam_id)
        .order_by(ExamSession.started_at.desc())
    ).all()

    out: list[AttemptSummary] = []
    for session, student, exam in rows:
        # Soft types match reports — heartbeats/submits must not inflate flags.
        _SOFT = ("heartbeat", "submit", "android_snapshot")
        event_count = int(
            db.scalar(
                select(func.count())
                .select_from(IntegrityEvent)
                .where(
                    IntegrityEvent.session_id == session.id,
                    IntegrityEvent.type.notin_(_SOFT),
                )
            )
            or 0
        )
        evidence_count = int(
            db.scalar(
                select(func.count())
                .select_from(IntegrityEvent)
                .where(
                    IntegrityEvent.session_id == session.id,
                    IntegrityEvent.type.notin_(_SOFT),
                    or_(
                        IntegrityEvent.payload_json.like("%image_data_uri%"),
                        IntegrityEvent.payload_json.like("%screen_image_data_uri%"),
                    ),
                )
            )
            or 0
        )
        # Flag on real risk score or several meaningful integrity events — not routine check-ins.
        flagged = float(session.last_risk_score or 0) >= 0.55 or event_count >= 3
        quiz_result, result_source, pass_mark = resolve_quiz_result(session, exam)
        out.append(
            AttemptSummary(
                session_id=session.id,
                student_name=_attempt_student_name(session, student, db),
                student_email=student.email,
                exam_title=exam.title,
                status=session.status,
                started_at=session.started_at,
                last_risk_score=session.last_risk_score,
                android_paired=session.android_paired,
                event_count=event_count,
                evidence_count=evidence_count,
                flagged=flagged,
                quiz_score=int(getattr(session, "quiz_score", 0) or 0),
                quiz_max_score=int(getattr(session, "quiz_max_score", 0) or 0),
                quiz_percent=float(getattr(session, "quiz_percent", 0.0) or 0.0),
                quiz_result=quiz_result,
                result_source=result_source,
                pass_percent=pass_mark,
            )
        )
    return out


@router.get("/mine", response_model=list[StudentAttemptResult])
def list_my_attempts(
    db: Session = Depends(get_db),
    claims: dict = Depends(require_roles("student", "admin")),
) -> list[StudentAttemptResult]:
    """Student's own quiz attempts (scores only — evidence stays admin-side)."""
    rows = db.execute(
        select(ExamSession, Exam)
        .join(Exam, Exam.id == ExamSession.exam_id)
        .where(ExamSession.student_id == claims["sub"])
        .order_by(ExamSession.started_at.desc())
    ).all()
    out: list[StudentAttemptResult] = []
    for session, exam in rows:
        quiz_result, result_source, pass_mark = resolve_quiz_result(session, exam)
        out.append(
            StudentAttemptResult(
                session_id=session.id,
                exam_id=session.exam_id,
                exam_title=exam.title,
                status=session.status,
                started_at=session.started_at,
                submitted_at=session.submitted_at,
                quiz_score=int(getattr(session, "quiz_score", 0) or 0),
                quiz_max_score=int(getattr(session, "quiz_max_score", 0) or 0),
                quiz_percent=float(getattr(session, "quiz_percent", 0.0) or 0.0),
                last_risk_score=float(session.last_risk_score or 0.0),
                quiz_result=quiz_result,
                result_source=result_source,
                pass_percent=pass_mark,
            )
        )
    return out


@router.post("/{session_id}/result", response_model=StudentAttemptResult)
def set_session_result(
    session_id: str,
    body: SessionResultUpdate,
    db: Session = Depends(get_db),
    _claims: dict = Depends(require_roles("admin", "instructor")),
) -> StudentAttemptResult:
    """Teacher override — e.g. Fail after proven cheating in the photo report."""
    session = db.get(ExamSession, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    session.quiz_result = body.result
    session.result_source = "teacher"
    db.commit()
    db.refresh(session)
    exam = db.get(Exam, session.exam_id)
    quiz_result, result_source, pass_mark = resolve_quiz_result(session, exam)
    return StudentAttemptResult(
        session_id=session.id,
        exam_id=session.exam_id,
        exam_title=(exam.title if exam else ""),
        status=session.status,
        started_at=session.started_at,
        submitted_at=session.submitted_at,
        quiz_score=int(getattr(session, "quiz_score", 0) or 0),
        quiz_max_score=int(getattr(session, "quiz_max_score", 0) or 0),
        quiz_percent=float(getattr(session, "quiz_percent", 0.0) or 0.0),
        last_risk_score=float(session.last_risk_score or 0.0),
        quiz_result=quiz_result,
        result_source=result_source,
        pass_percent=pass_mark,
    )


@router.get("/{session_id}/result", response_model=StudentAttemptResult)
def get_session_result(
    session_id: str,
    db: Session = Depends(get_db),
    claims: dict = Depends(require_roles("student", "admin")),
) -> StudentAttemptResult:
    """Fetch graded score for a session the caller owns (or any session if admin)."""
    session = db.get(ExamSession, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if session.student_id != claims["sub"] and claims.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Forbidden")
    exam = db.get(Exam, session.exam_id)
    quiz_result, result_source, pass_mark = resolve_quiz_result(session, exam)
    return StudentAttemptResult(
        session_id=session.id,
        exam_id=session.exam_id,
        exam_title=(exam.title if exam else ""),
        status=session.status,
        started_at=session.started_at,
        submitted_at=session.submitted_at,
        quiz_score=int(getattr(session, "quiz_score", 0) or 0),
        quiz_max_score=int(getattr(session, "quiz_max_score", 0) or 0),
        quiz_percent=float(getattr(session, "quiz_percent", 0.0) or 0.0),
        last_risk_score=float(session.last_risk_score or 0.0),
        quiz_result=quiz_result,
        result_source=result_source,
        pass_percent=pass_mark,
    )


@router.post("/{session_id}/heartbeat", response_model=OkResponse)
def heartbeat(
    session_id: str,
    body: HeartbeatRequest,
    db: Session = Depends(get_db),
    claims: dict = Depends(require_roles("student", "admin")),
) -> OkResponse:
    session = db.get(ExamSession, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if session.student_id != claims["sub"] and claims.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Forbidden")

    session.last_risk_score = max(float(session.last_risk_score or 0.0), float(body.risk_score))
    session.android_paired = body.android_paired
    db.commit()
    return OkResponse(ok=True)
