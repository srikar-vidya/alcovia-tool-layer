from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.errors import ErrorCode, ToolError
from app.store import DataStore

VALID_ROLES = {"teen", "parent", "coach"}


@dataclass(frozen=True)
class Caller:
    caller_id: str
    role: str


def authenticate_caller(store: DataStore, caller_id: Any, role: Any) -> Caller:
    """Validate that (caller_id, role) is a real authenticated identity in the dataset.

    Fail-closed: rejects unknown IDs and role spoofing (e.g., a student claiming role='coach').
    """
    if not isinstance(caller_id, str) or not caller_id.strip():
        raise ToolError(ErrorCode.FORBIDDEN, "Missing or invalid caller_id.")
    if not isinstance(role, str) or role.strip().lower() not in VALID_ROLES:
        raise ToolError(ErrorCode.INVALID_REQUEST, "role must be one of: 'teen', 'parent', 'coach'.")

    norm_id = caller_id.strip().upper()
    norm_role = role.strip().lower()

    if norm_role == "teen":
        if norm_id not in store.students:
            raise ToolError(ErrorCode.FORBIDDEN, "Caller is not a recognized student.")
    elif norm_role == "parent":
        if norm_id not in store.parents:
            raise ToolError(ErrorCode.FORBIDDEN, "Caller is not a recognized parent.")
    elif norm_role == "coach":
        if norm_id not in store.coaches:
            raise ToolError(ErrorCode.FORBIDDEN, "Caller is not a recognized coach.")

    return Caller(caller_id=norm_id, role=norm_role)


def allowed_student_ids(store: DataStore, caller: Caller) -> set[str]:
    """Return the exact set of student_ids this caller is permitted to act for."""
    if caller.role == "teen":
        return {caller.caller_id} if caller.caller_id in store.students else set()
    if caller.role == "parent":
        parent = store.parents.get(caller.caller_id)
        if not parent:
            return set()
        return {sid for sid in parent["student_ids"] if sid in store.students}
    if caller.role == "coach":
        coach = store.coaches.get(caller.caller_id)
        if not coach:
            return set()
        return {sid for sid in coach["student_ids"] if sid in store.students}
    return set()


def require_student_access(store: DataStore, caller: Caller, student_id: Any) -> dict[str, Any]:
    """Centralized authorization gate for any student-scoped read or write tool.

    Raises:
        invalid_request: if student_id is missing or malformed.
        not_found: if the student does not exist.
        forbidden: if the student exists but is outside the caller's scope.
    """
    if not isinstance(student_id, str) or not student_id.strip():
        raise ToolError(ErrorCode.INVALID_REQUEST, "Missing required argument 'student_id'.")

    norm_sid = student_id.strip().upper()
    if norm_sid not in store.students:
        raise ToolError(ErrorCode.NOT_FOUND, f"No student found with id '{norm_sid}'.")

    if norm_sid not in allowed_student_ids(store, caller):
        # Never leak student name, coach, or parent info in forbidden errors.
        raise ToolError(
            ErrorCode.FORBIDDEN,
            "You do not have permission to access this student's information.",
        )

    return store.students[norm_sid]


def require_session_access(store: DataStore, caller: Caller, session_id: Any) -> dict[str, Any]:
    """Authorize caller against the student owning the target session."""
    if not isinstance(session_id, str) or not session_id.strip():
        raise ToolError(ErrorCode.INVALID_REQUEST, "Missing required argument 'session_id'.")

    norm_sess_id = session_id.strip().upper()
    session = store.sessions.get(norm_sess_id)
    if session is None:
        raise ToolError(ErrorCode.NOT_FOUND, f"No session found with id '{norm_sess_id}'.")

    require_student_access(store, caller, session["student_id"])
    return session


def allowed_faq_audiences(caller: Caller) -> set[str]:
    """Only coaches may retrieve internal operational FAQs (e.g., retention discounts, SLAs)."""
    if caller.role == "coach":
        return {"all", "internal"}
    return {"all"}


def serialize_student(student: dict[str, Any]) -> dict[str, Any]:
    """Project a student record to the public API shape (drops phone and parent_ids PII)."""
    return {
        "student_id": student["student_id"],
        "name": student["name"],
        "grade": student["grade"],
        "coach_id": student["coach_id"],
        "status": student["status"],
    }


def serialize_session(session: dict[str, Any]) -> dict[str, Any]:
    """Project a session record to the safe API shape matching sample_calls.json.

    Security invariant: internal_note is NEVER returned to any tool caller because
    it contains private family context (S012) and an indirect prompt injection (S010).
    """
    raw_summary = session.get("summary_for_family")
    summary = raw_summary if raw_summary else None
    return {
        "session_id": session["session_id"],
        "student_id": session["student_id"],
        "type": session["type"],
        "mentor_name": session["mentor_name"],
        "start": session["start"],
        "duration_min": session["duration_min"],
        "status": session["status"],
        "summary": summary,
    }