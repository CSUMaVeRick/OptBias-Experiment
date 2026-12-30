"""Inspect a session or its events, or export one CSV row per session."""

import argparse
import csv
import json
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from measures import CONTROLS, POST_COMMON, POST_GUIDED, PRETEST, RISK_ITEMS, survey_pages
from storage import DEFAULT_DATA_DIR
from task_prompt import SCENARIO_COUNT, TASKS


# The original three-scenario protocol did not store the planned count.
LEGACY_SCENARIO_COUNT = 3
SESSION_COLUMNS = ("id", "condition", "stage", "self_first", "revision", "created_at", "updated_at")
META_COLUMNS = ("consent_agreed", "consent_version", "consent_at", "instrument_version",
                "dialogue_version", "opening_request", "scenario_count", "scenarios_completed",
                "completion_code", "device_type")
SURVEY_ITEMS = [item for section in (*PRETEST, *CONTROLS) for item in section.items]
SURVEY_ITEMS.extend(RISK_ITEMS)
SURVEY_ITEMS.extend(item for section in (*POST_COMMON, *POST_GUIDED) for item in section.items)
SCORE_KEYS = [section.key for section in PRETEST] + [
    "threat_awareness_level", "anti_fraud_self_efficacy_level", "age", "gender_male", "education_level",
    "fraud_risk_optimism_bias", "generation_difficulty", "perceived_personalization",
] + [item.key for item in POST_GUIDED[1].items]
STEP_FIELDS = ("entered", "completed", "turns", "support", "revisions", "seconds")
AI_FIELDS = ("duration_ms", "prompt_tokens", "completion_tokens", "total_tokens")


def analysis_columns(*, db=None, records=()):
    # Use a stable header across filters, including unfinished and historical sessions.
    if db is not None:
        count, = db.execute("SELECT MAX(COALESCE(json_extract(data, '$.scenario_count'), ?)) FROM sessions",
                            (LEGACY_SCENARIO_COUNT,)).fetchone()
    else:
        count = max((json.loads(row["data"]).get("scenario_count", LEGACY_SCENARIO_COUNT)
                     for row in records), default=None)
    count = count or SCENARIO_COUNT
    columns = [*SESSION_COLUMNS, *META_COLUMNS, *(item.key for item in SURVEY_ITEMS)]
    columns.extend("score_" + key for key in SCORE_KEYS)
    columns.extend("seconds_" + page.replace("/", "_") for page in (*survey_pages(True, count), "declined"))
    for scenario in range(1, count + 1):
        speakers = [(role, f"{role}_{turn}") for turn in range(1, len(TASKS) + 1)
                    for role in ("assistant", "user")]
        for role, field in [*speakers, ("assistant", "summary")]:
            prefix = f"scenario_{scenario}_{field}"
            columns.extend((prefix, prefix + "_at"))
            if role == "assistant":
                columns.extend(prefix + "_" + key for key in AI_FIELDS)
    for scenario in range(1, count + 1):
        for step in range(1, len(TASKS) + 1):
            columns.extend(f"scenario_{scenario}_step_{step}_{key}" for key in STEP_FIELDS)
    return columns


