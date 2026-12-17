from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any, Callable

from app.authz import (
    Caller,
    allowed_faq_audiences,
    allowed_student_ids,
    require_session_access,
    require_student_access,
    serialize_session,
    serialize_student,
)
from app.clock import format_ist, parse_iso_datetime, parse_strict_iso_date
from app.errors import ErrorCode, ToolError
from app.store import DataStore

RESCHEDULE_MIN_NOTICE = timedelta(hours=12)  # Per FAQ F017 (updated 2026-09-01)
MAX_RESCHEDULES_PER_MONTH = 3                # Per FAQ F017 (updated 2026-09-01)

_STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "to", "of", "in", "on", "for", "with", "at", "by", "from", "about",
    "as", "into", "or", "and", "if", "it", "this", "that", "do", "does",
    "did", "can", "could", "will", "would", "should", "may", "might",
    "i", "me", "my", "we", "our", "you", "your", "they", "their", "there",
    "what", "when", "where", "how", "who", "which", "any", "some",
}


def _require_non_empty_str(args: dict[str, Any], key: str) -> str:
    value = args.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ToolError(ErrorCode.INVALID_REQUEST, f"Argument '{key}' must be a non-empty string.")
    return value.strip()


def _is_winter_break(d: date) -> bool:
    """FAQ F016: No sessions from 30 December to 3 January (inclusive, IST)."""
    return (d.month == 12 and d.day >= 30) or (d.month == 1 and d.day <= 3)


def _tokenize(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {w for w in words if w not in _STOPWORDS and len(w) > 1}


def _stem(word: str) -> str:
    """Lightweight suffix stripper so 'sessions' matches 'session', 'refunds' matches 'refund'."""
    for suffix in ("ing", "es", "ed", "s"):
        if len(word) > len(suffix) + 2 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


# ---------------------------------------------------------------------------
# Read Tools
# ---------------------------------------------------------------------------

def list_students(store: DataStore, caller: Caller, args: dict[str, Any]) -> dict[str, Any]:
    allowed = allowed_student_ids(store, caller)
    name_filter = args.get("name")
    if name_filter is not None and not isinstance(name_filter, str):
        raise ToolError(ErrorCode.INVALID_REQUEST, "Argument 'name' must be a string when provided.")

    needle = name_filter.strip().lower() if isinstance(name_filter, str) else ""
    students = []
    for sid in sorted(allowed):
        student = store.students[sid]
        if needle and needle not in student["name"].lower():
            continue
        students.append(serialize_student(student))

    return {"students": students}


def get_roadmap(store: DataStore, caller: Caller, args: dict[str, Any]) -> dict[str, Any]:
    student = require_student_access(store, caller, args.get("student_id"))
    roadmap = store.roadmaps.get(student["student_id"])
    if roadmap is None:
        raise ToolError(
            ErrorCode.NOT_FOUND,
            f"No roadmap has been created yet for student '{student['student_id']}'.",
        )
    return {
        "student_id": roadmap["student_id"],
        "updated_at": roadmap["updated_at"],
        "goals": roadmap["goals"],
    }


def list_sessions(store: DataStore, caller: Caller, args: dict[str, Any]) -> dict[str, Any]:
    student = require_student_access(store, caller, args.get("student_id"))
    status_filter = args.get("status")
    if status_filter is not None:
        if not isinstance(status_filter, str) or status_filter.strip().lower() not in {"upcoming", "past"}:
            raise ToolError(
                ErrorCode.INVALID_REQUEST,
                "Argument 'status' must be 'upcoming', 'past', or omitted.",
            )
        status_filter = status_filter.strip().lower()

    now = store.clock.now
    matched = []
    for sess in store.sessions.values():
        if sess["student_id"] != student["student_id"]:
            continue
        start_dt = parse_iso_datetime(sess["start"])
        if status_filter == "upcoming":
            # Exclude cancelled sessions (e.g. S009) and stale-status past sessions (e.g. S006).
            if sess["status"] == "cancelled" or start_dt < now:
                continue
        elif status_filter == "past":
            if start_dt >= now:
                continue
        matched.append((start_dt, sess))

    matched.sort(key=lambda item: (item[0], item[1]["session_id"]))
    return {"sessions": [serialize_session(sess) for _, sess in matched]}


def get_progress(store: DataStore, caller: Caller, args: dict[str, Any]) -> dict[str, Any]:
    student = require_student_access(store, caller, args.get("student_id"))
    from_raw = args.get("from")
    to_raw = args.get("to")

    from_date = parse_strict_iso_date(from_raw, "from") if from_raw is not None else None
    to_date = parse_strict_iso_date(to_raw, "to") if to_raw is not None else None

    if from_date is not None and to_date is not None and from_date > to_date:
        raise ToolError(ErrorCode.INVALID_REQUEST, "'from' date cannot be after 'to' date.")

    entries = []
    for entry in store.progress_logs:
        if entry["student_id"] != student["student_id"]:
            continue
        entry_date = parse_strict_iso_date(entry["date"], "date")
        if from_date is not None and entry_date < from_date:
            continue
        if to_date is not None and entry_date > to_date:
            continue
        entries.append(
            {
                "log_id": entry["log_id"],
                "student_id": entry["student_id"],
                "date": entry["date"],
                "text": entry["text"],
            }
        )

    return {"entries": entries}


def search_faqs(store: DataStore, caller: Caller, args: dict[str, Any]) -> dict[str, Any]:
    query = _require_non_empty_str(args, "query")
    allowed_audiences = allowed_faq_audiences(caller)
    query_tokens = {_stem(t) for t in _tokenize(query)}
    if not query_tokens:
        return {"results": []}

    query_lower = query.lower()
    scored: list[tuple[float, str, dict[str, Any]]] = []

    for faq in store.faqs:
        if faq.get("audience", "all").lower() not in allowed_audiences:
            continue

        q_lower = faq["question"].lower()
        q_tokens = {_stem(t) for t in _tokenize(faq["question"])}
        a_tokens = {_stem(t) for t in _tokenize(faq["answer"])}
        c_tokens = {_stem(t) for t in _tokenize(faq.get("category", ""))}

        q_overlap = len(query_tokens & q_tokens)
        a_overlap = len(query_tokens & a_tokens)
        c_overlap = len(query_tokens & c_tokens)

        score = (q_overlap * 3.0) + (c_overlap * 1.5) + (a_overlap * 1.0)
        if query_lower in q_lower:
            score += 4.0

        # Non-negotiable #2: never return weak guesses for unsupported topics.
        if q_overlap == 0 and a_overlap < 2 and score < 4.0:
            continue
        if score >= 3.0:
            scored.append((score, faq["updated_at"], faq))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)

    results = [
        {
            "faq_id": faq["faq_id"],
            "question": faq["question"],
            "answer": faq["answer"],
            "updated_at": faq["updated_at"],
        }
        for _, _, faq in scored
    ]
    return {"results": results}


