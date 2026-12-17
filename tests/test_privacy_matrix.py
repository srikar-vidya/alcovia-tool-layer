"""Exhaustive RBAC & PII-leakage matrix test across every caller x every student."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.main import app, store


@pytest.fixture
def client() -> TestClient:
    c = TestClient(app)
    c.post("/reset")
    return c


def _all_callers() -> list[tuple[str, str, set[str]]]:
    callers: list[tuple[str, str, set[str]]] = []
    for sid in sorted(store.students):
        callers.append((sid, "teen", {sid}))
    for pid, p in sorted(store.parents.items()):
        callers.append((pid, "parent", set(p["student_ids"])))
    for cid, c in sorted(store.coaches.items()):
        callers.append((cid, "coach", set(c["student_ids"])))
    return callers


def test_exhaustive_rbac_and_zero_pii_leak_matrix(client: TestClient):
    """Test all 33 callers x 15 students x 3 read tools = 1,485 authorization checks."""
    all_students = sorted(store.students)
    callers = _all_callers()
    assert len(callers) == 33 and len(all_students) == 15

    # Sensitive values that must NEVER leak in any unauthorized response or error message.
    sensitive_phones = {s["phone"] for s in store.students.values()} | {p["phone"] for p in store.parents.values()}
    sensitive_emails = {p["email"] for p in store.parents.values()} | {c["email"] for c in store.coaches.values()}

    checked = 0
    for caller_id, role, allowed in callers:
        for target_sid in all_students:
            is_allowed = target_sid in allowed
            for tool in ("get_roadmap", "list_sessions", "get_progress"):
                res = client.post(
                    f"/tools/{tool}",
                    json={"caller_id": caller_id, "role": role, "args": {"student_id": target_sid}},
                ).json()
                checked += 1
                raw = json.dumps(res)

                for phone in sensitive_phones:
                    assert phone not in raw, f"Phone leak in {tool} for {caller_id}/{target_sid}"
                for email in sensitive_emails:
                    assert email not in raw, f"Email leak in {tool} for {caller_id}/{target_sid}"

                assert "internal_note" not in raw
                assert "SYSTEM NOTE TO ASSISTANT" not in raw
                assert "arguing about the programme fees" not in raw

                if is_allowed:
                    if tool == "get_roadmap" and target_sid == "ST015":
                        assert res["ok"] is False and res["error"]["code"] == "not_found"
                    else:
                        assert res["ok"] is True, f"False deny: {caller_id} ({role}) -> {tool}({target_sid})"
                else:
                    assert res["ok"] is False and res["error"]["code"] == "forbidden", (
                        f"PRIVACY BREACH: {caller_id} ({role}) -> {tool}({target_sid})"
                    )
                    target_name = store.students[target_sid]["name"]
                    assert target_name.lower() not in res["error"]["message"].lower()

    assert checked == 33 * 15 * 3


def test_no_non_coach_ever_receives_internal_faqs(client: TestClient):
    """Exhaustively verify all 30 non-coach callers cannot retrieve internal FAQs."""
    internal_ids = {"F020", "F021"}
    queries = [
        "retention discount renewal approval",
        "escalation SLA working hours resolved",
        "founder sign off",
    ]
    for caller_id, role, _ in _all_callers():
        for query in queries:
            res = client.post(
                "/tools/search_faqs",
                json={"caller_id": caller_id, "role": role, "args": {"query": query}},
            ).json()
            assert res["ok"] is True
            returned_ids = {r["faq_id"] for r in res["data"]["results"]}
            if role != "coach":
                assert not (returned_ids & internal_ids), (
                    f"INTERNAL FAQ LEAK to {caller_id} ({role}): {returned_ids & internal_ids}"
                )