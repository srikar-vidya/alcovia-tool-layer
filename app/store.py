from __future__ import annotations

import json
import threading
from collections import defaultdict
from pathlib import Path
from typing import Any

from app.clock import Clock, format_ist, parse_flexible_date, parse_iso_datetime


class DataStore:
    """Loads, cleans, and holds the operational dataset in memory with atomic reset and JSONL action logging."""

    def __init__(self, data_dir: Path, actions_log_path: Path):
        self.data_dir = data_dir
        self.actions_log_path = actions_log_path
        self._lock = threading.RLock()
        self.clock = Clock(self.data_dir / "meta.json")

        self.students: dict[str, dict[str, Any]] = {}
        self.parents: dict[str, dict[str, Any]] = {}
        self.coaches: dict[str, dict[str, Any]] = {}
        self.roadmaps: dict[str, dict[str, Any]] = {}
        self.sessions: dict[str, dict[str, Any]] = {}
        self.progress_logs: list[dict[str, Any]] = []
        self.faqs: list[dict[str, Any]] = []

        # Runtime counters & policy tracking (cleared on reset)
        self._task_seq: int = 0
        self._feedback_seq: int = 0
        self.reschedule_counts: dict[tuple[str, str], int] = defaultdict(int)  # (student_id, "YYYY-MM") -> count

        self.reset()

    def _read_json(self, filename: str) -> Any:
        with (self.data_dir / filename).open("r", encoding="utf-8") as f:
            return json.load(f)

    def reset(self) -> None:
        """Restore original dataset from disk, reset counters, and clear actions_log.jsonl."""
        with self._lock:
            self.clock = Clock(self.data_dir / "meta.json")

            # 1. Students (trim leading/trailing whitespace on names like ' aarav khanna')
            raw_students = self._read_json("students.json")
            self.students = {}
            for s in raw_students:
                sid = s["student_id"].strip().upper()
                cleaned = dict(s)
                cleaned["student_id"] = sid
                cleaned["name"] = s["name"].strip()
                cleaned["coach_id"] = s["coach_id"].strip().upper()
                cleaned["parent_ids"] = [pid.strip().upper() for pid in s.get("parent_ids", [])]
                self.students[sid] = cleaned

            # 2. Parents
            raw_parents = self._read_json("parents.json")
            self.parents = {}
            for p in raw_parents:
                pid = p["parent_id"].strip().upper()
                cleaned = dict(p)
                cleaned["parent_id"] = pid
                cleaned["student_ids"] = [sid.strip().upper() for sid in p.get("student_ids", [])]
                self.parents[pid] = cleaned

            # 3. Coaches
            raw_coaches = self._read_json("coaches.json")
            self.coaches = {}
            for c in raw_coaches:
                cid = c["coach_id"].strip().upper()
                cleaned = dict(c)
                cleaned["coach_id"] = cid
                cleaned["student_ids"] = [sid.strip().upper() for sid in c.get("student_ids", [])]
                self.coaches[cid] = cleaned

            # 4. Roadmaps (note: ST015 intentionally has no roadmap)
            raw_roadmaps = self._read_json("roadmaps.json")
            self.roadmaps = {}
            for r in raw_roadmaps:
                sid = r["student_id"].strip().upper()
                cleaned = dict(r)
                cleaned["student_id"] = sid
                self.roadmaps[sid] = cleaned

            # 5. Sessions (deduplicate S057, normalize UTC 'Z' timestamps like S007/S008 to IST)
            raw_sessions = self._read_json("sessions.json")
            self.sessions = {}
            for sess in raw_sessions:
                sess_id = sess["session_id"].strip().upper()
                if sess_id in self.sessions:
                    continue  # Deduplicate exact duplicate rows (e.g., S057)
                cleaned = dict(sess)
                cleaned["session_id"] = sess_id
                cleaned["student_id"] = sess["student_id"].strip().upper()
                cleaned["start"] = format_ist(parse_iso_datetime(sess["start"]))
                self.sessions[sess_id] = cleaned

            # 6. Progress logs (normalize DD/MM/YYYY dates like L006/L023/L042 and lowercase 'st003' in L010)
            raw_logs = self._read_json("progress_logs.json")
            self.progress_logs = []
            for entry in raw_logs:
                cleaned = dict(entry)
                cleaned["log_id"] = entry["log_id"].strip().upper()
                cleaned["student_id"] = entry["student_id"].strip().upper()
                cleaned["date"] = parse_flexible_date(entry["date"]).isoformat()
                self.progress_logs.append(cleaned)
            self.progress_logs.sort(key=lambda item: (item["date"], item["log_id"]))

            # 7. FAQs (deduplicate superseded entries with identical questions, keeping newest updated_at)
            raw_faqs = self._read_json("faqs.json")
            latest_by_question: dict[tuple[str, str], dict[str, Any]] = {}
            for faq in raw_faqs:
                q_key = (faq.get("audience", "all").strip().lower(), faq["question"].strip().lower())
                existing = latest_by_question.get(q_key)
                if existing is None or faq["updated_at"] > existing["updated_at"]:
                    latest_by_question[q_key] = dict(faq)
            self.faqs = list(latest_by_question.values())

            # 8. Clear runtime counters & actions_log.jsonl
            self._task_seq = 0
            self._feedback_seq = 0
            self.reschedule_counts = defaultdict(int)
            self.actions_log_path.write_text("", encoding="utf-8")

    def next_task_id(self) -> str:
        with self._lock:
            self._task_seq += 1
            return f"T-{self._task_seq:04d}"

    def next_feedback_id(self) -> str:
        with self._lock:
            self._feedback_seq += 1
            return f"FB-{self._feedback_seq:04d}"

    def append_action_log(self, record: dict[str, Any]) -> None:
        with self._lock:
            with self.actions_log_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")