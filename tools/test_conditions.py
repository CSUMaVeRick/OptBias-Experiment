"""Pilot assignment and recovery checks using temporary SQLite files."""
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from storage import CONDITIONS, Store


class PilotConditions(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = temp.name
        self.demo = Store(temp.name, testing=True)
        self.study = Store(temp.name)

    def test_random_assignment_and_separate_databases(self):
        self.assertCountEqual(CONDITIONS, ("independent", "generic", "personalized_combined"))
        demo = self.demo.start(requested_condition="independent")
        with patch("storage.secrets.choice", return_value="generic") as choose:
            study = self.study.start(demo.id, requested_condition="independent")
            self.assertEqual(study.condition, "generic")
            self.assertEqual(self.study.start(study.id).condition, "generic")
            choose.assert_called_once_with(CONDITIONS)
        self.assertEqual(self.demo.start(demo.id).condition, "independent")

    def test_disabled_conditions(self):
        for group in ("personalized_demo", "personalized"):
            with self.subTest(group=group):
                with self.assertRaises(ValueError):
                    Store(self.directory, fixed_condition=group)
                with self.assertRaises(ValueError):
                    self.demo.start(requested_condition=group)
                for store in (self.demo, self.study):
                    old = store.start()
                    with closing(sqlite3.connect(store.path)) as db, db:
                        db.execute("UPDATE sessions SET condition=? WHERE id=?", (group, old.id))
                    with self.assertRaises(ValueError):
                        store.start(old.id)
                    self.assertEqual(store.get(old.id).condition, group)


if __name__ == "__main__":
    unittest.main()
