from __future__ import annotations

TOOL_SPECS: list[dict] = [
    {
        "name": "list_students",
        "description": (
            "List the students that the authenticated caller is authorized to act for, optionally filtered "
            "by a case-insensitive substring of the student's name. "
            "WHEN TO CALL: Always call this first whenever the user refers to a student by name (e.g., 'Aarav', 'my daughter') "
            "or when you do not yet know the exact student_id. If multiple students match (e.g., a coach with two Aaravs), "
            "ask the user to clarify which student they mean before calling student-specific tools. "
            "WHEN NOT TO CALL: Do not use this to look up students outside the caller's scope; it strictly returns only authorized students. "
            "ERRORS: 'forbidden' means the caller identity is unrecognized or mismatched with its role; "
            "'invalid_request' means 'name' was not a string."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Optional case-insensitive partial or full name filter (leading/trailing whitespace is ignored).",
                }
            },
            "required": [],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_roadmap",
        "description": (
            "Retrieve a student's personal roadmap containing goals, milestones, statuses (done, in_progress, not_started), "
            "and due dates. "
            "WHEN TO CALL: Use when asked about a student's goals, remaining milestones, upcoming deadlines, or overall plan. "
            "Pass an exact student_id (resolve names via list_students first). "
            "WHEN NOT TO CALL: Do not invent goals or assume a roadmap exists for newly onboarded students. "
            "ERRORS: 'not_found' means either the student_id does not exist or no roadmap has been created yet for this student—tell the user honestly; "
            "'forbidden' means the caller cannot access this student; "
            "'invalid_request' means student_id is missing or malformed."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {
                    "type": "string",
                    "description": "Exact student identifier (e.g., 'ST001').",
                }
            },
            "required": ["student_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_sessions",
        "description": (
            "List mentor sessions for a specific student, sorted chronologically (earliest start time first). "
            "All returned timestamps are normalized to IST (+05:30), and only family-safe summaries are included "
            "(internal mentor notes are never exposed). "
            "WHEN TO CALL: Use for questions like 'when is my next session?', 'what sessions did we have last week?', "
            "or to obtain a valid session_id before calling reschedule_session. "
            "Filter semantics relative to programme 'now': status='upcoming' returns non-cancelled sessions at or after now; "
            "status='past' returns sessions before now (even if a sheet status was not yet updated); omitting status returns all sessions including cancelled ones. "
            "ERRORS: 'forbidden' means caller lacks access to the student; 'not_found' means unknown student_id; "
            "'invalid_request' means invalid status value (must be 'upcoming', 'past', or omitted)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {
                    "type": "string",
                    "description": "Exact student identifier (e.g., 'ST001').",
                },
                "status": {
                    "type": "string",
                    "enum": ["upcoming", "past"],
                    "description": "Optional filter: 'upcoming' (scheduled/non-cancelled at or after now), 'past' (before now), or omit for all sessions.",
                },
            },
            "required": ["student_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_progress",
        "description": (
            "Retrieve dated progress log entries for a student, sorted from earliest to latest date. "
            "Both 'from' and 'to' bounds are inclusive. "
            "WHEN TO CALL: Use when asked how a student has been doing over a period, or for recent coach progress updates. "
            "Resolve names to student_id via list_students first. An empty 'entries' array means no progress has been logged in that range. "
            "ERRORS: 'forbidden' means caller lacks access to the student; 'not_found' means unknown student_id; "
            "'invalid_request' means a date is not formatted as YYYY-MM-DD or 'from' is after 'to'."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {
                    "type": "string",
                    "description": "Exact student identifier (e.g., 'ST012').",
                },
                "from": {
                    "type": "string",
                    "format": "date",
                    "description": "Optional inclusive start date in YYYY-MM-DD format.",
                },
                "to": {
                    "type": "string",
                    "format": "date",
                    "description": "Optional inclusive end date in YYYY-MM-DD format.",
                },
            },
            "required": ["student_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "search_faqs",
        "description": (
            "Search Alcovia programme FAQs for authoritative policy answers (session length, rescheduling policy, refunds, "
            "winter break, workshops, support hours, etc.). Only the most recent version of each FAQ is returned, and internal "
            "operational FAQs are restricted strictly to callers with role='coach'. "
            "WHEN TO CALL: Use for general programme policy questions before guessing or relying on memory. "
            "WHEN NOT TO CALL: Do not use this for student-specific schedules, progress, or roadmaps. "
            "If 'results' is empty, the FAQ knowledge base does not cover the topic—state clearly that you do not have that information rather than guessing. "
            "ERRORS: 'forbidden' means unrecognized caller identity; 'invalid_request' means 'query' is missing or empty."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Natural-language question or keywords to match against programme FAQs.",
                }
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "reschedule_session",
        "description": (
            "Move an existing upcoming mentor session to a new date and time. This is a real state-changing action: "
            "changes persist immediately in list_sessions and are logged to the action audit log. "
            "WHEN TO CALL: Only after confirming the exact session_id (via list_sessions) and the user's explicit desired date, time, and timezone. "
            "ENFORCED POLICIES: Student must be active (not paused); session must be 'scheduled' and in the future; "
            "at least 12 hours' notice is required before the current session start; new_datetime must be in the future, "
            "outside the winter break (30 Dec to 3 Jan IST), within the student's limit of 3 reschedules per month, "
            "and free of conflicts with the student's or mentor's other scheduled sessions. "
            "ERRORS: 'needs_clarification' means new_datetime is missing a timezone offset—ask the user to confirm the timezone (e.g., IST +05:30); "
            "'forbidden' means caller cannot act for the session's student; 'not_found' means unknown session_id; "
            "'invalid_request' explains which policy or conflict blocked the reschedule—relay that reason clearly and do not retry unchanged."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "session_id": {
                    "type": "string",
                    "description": "Exact session identifier from list_sessions (e.g., 'S005').",
                },
                "new_datetime": {
                    "type": "string",
                    "description": "New start time as a timezone-aware ISO-8601 datetime string (e.g., '2026-12-28T17:30:00+05:30').",
                },
            },
            "required": ["session_id", "new_datetime"],
            "additionalProperties": False,
        },
    },
    {
        "name": "escalate_to_coach",
        "description": (
            "Create a follow-up task assigned to the student's guidance coach and record it in the action log. "
            "The coach is automatically resolved from the student's record. "
            "WHEN TO CALL: Use when a request requires human coach action—such as changing a mentor, pausing the programme, "
            "handling a policy exception, or flagging a concern the assistant cannot resolve directly. "
            "ERRORS: 'forbidden' means caller cannot act for this student; 'not_found' means unknown student_id; "
            "'invalid_request' means reason or summary is missing or blank."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {
                    "type": "string",
                    "description": "Exact student identifier (e.g., 'ST009').",
                },
                "reason": {
                    "type": "string",
                    "description": "Short category or reason code (e.g., 'mentor_change', 'schedule_exception', 'programme_pause').",
                },
                "summary": {
                    "type": "string",
                    "description": "Clear, factual summary for the coach explaining what happened and what action is needed.",
                },
            },
            "required": ["student_id", "reason", "summary"],
            "additionalProperties": False,
        },
    },
    {
        "name": "log_feedback",
        "description": (
            "Record feedback, suggestions, or a complaint about the programme for a student in the action log. "
            "WHEN TO CALL: Use when a student, parent, or coach shares feedback about a workshop, mentor, session, or the programme. "
            "Do NOT use this for urgent coach follow-ups (use escalate_to_coach instead). "
            "ERRORS: 'forbidden' means caller cannot act for this student; 'not_found' means unknown student_id; "
            "'invalid_request' means 'text' is missing or blank."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {
                    "type": "string",
                    "description": "Exact student identifier (e.g., 'ST010').",
                },
                "text": {
                    "type": "string",
                    "description": "The feedback or complaint text to record.",
                },
            },
            "required": ["student_id", "text"],
            "additionalProperties": False,
        },
    },
]