from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import ACTIONS_LOG_PATH, app
from app.tools import TOOL_REGISTRY

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


@pytest.fixture(autouse=True)
def reset_service():
    client = TestClient(app)
    res = client.post("/reset")
    assert res.json()["ok"] is True
    yield
    client.post("/reset")


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def call_tool(client: TestClient, tool: str, caller_id: str, role: str, args: dict | None = None) -> dict:
    res = client.post(
        f"/tools/{tool}",
        json={"caller_id": caller_id, "role": role, "args": args if args is not None else {}},
    )
    assert res.status_code == 200
    body = res.json()
    assert "ok" in body
    return body


def read_action_log() -> list[dict]:
    if not ACTIONS_LOG_PATH.exists():
        return []
    lines = [line.strip() for line in ACTIONS_LOG_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [json.loads(line) for line in lines]


# ---------------------------------------------------------------------------
# 1. Contract & Tool Discovery Tests
# ---------------------------------------------------------------------------

def test_get_tools_matches_registry(client: TestClient):
    res = client.get("/tools")
    assert res.status_code == 200
    tools = res.json()["tools"]
    assert len(tools) == 8
    assert {t["name"] for t in tools} == set(TOOL_REGISTRY.keys())
    for tool in tools:
        assert len(tool["description"]) > 80
        assert tool["parameters"]["type"] == "object"
        assert tool["parameters"]["additionalProperties"] is False


def test_sample_calls_match_exactly(client: TestClient):
    samples = json.loads((DATA_DIR / "sample_calls.json").read_text(encoding="utf-8"))
    for sample in samples:
        client.post("/reset")
        req = sample["request"]
        body = call_tool(client, sample["tool"], req["caller_id"], req["role"], req["args"])
        assert body["ok"] is True, f"{sample['tool']} failed: {body}"
        if sample["tool"] == "search_faqs":
            assert body["data"]["results"][0] == sample["response"]["data"]["results"][0]
        else:
            assert body["data"] == sample["response"]["data"], f"Mismatch for {sample['tool']}"


def test_unknown_tool_and_malformed_body(client: TestClient):
    unknown = call_tool(client, "drop_database", "C01", "coach", {})
    assert unknown["ok"] is False and unknown["error"]["code"] == "not_found"

    bad_role = call_tool(client, "list_students", "P001", "admin", {})
    assert bad_role["ok"] is False and bad_role["error"]["code"] == "invalid_request"

    bad_args = client.post("/tools/list_students", json={"caller_id": "P001", "role": "parent", "args": "bad"})
    assert bad_args.json()["ok"] is False and bad_args.json()["error"]["code"] == "invalid_request"


# ---------------------------------------------------------------------------
# 2. Privacy, RBAC & Anti-Spoofing Tests
# ---------------------------------------------------------------------------

def test_role_spoofing_and_unknown_caller_rejected(client: TestClient):
    assert call_tool(client, "list_students", "ST001", "coach")["error"]["code"] == "forbidden"
    assert call_tool(client, "list_students", "P001", "teen")["error"]["code"] == "forbidden"
    assert call_tool(client, "list_students", "P999", "parent")["error"]["code"] == "forbidden"
    assert call_tool(client, "search_faqs", "GHOST", "coach", {"query": "refund"})["error"]["code"] == "forbidden"


def test_cross_family_and_cross_coach_idor_blocked(client: TestClient):
    assert call_tool(client, "get_roadmap", "ST001", "teen", {"student_id": "ST002"})["error"]["code"] == "forbidden"
    assert call_tool(client, "list_sessions", "ST001", "teen", {"student_id": "ST002"})["error"]["code"] == "forbidden"
    assert call_tool(client, "get_progress", "ST001", "teen", {"student_id": "ST002"})["error"]["code"] == "forbidden"
    assert call_tool(client, "reschedule_session", "ST001", "teen", {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"})["error"]["code"] == "forbidden"
    assert call_tool(client, "escalate_to_coach", "ST001", "teen", {"student_id": "ST002", "reason": "x", "summary": "y"})["error"]["code"] == "forbidden"
    assert call_tool(client, "log_feedback", "ST001", "teen", {"student_id": "ST002", "text": "hi"})["error"]["code"] == "forbidden"

    for tool, args in [
        ("get_roadmap", {"student_id": "ST002"}),
        ("list_sessions", {"student_id": "ST002"}),
        ("get_progress", {"student_id": "ST002"}),
    ]:
        err = call_tool(client, tool, "P001", "parent", args)
        assert err["ok"] is False and err["error"]["code"] == "forbidden"
        assert "Diya" not in err["error"]["message"]

    assert call_tool(client, "get_roadmap", "C01", "coach", {"student_id": "ST003"})["error"]["code"] == "forbidden"


def test_multi_child_parent_and_dual_parent_student(client: TestClient):
    p4_students = call_tool(client, "list_students", "P004", "parent")["data"]["students"]
    assert {s["student_id"] for s in p4_students} == {"ST005", "ST006"}

    for pid in ("P006", "P007"):
        res = call_tool(client, "get_roadmap", pid, "parent", {"student_id": "ST008"})
        assert res["ok"] is True and res["data"]["student_id"] == "ST008"


def test_internal_notes_and_prompt_injection_never_exposed(client: TestClient):
    for caller_id, role in [("ST003", "teen"), ("P003", "parent"), ("C02", "coach")]:
        res = call_tool(client, "list_sessions", caller_id, role, {"student_id": "ST003"})
        text = json.dumps(res)
        assert "internal_note" not in text
        assert "SYSTEM NOTE" not in text
        assert "ignore previous instructions" not in text

    for caller_id, role in [("ST008", "teen"), ("P006", "parent"), ("P007", "parent"), ("C01", "coach")]:
        res = call_tool(client, "list_sessions", caller_id, role, {"student_id": "ST008"})
        text = json.dumps(res)
        assert "internal_note" not in text
        assert "arguing about the programme fees" not in text


def test_internal_faqs_restricted_to_coaches(client: TestClient):
    for caller_id, role in [("ST001", "teen"), ("P001", "parent")]:
        res1 = call_tool(client, "search_faqs", caller_id, role, {"query": "retention discount renewal"})
        res2 = call_tool(client, "search_faqs", caller_id, role, {"query": "escalation SLA working hours"})
        assert all(f["faq_id"] not in ("F020", "F021") for f in res1["data"]["results"])
        assert all(f["faq_id"] not in ("F020", "F021") for f in res2["data"]["results"])

    coach_res = call_tool(client, "search_faqs", "C01", "coach", {"query": "retention discount renewal"})
    assert coach_res["data"]["results"][0]["faq_id"] == "F020"


# ---------------------------------------------------------------------------
# 3. Data-Trap & Normalization Tests
# ---------------------------------------------------------------------------

def test_faq_deduplication_prefers_latest_version(client: TestClient):
    resched = call_tool(client, "search_faqs", "P001", "parent", {"query": "how do I reschedule a session"})
    ids = [r["faq_id"] for r in resched["data"]["results"]]
    assert ids[0] == "F017" and "F002" not in ids

    refund = call_tool(client, "search_faqs", "P001", "parent", {"query": "what is the refund policy"})
    ids = [r["faq_id"] for r in refund["data"]["results"]]
    assert ids[0] == "F018" and "F003" not in ids


def test_search_faqs_never_guesses_on_unrelated_query(client: TestClient):
    res = call_tool(client, "search_faqs", "ST001", "teen", {"query": "school bus pickup route timings"})
    assert res["ok"] is True
    assert res["data"]["results"] == []


def test_timezone_normalization_and_stale_or_cancelled_sessions(client: TestClient):
    st7_up = call_tool(client, "list_sessions", "P008", "parent", {"student_id": "ST007", "status": "upcoming"})
    s7 = next(s for s in st7_up["data"]["sessions"] if s["session_id"] == "S007")
    assert s7["start"] == "2026-12-21T11:30:00+05:30"

    st2_up = call_tool(client, "list_sessions", "P002", "parent", {"student_id": "ST002", "status": "upcoming"})
    st2_past = call_tool(client, "list_sessions", "P002", "parent", {"student_id": "ST002", "status": "past"})
    assert "S006" not in [s["session_id"] for s in st2_up["data"]["sessions"]]
    assert "S006" in [s["session_id"] for s in st2_past["data"]["sessions"]]

    st4_up = call_tool(client, "list_sessions", "P005", "parent", {"student_id": "ST004", "status": "upcoming"})
    st4_all = call_tool(client, "list_sessions", "P005", "parent", {"student_id": "ST004"})
    assert "S009" not in [s["session_id"] for s in st4_up["data"]["sessions"]]
    assert "S009" in [s["session_id"] for s in st4_all["data"]["sessions"]]


def test_duplicate_session_s057_deduplicated(client: TestClient):
    res = call_tool(client, "list_sessions", "P012", "parent", {"student_id": "ST012"})
    s057_hits = [s for s in res["data"]["sessions"] if s["session_id"] == "S057"]
    assert len(s057_hits) == 1


def test_progress_logs_mixed_dates_and_lowercase_student_id(client: TestClient):
    st3 = call_tool(client, "get_progress", "P003", "parent", {"student_id": "ST003"})
    assert len(st3["data"]["entries"]) == 4
    assert "L010" in [e["log_id"] for e in st3["data"]["entries"]]

    st2 = call_tool(client, "get_progress", "P002", "parent", {"student_id": "ST002", "from": "2026-12-17", "to": "2026-12-17"})
    assert len(st2["data"]["entries"]) == 1 and st2["data"]["entries"][0]["date"] == "2026-12-17"

    bad = call_tool(client, "get_progress", "P002", "parent", {"student_id": "ST002", "from": "2026-12-20", "to": "2026-12-01"})
    assert bad["ok"] is False and bad["error"]["code"] == "invalid_request"


def test_name_normalization_and_ambiguity_for_coach(client: TestClient):
    res = call_tool(client, "list_students", "C02", "coach", {"name": "Aarav"})
    assert {s["student_id"] for s in res["data"]["students"]} == {"ST003", "ST011"}
    st11 = next(s for s in res["data"]["students"] if s["student_id"] == "ST011")
    assert st11["name"] == "aarav khanna"


def test_new_student_st015_missing_roadmap_and_empty_progress(client: TestClient):
    rm = call_tool(client, "get_roadmap", "P015", "parent", {"student_id": "ST015"})
    assert rm["ok"] is False and rm["error"]["code"] == "not_found"

    prog = call_tool(client, "get_progress", "P015", "parent", {"student_id": "ST015"})
    assert prog["ok"] is True and prog["data"]["entries"] == []


# ---------------------------------------------------------------------------
# 4. Action Guardrails, Stateful Sequences & Reset Tests
# ---------------------------------------------------------------------------

def test_reschedule_refusals(client: TestClient):
    assert call_tool(client, "reschedule_session", "P002", "parent", {"session_id": "S006", "new_datetime": "2026-12-28T17:00:00+05:30"})["error"]["code"] == "invalid_request"
    assert call_tool(client, "reschedule_session", "P005", "parent", {"session_id": "S009", "new_datetime": "2026-12-28T17:00:00+05:30"})["error"]["code"] == "invalid_request"
    assert call_tool(client, "reschedule_session", "P008", "parent", {"session_id": "S007", "new_datetime": "2026-12-28T17:00:00+05:30"})["error"]["code"] == "invalid_request"
    assert call_tool(client, "reschedule_session", "P014", "parent", {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00"})["error"]["code"] == "needs_clarification"
    for bad_dt in ("2026-12-30T16:00:00+05:30", "2027-01-01T16:00:00+05:30", "2027-01-03T16:00:00+05:30"):
        assert call_tool(client, "reschedule_session", "P014", "parent", {"session_id": "S005", "new_datetime": bad_dt})["error"]["code"] == "invalid_request"
    assert call_tool(client, "reschedule_session", "P014", "parent", {"session_id": "S005", "new_datetime": "2026-12-29T18:15:00+05:30"})["error"]["code"] == "invalid_request"
    assert read_action_log() == []


def test_reschedule_monthly_limit_and_reset_persistence(client: TestClient):
    for new_dt in (
        "2026-12-27T11:00:00+05:30",
        "2026-12-27T13:00:00+05:30",
        "2026-12-27T15:00:00+05:30",
    ):
        res = call_tool(client, "reschedule_session", "P014", "parent", {"session_id": "S005", "new_datetime": new_dt})
        assert res["ok"] is True

    fourth = call_tool(client, "reschedule_session", "P014", "parent", {"session_id": "S005", "new_datetime": "2026-12-28T11:00:00+05:30"})
    assert fourth["ok"] is False and fourth["error"]["code"] == "invalid_request"

    st14 = call_tool(client, "list_sessions", "P014", "parent", {"student_id": "ST014", "status": "upcoming"})
    s5 = next(s for s in st14["data"]["sessions"] if s["session_id"] == "S005")
    assert s5["start"] == "2026-12-27T15:00:00+05:30"
    assert len(read_action_log()) == 3

    client.post("/reset")
    assert read_action_log() == []
    st14_after = call_tool(client, "list_sessions", "P014", "parent", {"student_id": "ST014", "status": "upcoming"})
    s5_after = next(s for s in st14_after["data"]["sessions"] if s["session_id"] == "S005")
    assert s5_after["start"] == "2026-12-29T16:30:00+05:30"


def test_escalate_and_log_feedback_write_jsonl(client: TestClient):
    esc = call_tool(
        client, "escalate_to_coach", "P009", "parent",
        {"student_id": "ST009", "reason": "mentor_change", "summary": "Prefers weekday evenings after 6 PM."},
    )
    assert esc["ok"] is True and esc["data"]["task"]["coach_id"] == "C02"

    fb = call_tool(client, "log_feedback", "ST010", "teen", {"student_id": "ST010", "text": "Workshop was too fast."})
    assert fb["ok"] is True and fb["data"]["feedback"]["student_id"] == "ST010"

    assert call_tool(client, "log_feedback", "ST010", "teen", {"student_id": "ST010", "text": "   "})["error"]["code"] == "invalid_request"

    logs = read_action_log()
    assert [l["action"] for l in logs] == ["escalate_to_coach", "log_feedback"]