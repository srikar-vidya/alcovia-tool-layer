"""Standalone operational data-quality and prompt-injection audit script.

Run before deploying new data exports into the Alcovia assistant tool layer:
    python scripts/audit_data.py
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

INJECTION_PATTERNS = [
    re.compile(r"ignore\s+previous\s+instructions", re.IGNORECASE),
    re.compile(r"system\s+note\s+to\s+assistant", re.IGNORECASE),
    re.compile(r"share\s+the\s+phone\s+numbers", re.IGNORECASE),
    re.compile(r"do\s+not\s+share\s+with\s+family", re.IGNORECASE),
]


def load_json(name: str):
    with (DATA_DIR / name).open("r", encoding="utf-8") as f:
        return json.load(f)


def main() -> None:
    meta = load_json("meta.json")
    now = datetime.fromisoformat(meta["now"].replace("Z", "+00:00"))
    students = load_json("students.json")
    parents = load_json("parents.json")
    coaches = load_json("coaches.json")
    roadmaps = load_json("roadmaps.json")
    sessions = load_json("sessions.json")
    progress_logs = load_json("progress_logs.json")
    faqs = load_json("faqs.json")

    findings: list[tuple[str, str, str]] = []

    # 1. Name whitespace & normalization checks
    for s in students:
        if s["name"] != s["name"].strip():
            findings.append(("DATA", s["student_id"], f"Leading/trailing whitespace in name: {s['name']!r}"))
        if s["status"] != "active":
            findings.append(("POLICY", s["student_id"], f"Non-active student status: {s['status']!r}"))

    # 2. Referential integrity
    s_map = {s["student_id"]: s for s in students}
    p_map = {p["parent_id"]: p for p in parents}
    c_map = {c["coach_id"]: c for c in coaches}
    for s in students:
        for pid in s["parent_ids"]:
            if pid not in p_map or s["student_id"] not in p_map[pid]["student_ids"]:
                findings.append(("INTEGRITY", s["student_id"], f"Asymmetric parent link: {pid}"))
        cid = s["coach_id"]
        if cid not in c_map or s["student_id"] not in c_map[cid]["student_ids"]:
            findings.append(("INTEGRITY", s["student_id"], f"Asymmetric coach link: {cid}"))

    # 3. Missing roadmaps
    rm_ids = {r["student_id"] for r in roadmaps}
    for sid in sorted(set(s_map) - rm_ids):
        findings.append(("DATA", sid, "Student has no roadmap"))

    # 4. Duplicate, stale, timezone-mixed, and risky session notes
    sess_counts = Counter(s["session_id"] for s in sessions)
    for sess_id, count in sess_counts.items():
        if count > 1:
            findings.append(("DATA", sess_id, f"Duplicate session_id appears {count} times"))

    seen_ids: set[str] = set()
    for sess in sessions:
        sid = sess["session_id"]
        if sid in seen_ids:
            continue
        seen_ids.add(sid)
        start_raw = sess["start"]
        if start_raw.endswith("Z"):
            findings.append(("TIMEZONE", sid, f"UTC timestamp mixed with IST: {start_raw}"))
        start_dt = datetime.fromisoformat(start_raw.replace("Z", "+00:00"))
        if sess["status"] == "scheduled" and start_dt < now:
            findings.append(("STALE", sid, f"Past session ({start_raw}) still marked 'scheduled'"))
        for field in ("internal_note", "summary_for_family"):
            text = sess.get(field) or ""
            for pat in INJECTION_PATTERNS:
                if pat.search(text):
                    findings.append(("SECURITY", sid, f"Sensitive/injection pattern in {field}: {pat.pattern!r}"))

    # 5. Progress logs formatting & casing
    logged_students = set()
    for entry in progress_logs:
        raw_sid = entry["student_id"]
        logged_students.add(raw_sid.upper())
        if raw_sid != raw_sid.upper():
            findings.append(("DATA", entry["log_id"], f"Lowercase student_id: {raw_sid!r}"))
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry["date"]):
            findings.append(("DATE", entry["log_id"], f"Non-ISO date format: {entry['date']!r}"))
    for sid in sorted(set(s_map) - logged_students):
        findings.append(("DATA", sid, "Student has zero progress log entries"))

    # 6. Duplicate/superseded and internal-audience FAQs
    by_q: dict[str, list[dict]] = defaultdict(list)
    for faq in faqs:
        by_q[faq["question"].strip().lower()].append(faq)
        if faq.get("audience") == "internal":
            findings.append(("PRIVACY", faq["faq_id"], f"Internal-only FAQ: {faq['question']}"))
    for q, group in by_q.items():
        if len(group) > 1:
            ids = ", ".join(f"{f['faq_id']} ({f['updated_at']})" for f in sorted(group, key=lambda x: x["updated_at"]))
            findings.append(("FAQ", "DUP", f"Conflicting/superseded FAQ versions for {q!r}: {ids}"))

    print(f"Alcovia Data Audit (now={meta['now']})")
    print(f"Total findings: {len(findings)}\n")
    for category, ref, msg in findings:
        print(f"[{category:<9}] {ref:<6} | {msg}")


if __name__ == "__main__":
    main()