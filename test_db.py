"""Интеграционные тесты: запускать с отдельной тестовой БД PostgreSQL."""
import os
import unittest
from datetime import date
from decimal import Decimal
from uuid import uuid4

import psycopg2
from db import Config, Database, friendly_error


@unittest.skipUnless(os.getenv("LAB2_TEST_DB"), "Задайте LAB2_TEST_DB — отдельная тестовая БД")
class DatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = Database(Config(os.getenv("PGHOST", "localhost"), int(os.getenv("PGPORT", 5432)),
                                 os.environ["LAB2_TEST_DB"], os.getenv("PGUSER", "postgres"),
                                 os.getenv("PGPASSWORD", "")))
        cls.db.create_schema()
        cls.db.create_schema()  # повторное создание не разрушает схему

    def setUp(self):
        self.name = "test-" + uuid4().hex
        self.exp_id = self.db.add_experiment(
            self.name, "UDP_FLOOD", "Synthetic", ["packets", "bytes"], date(2026, 1, 1), True)
        self.addCleanup(self.cleanup_records)

    def cleanup_records(self):
        with self.db.transaction() as cur:
            cur.execute("DELETE FROM mlops.runs WHERE experiment_id = %s", (self.exp_id,))
            cur.execute("DELETE FROM mlops.experiments WHERE id = %s", (self.exp_id,))

    def test_create_and_filter(self):
        self.db.add_run(self.exp_id, "Random Forest", 1, "COMPLETED", .97, .91, 12, "test note")
        rows = [r for r in self.db.report("UDP_FLOOD", date(2026, 1, 1), .9)
                if r[0] == self.exp_id]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][12], Decimal("0.9100"))
        self.assertEqual(rows[0][15], "test note")
        self.assertFalse(any(r[0] == self.exp_id for r in self.db.report("HTTP_FLOOD")))
        self.assertFalse(any(r[0] == self.exp_id for r in self.db.report(min_f1=.99)))

    def test_left_join(self):
        row = next(r for r in self.db.report() if r[0] == self.exp_id)
        self.assertIsNone(row[7])

    def test_duplicate_rollback(self):
        with self.assertRaises(psycopg2.errors.UniqueViolation) as err:
            self.db.add_experiment(self.name, "UDP_FLOOD", "dataset", ["a"], date.today(), True)
        self.assertIn("UNIQUE", friendly_error(err.exception))
        self.assertEqual(sum(r[0] == self.exp_id for r in self.db.report()), 1)

    def test_run_and_note_atomicity(self):
        with self.assertRaises(psycopg2.errors.CheckViolation):
            self.db.add_run(self.exp_id, "RF", 1, "COMPLETED", .9, .8, 10, "   ")
        with self.db.transaction() as cur:
            cur.execute("SELECT count(*) FROM mlops.runs WHERE experiment_id = %s", (self.exp_id,))
            self.assertEqual(cur.fetchone()[0], 0)

    def test_metrics_check(self):
        with self.assertRaises(psycopg2.errors.CheckViolation):
            self.db.add_run(self.exp_id, "RF", 1, "COMPLETED", 1.5, .8, 10)

    def test_integrity_demo(self):
        checks = self.db.check_integrity()
        self.assertEqual(len(checks), 8)
        self.assertTrue(all(ok for _, ok, _ in checks), checks)


if __name__ == "__main__":
    unittest.main()