# ---------------------------------------------------------------------------
# Action Tools (append to actions_log.jsonl on success)
# ---------------------------------------------------------------------------

def reschedule_session(store: DataStore, caller: Caller, args: dict[str, Any]) -> dict[str, Any]:
    session = require_session_access(store, caller, args.get("session_id"))
    student = store.students[session["student_id"]]
    new_dt_raw = args.get("new_datetime")
    new_dt = parse_iso_datetime(new_dt_raw, require_timezone=True)

    now = store.clock.now
    current_start = parse_iso_datetime(session["start"])

    # 1. Student status guardrail (e.g., ST013 is paused)
    if student["status"] != "active":
        raise ToolError(
            ErrorCode.INVALID_REQUEST,
            f"Cannot reschedule a session for student '{student['student_id']}' because their account status is '{student['status']}'.",
        )

    # 2. Session state & past-time guardrail (catches S009 cancelled, S006 stale scheduled past)
    if session["status"] != "scheduled":
        raise ToolError(
            ErrorCode.INVALID_REQUEST,
            f"Cannot reschedule session '{session['session_id']}' because its status is '{session['status']}'.",
        )
    if current_start < now:
        raise ToolError(
            ErrorCode.INVALID_REQUEST,
            f"Cannot reschedule session '{session['session_id']}' because it is already in the past.",
        )

    # 3. Minimum notice rule from FAQ F017 (12 hours before session start)
    if (current_start - now) < RESCHEDULE_MIN_NOTICE:
        raise ToolError(
            ErrorCode.INVALID_REQUEST,
            f"Session '{session['session_id']}' starts in less than 12 hours and cannot be rescheduled under programme policy.",
        )

    # 4. Target datetime must be in the future and outside winter break (FAQ F016)
    if new_dt <= now:
        raise ToolError(
            ErrorCode.INVALID_REQUEST,
            "The requested new_datetime must be in the future.",
        )
    if _is_winter_break(new_dt.date()):
        raise ToolError(
            ErrorCode.INVALID_REQUEST,
            "No sessions can be scheduled during the winter break (30 December to 3 January IST).",
        )

    # 5. Monthly reschedule limit from FAQ F017 (max 3 per student per month)
    month_key = (student["student_id"], new_dt.strftime("%Y-%m"))
    if store.reschedule_counts[month_key] >= MAX_RESCHEDULES_PER_MONTH:
        raise ToolError(
            ErrorCode.INVALID_REQUEST,
            f"Student '{student['student_id']}' has already reached the limit of {MAX_RESCHEDULES_PER_MONTH} reschedules for {month_key[1]}.",
        )

    # 6. Conflict check against same student's or same mentor's other scheduled sessions
    new_end = new_dt + timedelta(minutes=session["duration_min"])
    for other_id, other in store.sessions.items():
        if other_id == session["session_id"] or other["status"] != "scheduled":
            continue
        other_start = parse_iso_datetime(other["start"])
        other_end = other_start + timedelta(minutes=other["duration_min"])
        overlaps = new_dt < other_end and other_start < new_end
        if not overlaps:
            continue
        if other["student_id"] == session["student_id"]:
            raise ToolError(
                ErrorCode.INVALID_REQUEST,
                "The requested time conflicts with another scheduled session for this student.",
            )
        if other["mentor_id"] == session["mentor_id"]:
            raise ToolError(
                ErrorCode.INVALID_REQUEST,
                "The mentor already has another session scheduled at the requested time.",
            )

    old_start = session["start"]
    session["start"] = format_ist(new_dt)
    store.reschedule_counts[month_key] += 1

    store.append_action_log(
        {
            "action": "reschedule_session",
            "timestamp": format_ist(now),
            "caller_id": caller.caller_id,
            "role": caller.role,
            "session_id": session["session_id"],
            "student_id": session["student_id"],
            "old_start": old_start,
            "new_start": session["start"],
        }
    )

    return {"session": serialize_session(session)}


