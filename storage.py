"""Persistent experiment sessions. Each survey submission updates one SQLite row."""

import hashlib
import json
import re
import secrets
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

from measures import INSTRUMENT_VERSION


CONDITIONS = ("independent", "generic", "personalized_demo", "personalized", "personalized_combined")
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
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS completed_codes
                          ON sessions(json_extract(data, '$.completion_code')) WHERE stage = 'complete'""")
            db.execute("""UPDATE sessions SET data = json_set(data, '$.completion_code', upper(hex(randomblob(8))))
                          WHERE stage = 'complete' AND json_extract(data, '$.completion_code') IS NULL""")

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=15)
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
                data = {"instrument_version": INSTRUMENT_VERSION}
                if device_type in ("phone", "tablet", "computer", "unknown"):
                    data["device_type"] = device_type
                db.execute("""
                    INSERT INTO sessions (id, condition, self_first, created_at, updated_at, data)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (token, condition or secrets.choice(CONDITIONS), secrets.randbits(1), now, now,
                      _json(data)))
            session = self._load(db, token)
            if condition and condition != session.condition:
                raise ValueError("会话已分配到其他组别，请在新标签页打开链接。")
            return session

    def get(self, session_id: str) -> Session:
        with closing(self._connect()) as db:
            return self._load(db, _session_id(session_id))

    def record_visit(self, session_id, page, visit, milliseconds):
        """Store the greatest visible duration reported for one browser page visit."""
        if not re.fullmatch(r"[0-9a-f]{32}", visit) or type(milliseconds) is not int or milliseconds < 0:
            raise ValueError("无效的停留时间。")
        token = _session_id(session_id)
        path = f'$.page_visits."{visit}"'
        with closing(self._connect()) as db, db:
            db.execute("""UPDATE sessions SET data = json_set(data, ?, json_object('page', ?, 'visible_ms', ?))
                          WHERE id = ? AND (json_extract(data, ?) IS NULL OR
                            (json_extract(data, ?) = ? AND json_extract(data, ?) < ?))""",
                       (path, page, milliseconds, token, path, path + '.page', page,
                        path + '.visible_ms', milliseconds))

    def save(self, session: Session, *, stage: str, updates: dict) -> Session:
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
            current.data.update(updates)
            if stage == "complete" and "completion_code" not in current.data:
                current.data["completion_code"] = secrets.token_hex(8).upper()
            db.execute("""
                UPDATE sessions SET stage = ?, revision = revision + 1, data = ?,
                    last_submission = ?, updated_at = ? WHERE id = ?
            """, (stage, _json(current.data), fingerprint, _now(), token))
            return self._load(db, token)
