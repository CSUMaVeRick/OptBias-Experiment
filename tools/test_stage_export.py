"""Exercise the two CSV paths and researcher view using only temporary records."""
import csv
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import admin
import admin_data
from storage import Event, Store
from tools.view_data import export_csv


class StageExportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name, testing=True)
        self.session = self.store.start(requested_condition="generic")

    def export_rows(self):
        path = self.store.path.with_suffix(".csv")
        with closing(sqlite3.connect(self.store.path)) as db:
            db.row_factory = sqlite3.Row
            export_csv(db.execute("SELECT * FROM sessions"), path, db=db)
        with path.open(encoding="utf-8-sig", newline="") as file:
            rows = {row["id"]: row for row in csv.DictReader(file)}
        body = b"".join(admin_data.export_chunks(self.store.path, "csv"))
        downloaded = csv.DictReader(io.StringIO(body.decode("utf-8-sig")))
        self.assertEqual(rows, {row["id"]: row for row in downloaded})
        return rows

    def read_exports(self):
        row, = self.export_rows().values()
        return row

    def test_pilot_and_unfinished_historical_session(self):
        self.store.save(self.session, stage="task", updates={"scenario_count": 1})
        self.assertNotIn("scenario_2_user_1", self.read_exports())
        old = self.store.start(requested_condition="generic")
        scene = [dict(role="user", content="情境回答")]
        self.store.save(old, stage="task", updates={"scenarios": [scene, scene], "current_dialogue": scene})
        self.store.record_visit(old.id, "task/2", "a" * 32, 1500)
        with closing(sqlite3.connect(self.store.path)) as db, db:
            db.execute("UPDATE sessions SET data=json_remove(data,'$.scenario_count') WHERE id=?", (old.id,))
        rows = self.export_rows()
        self.assertEqual(rows[self.session.id]["scenario_count"], "1")
        self.assertEqual(rows[self.session.id]["scenario_3_step_1_entered"], "")
        self.assertEqual(rows[old.id]["scenario_count"], "3")
        self.assertEqual(rows[old.id]["scenarios_completed"], "2")
        self.assertEqual(rows[old.id]["scenario_3_step_1_entered"], "1")
        self.assertEqual(rows[old.id]["scenario_3_user_1"], "情境回答")
        self.assertEqual(rows[old.id]["seconds_task_2"], "1.5")
        for token, quantity in ((self.session.id, "一个"), (old.id, "三个")):
            sections = admin_data.questionnaire(admin_data.detail(self.store.path, token))
            label, = [item["label"] for section in sections for item in section["items"]
                      if item["key"] == "generation_difficulty"]
            self.assertIn(quantity, label)

    def test_multi_turn_and_unfinished_step(self):
        dialogue = []
        for i in range(4):
            dialogue.append(dict(role="assistant", content=f"问题{i}", step=1, timestamp=str(i),
                                 metadata={"duration_ms": 10, "usage": {"total_tokens": 5}}))
            dialogue.append(dict(role="user", content=f"回答{i}", step=1, timestamp=str(i)))
        session = self.store.save(self.session, stage="task", updates={"current_dialogue": dialogue})
        with closing(sqlite3.connect(self.store.path)) as db:
            start, = db.execute("SELECT at FROM events WHERE event_type='step_started'").fetchone()
        for outcome in ("assist", "clarify", "continue", "revise", "continue", "duplicate", "continue"):
            self.store.record_event(session, Event("answer_validated", {"outcome": outcome}, step=1))
        end = (datetime.fromisoformat(start) + timedelta(seconds=12.34)).isoformat()
        self.store.save(session, stage="task", updates={},
                        event=Event("answer_validated", {"outcome": "accept"}, step=1, at=end))
        row = self.read_exports()
        self.assertEqual(row["scenario_1_user_1"], "回答0\n回答1\n回答2\n回答3")
        self.assertEqual(row["scenario_1_assistant_1"], "问题0\n问题1\n问题2\n问题3")
        self.assertEqual(row["scenario_1_assistant_1_at"], "0")
        self.assertEqual(row["scenario_1_assistant_1_duration_ms"], "40")
        self.assertEqual(row["scenario_1_assistant_1_total_tokens"], "20")
        fields = ("entered", "completed", "turns", "support", "revisions", "seconds")
        for step, expected in enumerate([["1", "1", "4", "2", "2", "12.34"],
                                         ["1", "0", "0", "0", "0", ""],
                                         ["0", "", "", "", "", ""]], 1):
            self.assertEqual([row[f"scenario_1_step_{step}_{key}"] for key in fields], expected)
        details = admin_data.detail(self.store.path, session.id)
        self.assertEqual(len(details["steps"]), 2)
        html = admin.templates.get_template("detail.html").render(
            record=details, db="test", tab="scores", query=lambda **kw: "")
        self.assertIn("12.34 秒", html)
        self.assertIn("情境 1 · 判断依据", html)
        self.assertNotIn("情境 1 · 可能行动", html)
        raw, = json.loads(b"".join(admin_data.export_chunks(self.store.path, "json")))
        self.assertEqual(raw["data"]["current_dialogue"], dialogue)
        self.assertNotIn("steps", raw)

    def test_older_database_without_events(self):
        scene = [dict(role="user", content="内容"), dict(role="assistant", kind="summary", content="小结")]
        self.store.save(self.session, stage="risk", updates={"scenarios": [scene]})
        with closing(sqlite3.connect(self.store.path)) as db, db:
            db.execute("DROP TABLE events")
        row = self.read_exports()
        self.assertEqual(row["scenario_1_user_1"], "内容")
        self.assertEqual(row["scenario_1_summary"], "小结")
        self.assertEqual(row["scenario_1_step_1_entered"], "")


if __name__ == "__main__":
    unittest.main()