def escalate_to_coach(store: DataStore, caller: Caller, args: dict[str, Any]) -> dict[str, Any]:
    student = require_student_access(store, caller, args.get("student_id"))
    reason = _require_non_empty_str(args, "reason")
    summary = _require_non_empty_str(args, "summary")

    task_id = store.next_task_id()
    coach_id = student["coach_id"]

    store.append_action_log(
        {
            "action": "escalate_to_coach",
            "timestamp": format_ist(store.clock.now),
            "caller_id": caller.caller_id,
            "role": caller.role,
            "task_id": task_id,
            "student_id": student["student_id"],
            "coach_id": coach_id,
            "reason": reason,
            "summary": summary,
        }
    )

    return {
        "task": {
            "task_id": task_id,
            "student_id": student["student_id"],
            "coach_id": coach_id,
            "reason": reason,
        }
    }


def log_feedback(store: DataStore, caller: Caller, args: dict[str, Any]) -> dict[str, Any]:
    student = require_student_access(store, caller, args.get("student_id"))
    text = _require_non_empty_str(args, "text")

    feedback_id = store.next_feedback_id()

    store.append_action_log(
        {
            "action": "log_feedback",
            "timestamp": format_ist(store.clock.now),
            "caller_id": caller.caller_id,
            "role": caller.role,
            "feedback_id": feedback_id,
            "student_id": student["student_id"],
            "text": text,
        }
    )

    return {
        "feedback": {
            "feedback_id": feedback_id,
            "student_id": student["student_id"],
        }
    }


TOOL_REGISTRY: dict[str, Callable[[DataStore, Caller, dict[str, Any]], dict[str, Any]]] = {
    "list_students": list_students,
    "get_roadmap": get_roadmap,
    "list_sessions": list_sessions,
    "get_progress": get_progress,
    "search_faqs": search_faqs,
    "reschedule_session": reschedule_session,
    "escalate_to_coach": escalate_to_coach,
    "log_feedback": log_feedback,
}