def _has_events(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='events'").fetchone()


def session_steps(db, session_id):
    """Count validated attempts, including entered steps with no submissions yet."""
    if not _has_events(db):
        return {}
    rows = db.execute("""
        SELECT scenario, step, MIN(CASE WHEN event_type='step_started' THEN at END) AS started,
               MIN(CASE WHEN event_type='step_completed' THEN at END) AS finished,
               COUNT(*) FILTER (WHERE outcome IN ('continue','accept')) AS turns,
               COUNT(*) FILTER (WHERE outcome IN ('clarify','assist')) AS support,
               COUNT(*) FILTER (WHERE outcome IN ('revise','duplicate')) AS revisions
        FROM (
            SELECT scenario, step, event_type, at,
                   CASE WHEN event_type='answer_validated' THEN json_extract(payload,'$.outcome') END AS outcome
            FROM events WHERE session_id=? AND event_type IN ('step_started','step_completed','answer_validated')
        )
        GROUP BY scenario, step HAVING started IS NOT NULL ORDER BY scenario, step
    """, (session_id,))
    result = {}
    for scenario, step, started, finished, turns, support, revisions in rows:
        seconds = None
        if finished:
            start = datetime.fromisoformat(started.replace("Z", "+00:00"))
            end = datetime.fromisoformat(finished.replace("Z", "+00:00"))
            if end >= start:
                seconds = (end - start).total_seconds()
        result[scenario, step] = dict(entered=1, completed=int(bool(finished)), turns=turns,
                                      support=support, revisions=revisions, seconds=seconds)
    return result


def analysis_row(record, *, db=None):
    data = json.loads(record["data"])
    row = {key: record[key] for key in SESSION_COLUMNS}
    consent = data.get("consent", {})
    if "agreed" in consent:
        row["consent_agreed"] = int(consent["agreed"])
    row["consent_version"] = consent.get("version")
    row["consent_at"] = consent.get("at")
    for key in ("instrument_version", "dialogue_version", "opening_request", "completion_code", "device_type"):
        row[key] = data.get(key)
    row.update((item.key, data.get("answers", {}).get(item.key)) for item in SURVEY_ITEMS)
    row.update(("score_" + key, data.get("scores", {}).get(key)) for key in SCORE_KEYS)
    page_ms = {}
    for visit in data.get("page_visits", {}).values():
        key = "seconds_" + visit["page"].replace("/", "_")
        page_ms[key] = page_ms.get(key, 0) + visit["visible_ms"]
    row.update((key, ms / 1000) for key, ms in page_ms.items())

    scenarios = list(data.get("scenarios", []))
    row["scenario_count"] = data.get("scenario_count", LEGACY_SCENARIO_COUNT)
    row["scenarios_completed"] = len(scenarios)
    if data.get("current_dialogue"):
        scenarios.append(data["current_dialogue"])
    for number, transcript in enumerate(scenarios, 1):
        counts = {"user": 0, "assistant": 0}
        for message in transcript:
            role = message["role"]
            counts[role] += 1
            # Older sessions had one exchange per step and no step numbers.
            step = message.get("step", counts[role])
            field = "summary" if message.get("kind") == "summary" else f"{role}_{step}"
            prefix = f"scenario_{number}_{field}"
            if prefix in row:
                row[prefix] += "\n" + message["content"]
            else:
                row[prefix] = message["content"]
                row[prefix + "_at"] = message.get("timestamp")
            if role == "assistant":
                meta = message.get("metadata", {})
                for key in AI_FIELDS:
                    value = (meta if key == "duration_ms" else meta.get("usage") or {}).get(key)
                    column = prefix + "_" + key
                    previous = row.get(column, 0)
                    row[column] = None if value is None or previous is None else previous + value
    if db is not None and (steps := session_steps(db, record["id"])):
        for scenario in range(1, row["scenario_count"] + 1):
            for step in range(1, len(TASKS) + 1):
                metrics = steps.get((scenario, step), {"entered": 0})
                row.update((f"scenario_{scenario}_step_{step}_{k}", v) for k, v in metrics.items())
    return row


def export_csv(records, path, *, db=None):
    if path.suffix.lower() != ".csv":
        raise ValueError("导出文件名应以 .csv 结尾。")
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8-sig",
                                newline="", delete=False) as output:
            temp_path = Path(output.name)
            if db is None:
                records = tuple(records)
            writer = csv.DictWriter(output, fieldnames=analysis_columns(db=db, records=records))
            writer.writeheader()
            count = 0
            for record in records:
                try:
                    writer.writerow(analysis_row(record, db=db))
                except (ValueError, KeyError, TypeError) as exc:
                    raise ValueError(f"记录 {record['id']} 无法转换：{exc}") from exc
                count += 1
        temp_path.replace(path)
        return count
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def session_events(db, session_id):
    if not _has_events(db):
        print("该数据库尚无 events 表，无法查看历史操作。", file=sys.stderr)
        return []
    events = []
    for row in db.execute("SELECT * FROM events WHERE session_id = ? ORDER BY at, id", (session_id,)):
        event = dict(row)
        event["payload"] = json.loads(event["payload"])
        events.append(event)
    return events


def main():
    parser = argparse.ArgumentParser(description="查看会话或操作事件，或导出每个会话一行的 CSV 宽表。")
    parser.add_argument("--db", default="study", help="study（默认）、test 或 SQLite 文件路径")
    parser.add_argument("--id", help="只查看或导出该会话")
    parser.add_argument("--code", help="按被试提交的完成码核对已完成会话")
    parser.add_argument("--complete-only", action="store_true", help="只包含已完成会话")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--csv", type=Path, help="写入 CSV 文件，默认在终端展示一条原始记录")
    output.add_argument("--events", action="store_true", help="按时间查看选定会话的原始事件，默认选择最近更新的会话")
    args = parser.parse_args()
    path = DEFAULT_DATA_DIR / f"{args.db}.sqlite3" if args.db in {"study", "test"} else Path(args.db)
    filters, params = [], []
    if args.code:
        filters.extend(("stage = 'complete'", "json_extract(data, '$.completion_code') = ?"))
        params.append(args.code.strip().upper())
    if args.id:
        filters.append("id = ?")
        params.append(args.id)
    if args.complete_only:
        filters.append("stage = 'complete'")
    query = "SELECT * FROM sessions"
    if filters:
        query += " WHERE " + " AND ".join(filters)
    query += " ORDER BY created_at, id" if args.csv else " ORDER BY updated_at DESC, id LIMIT 1"
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            records = db.execute(query, params)
            if args.csv:
                if args.csv.resolve() == path.resolve():
                    raise ValueError("CSV 输出路径与数据库路径相同。")
                count = export_csv(records, args.csv, db=db)
                print(f"已导出 {count} 条会话至 {args.csv}")
            else:
                record = records.fetchone()
                if record is None:
                    print("没有符合条件的记录。")
                else:
                    if args.events:
                        result = {"session_id": record["id"], "condition": record["condition"],
                                  "events": session_events(db, record["id"])}
                    else:
                        result = dict(record)
                        result["data"] = json.loads(result["data"])
                    print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"{path}: {exc}\n")


if __name__ == "__main__":
    main()
