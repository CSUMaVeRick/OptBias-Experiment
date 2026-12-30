"""Session snapshots and a chronological log of research interactions."""

import hashlib
import json
import re
import secrets
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

from measures import INSTRUMENT_VERSION
from task_prompt import SCENARIO_COUNT, TASKS


# Only these arms accept participants in the pilot. Keep labels for historical exports.
CONDITIONS = ("independent", "generic", "personalized_combined")
CONDITION_LABELS = {
    "independent": "独立构思", "generic": "通用引导", "personalized_combined": "联合个性化",
    "personalized_demo": "人口统计个性化", "personalized": "反诈自我效能感个性化",
}
DEFAULT_DATA_DIR = Path(__file__).resolve().parent / "data"


@dataclass(frozen=True)
class Session:
    id: str
    condition: str
    risk_order: tuple[str, str]
    stage: str
    revision: int
    data: dict


class StaleSession(RuntimeError):
    """Another submission has already changed this session."""


def _session_id(token: str) -> str:
    try:
        parsed = UUID(token)
    except (ValueError, TypeError, AttributeError):
        raise ValueError("无效的实验会话标识。") from None
    if parsed.version != 4 or str(parsed) != token.lower():
        raise ValueError("无效的实验会话标识。")
    return str(parsed)


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@dataclass(frozen=True)
class Event:
    event_type: str
    payload: dict
    step: int | None = None
    attempt_id: str | None = None
    at: str = field(default_factory=_now)


def _insert_event(db, token, page, event):
    scenario = int(page.split("/")[1]) + 1 if page.startswith("task/") else None
    db.execute("""INSERT INTO events
                  (session_id,event_type,page,scenario,step,attempt_id,at,payload)
                  VALUES (?,?,?,?,?,?,?,?)""",
               (token, event.event_type, page, scenario, event.step, event.attempt_id,
                event.at, _json(event.payload)))


def _page(session):
    if session.stage == "task":
        return f"task/{len(session.data.get('scenarios', []))}"
    return session.stage


