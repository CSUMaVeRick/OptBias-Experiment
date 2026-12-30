"""Local checks of event history, revision consistency and recovery after model failure."""
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from decision import RevisionNeeded
from dialogue import _make_messages
from model_api import DialogueError
from storage import Event, Store
from task_flow import begin_attempt, check_attempt, generate_reply
from task_prompt import PROMPT, TASKS, completed_steps
from tools.view_data import analysis_row, session_events


class EventTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name, testing=True)
        self.directory = temp.name

    def start(self, group):
        self.s = self.store.start(requested_condition=group)
        history = [] if group == "independent" else [{"role": "assistant", "content": "你会遇到什么？"}]
        self.s = self.store.save(self.s, stage="task", updates={"current_dialogue": history})

    def events(self):
        with closing(sqlite3.connect(self.store.path)) as db:
            db.row_factory = sqlite3.Row
            return session_events(db, self.s.id)

    def submit(self, text, decision="accept", asking=False):
        event = begin_attempt(self.store, self.s, text, asking=asking)
        self.assertEqual(self.events()[-1]["payload"]["content"], text)
        with patch("decision._classify", return_value={"decision": decision, "usage": {"total_tokens": 3}}):
            self.s = check_attempt(self.store, self.s, event)

    def test_revision_and_duplicate(self):
        self.start("independent")
        revision = self.s.revision
        self.store.record_visit(self.s.id, "task/0", "a"*32, 0)
        self.store.record_visit(self.s.id, "task/0", "a"*32, 330)
        with self.assertRaises(RevisionNeeded):
            self.submit(" 我一定会马上识破这种诈骗。 ", "revise")
        self.assertEqual(self.store.get(self.s.id).revision, revision)
        text = "我正在等快递，短信说需要补交运费。"
        self.submit(text)
        with self.assertRaises(RevisionNeeded):
            self.submit(text)
        events = self.events()
        self.assertEqual(sum(e["event_type"] == "page_entered" for e in events), 1)
        results = [e for e in events if e["event_type"] == "answer_validated"]
        self.assertEqual([e["step"] for e in results], [1, 1, 2])
        self.assertEqual([e["payload"]["source"] for e in results], ["model", "model", "local"])
        self.assertEqual(results[0]["payload"]["validation"]["usage"]["total_tokens"], 3)
        self.assertEqual(results[-1]["payload"]["reason"], "repeated_answer")
        self.assertEqual([m["content"] for m in self.s.data["current_dialogue"]], [text])

    def test_lost_api_connection_and_retry(self):
        def interrupted(*args, **kw):
            yield "片段"
            raise DialogueError("中断")
        def ok(*args, metadata, **kw):
            yield "你会怎么想？"
            metadata["completed_at"] = "2026-01-01T00:00:00Z"
        for help_request in (False, True):
            self.start("generic")
            self.submit("我在等快递时收到补交运费的短信。" if not help_request else "怎么想？",
                        "assist" if help_request else "accept", help_request)
            with patch("task_flow.stream_followup", interrupted), self.assertRaises(DialogueError):
                list(generate_reply(self.store, self.s, None, None))
            resumed = self.store.get(self.s.id)
            self.assertEqual(len(resumed.data["current_dialogue"]), 1 if help_request else 2)
            with patch("task_flow.stream_followup", ok):
                list(generate_reply(self.store, resumed, None, None, retry=True))
            events = [e for e in self.events() if not e["event_type"].startswith("step_")][1:]
            self.assertEqual([e["event_type"] for e in events], ["answer_submitted", "answer_validated",
                             "ai_requested", "ai_failed", "ai_requested", "ai_completed"])
            self.assertEqual(len({e["attempt_id"] for e in events}), 1)
            self.assertEqual(events[3]["payload"]["partial_content"], "片段")
            self.assertTrue(events[-1]["payload"]["retry"])
            history = self.store.get(self.s.id).data["current_dialogue"]
            self.assertEqual(len(history), 1 if help_request else 3)
            if help_request:
                self.assertEqual(history[0]["support"][0][0]["content"], "怎么想？")

    def test_validation_failure_and_wide_export(self):
        self.start("generic")
        with patch("decision._classify", side_effect=DialogueError("timeout")):
            event = begin_attempt(self.store, self.s, "今天快递员通知我补交运费。")
            with self.assertRaises(DialogueError):
                check_attempt(self.store, self.s, event)
        self.assertEqual(self.events()[-1]["event_type"], "validation_failed")
        self.assertEqual(self.store.get(self.s.id).revision, self.s.revision)
        with closing(sqlite3.connect(self.store.path)) as db:
            db.row_factory = sqlite3.Row
            row = analysis_row(db.execute("SELECT * FROM sessions").fetchone())
        self.assertNotIn("补交运费", json.dumps(row, ensure_ascii=False))

    def test_many_turns_across_steps_and_reloads(self):
        self.start("generic")
        expected = {task: [] for task in TASKS}
        prompts = []

        def stream(group, history, level, *, metadata, support, **kwargs):
            prompts.append(_make_messages(group, history, level, support=support))
            yield "再想想？"
            metadata["completed_at"] = "2026-01-01T00:00:00Z"

        def reply():
            # Simulate a page reload before and after the streamed response.
            with patch("task_flow.stream_followup", stream):
                list(generate_reply(self.store, self.store.get(self.s.id), None, None))
            self.s = self.store.get(self.s.id)

        for i, task in enumerate(TASKS):
            for n in range(5):
                text = f"线索{i}-{n}"
                expected[task].append(text)
                self.submit(text, "continue")
                reply()
                self.assertIn(PROMPT["continue"], prompts[-1][0]["content"])
                self.assertIn(PROMPT[f"stage_{i+1}"], prompts[-1][0]["content"])
                history = self.s.data["current_dialogue"]
                self.assertEqual(completed_steps(history), i)
                self.assertEqual([m["step"] for m in history[-2:]], [i+1, i+1])
            self.submit("什么意思？", "clarify", True)
            reply()
            self.assertIn(PROMPT["clarify"], prompts[-1][0]["content"])
            self.assertIn(PROMPT[f"stage_{i+1}"], prompts[-1][0]["content"])
            with self.assertRaises(RevisionNeeded):
                self.submit("未通过的内容", "revise")
            text = f"阶段{i}最后一句"
            self.submit(text)
            expected[task].append(text)
            reply()
        self.assertEqual(json.loads(prompts[-1][1]["content"]), expected)
        self.assertEqual(self.s.data["current_dialogue"][-1]["kind"], "summary")
        events = self.events()
        for name in ("step_started", "step_completed"):
            self.assertEqual([e["step"] for e in events if e["event_type"] == name], [1, 2, 3])
        self.assertEqual([e["step"] for e in events if e["event_type"] == "answer_submitted"],
                         [step for step in (1, 2, 3) for _ in range(8)])
        self.assertEqual(sum(e["event_type"] == "ai_completed" and e["payload"]["kind"] == "summary"
                             for e in events), 1)
        self.store.save(self.s, stage="task", updates={
            "scenarios": [self.s.data["current_dialogue"]], "current_dialogue": []},
            event=Event("scenario_finished", {"next_stage": "task"}))
        last = self.events()[-1]
        self.assertEqual((last["event_type"], last["scenario"], last["step"]), ("step_started", 2, 1))

    def test_events_migrate_and_commit_once(self):
        self.start("independent")
        before = self.s
        # Reopen a temporary database with only the original sessions table.
        with closing(sqlite3.connect(self.store.path)) as db, db:
            db.execute("DROP TABLE events")
        self.store = Store(self.directory, testing=True)
        self.assertEqual(before, self.store.get(before.id))
        self.assertEqual(self.events(), [])
        for _ in range(2):
            self.store.save(before, stage="risk", updates={}, event=Event("scenario_finished", {}))
        self.assertEqual(len(self.events()), 1)


if __name__ == "__main__":
    unittest.main()
