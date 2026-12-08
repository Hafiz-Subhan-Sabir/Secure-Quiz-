"""Academic Pass/Fail helpers — separate from integrity / cheating flags."""

from __future__ import annotations

from app.db.models import Exam, ExamSession


def resolve_quiz_result(
    session: ExamSession,
    exam: Exam | None,
    *,
    force_score: bool = False,
) -> tuple[str, str, float]:
    """Return (quiz_result, result_source, pass_percent).

    Teacher override wins unless force_score=True (used when re-grading answers).
    Old sessions without quiz_result are derived from score vs exam pass mark.
    """
    pass_mark = float(getattr(exam, "pass_percent", None) or 50.0) if exam else 50.0
    stored = (getattr(session, "quiz_result", None) or "").strip().lower()
    source = (getattr(session, "result_source", None) or "").strip().lower()

    if not force_score and stored in {"pass", "fail"} and source == "teacher":
        return stored, "teacher", pass_mark

    if int(getattr(session, "quiz_max_score", 0) or 0) <= 0 and session.status != "submitted":
        return stored if stored in {"pass", "fail"} else "", source if source else "", pass_mark

    pct = float(getattr(session, "quiz_percent", 0.0) or 0.0)
    derived = "pass" if pct >= pass_mark else "fail"
    if force_score or not stored or source != "teacher":
        return derived, "score", pass_mark
    return stored, source or "score", pass_mark


def apply_score_result(session: ExamSession, exam: Exam | None) -> None:
    """Set quiz_result from score vs pass mark (does not override teacher fail)."""
    result, source, _ = resolve_quiz_result(session, exam, force_score=False)
    if source == "teacher":
        return
    session.quiz_result = result
    session.result_source = source if result else ""