class Store:
    def __init__(self, directory=DEFAULT_DATA_DIR, *, fixed_condition=None, testing=False):
        if fixed_condition is not None and fixed_condition not in CONDITIONS:
            raise ValueError(f"未知实验条件 {fixed_condition!r}")
        self.fixed_condition = fixed_condition
        self.allow_selection = testing and fixed_condition is None
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        test_run = testing or fixed_condition is not None
        name = "test.sqlite3" if test_run else "study.sqlite3"
        self.path = directory / name
        with closing(self._connect()) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            self.ensure_schema(db)

    @staticmethod
    def ensure_schema(db):
        """Use the same schema for first launch and explicit deployment initialization."""
        db.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                condition TEXT NOT NULL,
                self_first INTEGER NOT NULL CHECK (self_first IN (0, 1)),
                stage TEXT NOT NULL DEFAULT 'consent',
                revision INTEGER NOT NULL DEFAULT 0,
                data TEXT NOT NULL DEFAULT '{}',
                last_submission TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        db.execute("""CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY,
            session_id TEXT NOT NULL REFERENCES sessions(id),
            event_type TEXT NOT NULL,
            page TEXT NOT NULL,
            scenario INTEGER,
            step INTEGER,
            attempt_id TEXT,
            at TEXT NOT NULL,
            payload TEXT NOT NULL
        )""")
        db.execute("CREATE INDEX IF NOT EXISTS session_events ON events(session_id, id)")
        db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS completed_codes
                      ON sessions(json_extract(data, '$.completion_code')) WHERE stage = 'complete'""")
        db.execute("""UPDATE sessions SET data = json_set(data, '$.completion_code', upper(hex(randomblob(8))))
                      WHERE stage = 'complete' AND json_extract(data, '$.completion_code') IS NULL""")

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.execute("PRAGMA foreign_keys=ON")
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _load(db, session_id: str) -> Session:
        row = db.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            raise KeyError("找不到实验会话。")
        return Session(
            id=row["id"],
            condition=row["condition"],
            risk_order=("self", "other") if row["self_first"] else ("other", "self"),
            stage=row["stage"],
            revision=row["revision"],
            data=json.loads(row["data"]),
        )

    def start(self, session_id: str | None = None, *, device_type=None, requested_condition=None) -> Session:
        """Assign once per browser token, or resume the previously saved step."""
        condition = self.fixed_condition
        if self.allow_selection and requested_condition:
            if requested_condition not in CONDITIONS:
                raise ValueError("无效的演示组别，请检查链接中的 condition 参数。")
            condition = requested_condition
        token = str(uuid4()) if session_id is None else _session_id(session_id)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            exists = db.execute("SELECT 1 FROM sessions WHERE id = ?", (token,)).fetchone()
            if exists is None:
                now = _now()
                data = {"instrument_version": INSTRUMENT_VERSION, "scenario_count": SCENARIO_COUNT}
                if device_type in ("phone", "tablet", "computer", "unknown"):
                    data["device_type"] = device_type
                db.execute("""
                    INSERT INTO sessions (id, condition, self_first, created_at, updated_at, data)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (token, condition or secrets.choice(CONDITIONS), secrets.randbits(1), now, now,
                      _json(data)))
            session = self._load(db, token)
            if session.condition not in CONDITIONS:
                raise ValueError("该实验组暂未开放。")
            if condition and condition != session.condition:
                raise ValueError("会话已分配到其他组别，请在新标签页打开链接。")
            _insert_event(db, token, _page(session), Event(
                "session_started" if exists is None else "session_resumed",
                {"condition": session.condition, "revision": session.revision}))
            return session

    def get(self, session_id: str) -> Session:
        with closing(self._connect()) as db:
            return self._load(db, _session_id(session_id))

    def record_event(self, session: Session, event: Event):
        """An attempt or failure must survive even if the session never advances."""
        with closing(self._connect()) as db, db:
            _insert_event(db, _session_id(session.id), _page(session), event)

    def record_visit(self, session_id, page, visit, milliseconds):
        """Store the greatest visible duration reported for one browser page visit."""
        if not re.fullmatch(r"[0-9a-f]{32}", visit) or type(milliseconds) is not int or milliseconds < 0:
            raise ValueError("无效的停留时间。")
        token = _session_id(session_id)
        path = f'$.page_visits."{visit}"'
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            seen = db.execute("SELECT json_extract(data, ?) FROM sessions WHERE id = ?",
                              (path, token)).fetchone()
            if seen is not None and seen[0] is None:
                _insert_event(db, token, page, Event("page_entered", {"visit": visit}))
            db.execute("""UPDATE sessions SET data = json_set(data, ?, json_object('page', ?, 'visible_ms', ?))
                          WHERE id = ? AND (json_extract(data, ?) IS NULL OR
                            (json_extract(data, ?) = ? AND json_extract(data, ?) < ?))""",
                       (path, page, milliseconds, token, path, path + '.page', page,
                        path + '.visible_ms', milliseconds))

    def save(self, session: Session, *, stage: str, updates: dict, event: Event | None = None) -> Session:
        """Merge top-level data keys and advance the stage in one transaction.

        An immediate retry of the same submission returns its committed result.
        A conflicting or superseded submission raises StaleSession so the caller
        can reload the latest view without overwriting previously collected data.
        """
        if not isinstance(stage, str) or not stage.strip() or not isinstance(updates, dict):
            raise ValueError("阶段名称或应答数据无效。")
        token = _session_id(session.id)
        fingerprint = hashlib.sha256(_json([session.revision, stage, updates]).encode()).hexdigest()
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current = self._load(db, token)
            if current.revision != session.revision:
                last = db.execute("SELECT last_submission FROM sessions WHERE id = ?", (token,)).fetchone()[0]
                if current.revision == session.revision + 1 and fingerprint == last:
                    return current
                raise StaleSession("此页已有新的提交，请以最新进度为准。")
            previous_page = _page(current)
            if event is not None:
                _insert_event(db, token, previous_page, event)
            current.data.update(updates)
            if stage == "complete" and "completion_code" not in current.data:
                current.data["completion_code"] = secrets.token_hex(8).upper()
            db.execute("""
                UPDATE sessions SET stage = ?, revision = revision + 1, data = ?,
                    last_submission = ?, updated_at = ? WHERE id = ?
            """, (stage, _json(current.data), fingerprint, _now(), token))
            saved = self._load(db, token)
            # Stage boundaries share the snapshot transaction. Reloads, extra turns and
            # regeneration never restart the clock. The third acceptance ends writing.
            if stage == "task" and _page(saved) != previous_page:
                _insert_event(db, token, _page(saved), Event("step_started", {}, step=1))
            elif (event and event.event_type == "answer_validated" and event.payload["outcome"] == "accept"):
                _insert_event(db, token, previous_page, Event(
                    "step_completed", {}, event.step, event.attempt_id, at=event.at))
                if event.step < len(TASKS):
                    _insert_event(db, token, previous_page, Event("step_started", {}, event.step + 1, at=event.at))
            return saved
