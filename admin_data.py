"""Read-only researcher views and downloads from a single selected database."""

import csv
import io
import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

import measures
from storage import CONDITIONS, CONDITION_LABELS
from tools.view_data import LEGACY_SCENARIO_COUNT, analysis_columns, analysis_row, session_events, session_steps


PAGE_SIZE = 25
# No timing reports means unknown duration, not an instant completion.
_SECONDS = """(
    SELECT SUM(json_extract(v.value, '$.visible_ms')) / 1000.0
    FROM json_each(s.data, '$.page_visits') AS v
    WHERE json_extract(v.value, '$.page') NOT IN ('consent', 'complete', 'declined')
)"""


@contextmanager
def _snapshot(path):
    path = Path(path)
    if not path.is_file():
        yield None
        return
    # Each export has one sequential consumer, but its ASGI worker thread may change.
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True,
                                 check_same_thread=False)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sessions'")
        yield db if exists.fetchone() else None


def _filters(group, status, code, session_id=""):
    states = {"": "1", "active": "stage NOT IN ('complete','declined')",
              "complete": "stage='complete'", "declined": "stage='declined'"}
    if status not in states or group and group not in CONDITION_LABELS:
        raise ValueError("无效的筛选条件。")
    clauses, values = [states[status]], []
    if group:
        clauses.append("condition=?")
        values.append(group)
    if code.strip():
        clauses.append("stage='complete' AND json_extract(data,'$.completion_code')=? COLLATE NOCASE")
        values.append(code.strip())
    if session_id:
        clauses.append("id=?")
        values.append(session_id)
    return " AND ".join(clauses), values


def overview(path, group="", status="", code="", page=1):
    """All-arm summary with one page of matching sessions, read at the same instant."""
    where, values = _filters(group, status, code)
    groups = {name: dict(condition=name, total=0, agreed=0, complete=0, timed=0, avg_seconds=None)
              for name in CONDITIONS}
    with _snapshot(path) as db:
        rows, count, pages = [], 0, 1
        if db is not None:
            summary = db.execute(f"""
                SELECT condition, COUNT(*) AS total, SUM(agreed) AS agreed,
                       SUM(done) AS complete, COUNT(seconds) AS timed, AVG(seconds) AS avg_seconds
                FROM (
                    SELECT condition, stage='complete' AS done,
                           stage='complete' OR COALESCE(json_extract(data,'$.consent.agreed'),0)=1 AS agreed,
                           CASE WHEN stage='complete' THEN {_SECONDS} END AS seconds
                    FROM sessions AS s
                ) GROUP BY condition""")
            for record in summary:
                groups[record["condition"]] = dict(record)
            count = db.execute(f"SELECT COUNT(*) FROM sessions WHERE {where}", values).fetchone()[0]
            pages = max(1, (count + PAGE_SIZE - 1) // PAGE_SIZE)
            page = max(1, min(int(page), pages))
            matches = db.execute(f"""
                SELECT id, condition, stage, created_at, updated_at,
                       json_extract(data, '$.completion_code') AS code, {_SECONDS} AS seconds
                FROM sessions AS s WHERE {where}
                ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?""",
                [*values, PAGE_SIZE, (page - 1) * PAGE_SIZE])
            rows = [dict(row) for row in matches]
    return dict(groups=list(groups.values()), rows=rows, count=count,
                page=page if count else 1, pages=pages)


def _decode(db, row):
    return {**row, "data": json.loads(row["data"]), "events": session_events(db, row["id"])}


def detail(path, id):
    with _snapshot(path) as db:
        if db is not None:
            row = db.execute("SELECT * FROM sessions WHERE id=?", (id,)).fetchone()
            if row is not None:
                steps = [dict(scenario=scene, step=step, **stats)
                         for (scene, step), stats in session_steps(db, id).items()]
                return {**_decode(db, row), "steps": steps}
    return None


def questionnaire(record):
    """Keep original response codes in the raw data and show readable choice labels here."""
    answers = record["data"].get("answers", {})
    risk = measures.RISK_ITEMS if record["self_first"] else measures.RISK_ITEMS[::-1]
    sections = (*measures.PRETEST, *measures.CONTROLS,
                measures.Section("risk", "风险判断", measures.RISK_INSTRUCTION, risk),
                *measures.POST_COMMON)
    if record["condition"] != "independent":
        sections += measures.POST_GUIDED
    result = []
    for section in sections:
        items = []
        for item in section.items:
            value = answers.get(item.key)
            caption = next((label for label, code in item.choices if code == value), None)
            answer = "—" if value is None else caption or str(value)
            label = item.label
            if item.key == "generation_difficulty":
                label = measures.difficulty_label(record["data"].get("scenario_count", LEGACY_SCENARIO_COUNT))
            items.append(dict(key=item.key, label=label, answer=answer))
        result.append(dict(title=section.title, items=items))
    return result


def _csv_cell(value):
    # Participant text may be interpreted as a spreadsheet formula. Preserve raw text in JSON.
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def export_chunks(path, fmt, group="", status="", code="", session_id=""):
    """Stream every matching session, without materializing the full dataset or writing files."""
    where, values = _filters(group, status, code, session_id)
    if fmt not in ("csv", "json"):
        raise ValueError("无效的下载格式。")
    with _snapshot(path) as db:
        rows = db.execute(f"SELECT * FROM sessions WHERE {where} ORDER BY created_at, id",
                          values) if db is not None else ()
        if fmt == "json":
            yield b"["
            for index, row in enumerate(rows):
                item = json.dumps(_decode(db, row), ensure_ascii=False)
                yield (("," if index else "") + item).encode("utf-8")
            yield b"]"
        else:
            with io.StringIO(newline="") as buffer:
                writer = csv.DictWriter(buffer, fieldnames=analysis_columns(db=db))
                writer.writeheader()
                yield buffer.getvalue().encode("utf-8-sig")
                for row in rows:
                    buffer.seek(0)
                    buffer.truncate()
                    writer.writerow({k: _csv_cell(v) for k, v in analysis_row(row, db=db).items()})
                    yield buffer.getvalue().encode("utf-8")
