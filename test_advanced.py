"""Интеграционные тесты расширенных операций LAB2; отдельная тестовая БД."""
import os
import unittest
from uuid import uuid4

import psycopg2
from psycopg2 import sql
from advanced_db import AdvancedDatabase, alter_query, select_query
from db import Config


class BuilderTests(unittest.TestCase):
    def test_requires_output(self):
        with self.assertRaises(ValueError):
            select_query("experiments", [])

    def test_requires_group_fields(self):
        with self.assertRaises(ValueError):
            select_query("experiments", ["a.name"], [("COUNT", "*")])

    def test_rejects_operator_injection(self):
        with self.assertRaises(ValueError):
            select_query("experiments", ["a.name"], filters=[("a.name", "OR 1=1", "x")])

    def test_rejects_type_injection(self):
        with self.assertRaises(ValueError):
            alter_query("experiments", "add_column", new_name="x", data_type="text; DROP TABLE x")

    def test_having_params(self):
        _, params = select_query("experiments", ["a.attack"], [("COUNT", "*")],
                                 ["a.attack"], [("a.name", "~*", "rf")],
                                 [(0, ">", "1")], (2, "DESC"))
        self.assertEqual(params, ("rf", "1"))


@unittest.skipUnless(os.getenv("LAB2_TEST_DB"), "Задайте LAB2_TEST_DB — отдельная тестовая БД")
class AdvancedIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = AdvancedDatabase(Config(os.getenv("PGHOST", "localhost"), int(os.getenv("PGPORT", 5432)),
            os.environ["LAB2_TEST_DB"], os.getenv("PGUSER", "postgres"), os.getenv("PGPASSWORD", "")))
        cls.db.create_schema()

    def setUp(self):
        prefix = "lab2_" + uuid4().hex[:12]
        self.a, self.b = prefix + "_a", prefix + "_b"
        self.names = [self.b, self.a]
        self.addCleanup(self.cleanup_tables)
        with self.db.transaction() as cur:
            cur.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, label text, score integer)").format(
                sql.Identifier("mlops", self.a)))
            cur.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, parent_id integer)").format(
                sql.Identifier("mlops", self.b)))
            cur.execute(sql.SQL("INSERT INTO {} VALUES (%s,%s,%s),(%s,%s,%s),(%s,%s,%s)").format(
                sql.Identifier("mlops", self.a)), (1, "Alpha", 2, 2, "Alpha", 4, 3, "Beta", 9))
            cur.execute(sql.SQL("INSERT INTO {} VALUES (%s,%s),(%s,%s)").format(
                sql.Identifier("mlops", self.b)), (1, 1, 2, 99))

    def cleanup_tables(self):
        with self.db.transaction() as cur:
            for name in self.names:
                cur.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier("mlops", name)))

    def test_alter_and_rollback(self):
        self.db.alter(self.a, "add_column", new_name="extra", data_type="TEXT")
        self.db.alter(self.a, "rename_column", column="extra", new_name="extra2")
        self.db.alter(self.a, "change_type", column="extra2", data_type="INTEGER")
        self.db.alter(self.a, "add_check", column="score", constraint="positive_score", operator=">=", value="0")
        self.db.alter(self.a, "set_not_null", column="label")
        with self.assertRaises(psycopg2.errors.UniqueViolation):
            self.db.alter(self.a, "add_unique", column="label", constraint="unique_label")
        self.assertIn("extra2", dict(self.db.columns(self.a)))
        self.assertNotIn("unique_label", dict(self.db.constraints(self.a)))
        self.db.alter(self.a, "drop_not_null", column="label")
        self.db.alter(self.a, "drop_constraint", constraint="positive_score")
        self.db.alter(self.a, "drop_column", column="extra2")
        new_table = self.a + "_renamed"
        self.names.insert(0, new_table)
        self.db.alter(self.a, "rename_table", new_name=new_table)
        self.assertIn(new_table, self.db.tables())

    def test_unique_and_foreign_key(self):
        self.db.alter(self.a, "add_unique", column="score", constraint="unique_score")
        with self.assertRaises(psycopg2.errors.ForeignKeyViolation):
            self.db.alter(self.b, "add_fk", column="parent_id", constraint="fk_parent",
                          ref_table=self.a, ref_column="id", on_delete="CASCADE", on_update="CASCADE")
        with self.db.transaction() as cur:
            cur.execute(sql.SQL("DELETE FROM {} WHERE parent_id = %s").format(
                sql.Identifier("mlops", self.b)), (99,))
        self.db.alter(self.b, "add_fk", column="parent_id", constraint="fk_parent",
                      ref_table=self.a, ref_column="id", on_delete="CASCADE", on_update="CASCADE")
        self.assertIn("fk_parent", dict(self.db.constraints(self.b)))
        self.db.alter(self.b, "drop_constraint", constraint="fk_parent")
        self.db.alter(self.a, "drop_constraint", constraint="unique_score")

    def test_select_group_having(self):
        headers, rows, _ = self.db.run_select(
            source=self.a, columns=["a.label"], aggregates=[("COUNT", "*"), ("SUM", "a.score")],
            groups=["a.label"], having=[(0, ">", "1")], order=(3, "DESC"))
        self.assertEqual(headers, ["a_label", "agg_1", "agg_2"])
        self.assertEqual(rows, [("Alpha", 2, 6)])

    def test_search_operators(self):
        for op, pattern, count in (("LIKE", "Al%", 2), ("~", "^A", 2), ("~*", "^a", 2),
                                   ("!~", "^A", 1), ("!~*", "^a", 1)):
            _, rows, _ = self.db.run_select(source=self.a, columns=["a.id"],
                                             filters=[("a.label", op, pattern)])
            self.assertEqual(len(rows), count)

    def test_joins(self):
        for kind, count in (("INNER", 1), ("LEFT", 3), ("RIGHT", 2), ("FULL", 4)):
            _, rows, _ = self.db.run_select(source=self.a, columns=["a.id", "b.id"],
                                           join=(self.b, kind, "id", "parent_id"))
            self.assertEqual(len(rows), count)

    def test_strings(self):
        _, values = self.db.string_functions(" Ab ", "Z", 2, 2, 6, "*")
        self.assertEqual(values, (" Ab ", " AB ", " ab ", "Ab", "Ab", "** Ab ", " Ab **", " Ab Z", " Ab Z"))


if __name__ == "__main__":
    unittest.main()
