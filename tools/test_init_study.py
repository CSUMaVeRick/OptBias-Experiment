"""Exercise explicit study initialization using only temporary databases."""
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from storage import Event, Store
from tools.init_study import initialize


def rows(path, script=None):
    with closing(sqlite3.connect(path)) as db:
        if script:
            db.executescript(script)
        return (db.execute("SELECT * FROM sessions ORDER BY id").fetchall(),
                db.execute("SELECT * FROM events ORDER BY id").fetchall())


class InitializeStudyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name).resolve() / "data"
        self.study = self.directory / "study.sqlite3"
        self.backups = self.directory / "backups"

    def test_new_and_empty_study(self):
        for _ in range(2):
            self.assertIsNone(initialize(self.directory))
            self.assertEqual(rows(self.study), ([], []))
            self.assertFalse(list(self.backups.glob("*.sql")))

    def test_backup_restores_sessions_and_events_only_on_explicit_reset(self):
        demo = Store(self.directory, testing=True)
        demo.start()
        test_rows = rows(demo.path)
        store = Store(self.directory)
        answer = {"text": "对方说“请确认订单”。\n我看到了 O'Brien 的名字。"}
        store.save(store.start(), stage="task", updates=answer, event=Event("answer_submitted", answer))
        original = rows(self.study)
        self.assertEqual(rows(Store(self.directory).path), original)

        backup = initialize(self.directory)
        self.assertEqual(backup.parent, self.backups)
        self.assertRegex(backup.name, r"^\d{8}_\d{6}(?:_\d{6})?_bak\.sql$")
        self.assertEqual(rows(":memory:", backup.read_text(encoding="utf-8")), original)
        self.assertEqual(rows(self.study), ([], []))
        self.assertEqual(rows(demo.path), test_rows)

    def test_backup_failure_preserves_study(self):
        Store(self.directory).start()
        original = rows(self.study)
        self.backups.touch()
        with self.assertRaises(OSError):
            initialize(self.directory)
        self.assertEqual(rows(self.study), original)


if __name__ == "__main__":
    unittest.main()
