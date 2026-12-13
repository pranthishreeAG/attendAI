import unittest
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent
SCHEMA_PATH = BASE_DIR / "sql" / "schema.sql"
DB_PATH = BASE_DIR / "db.py"


class DatabaseMigrationTests(unittest.TestCase):
    def test_schema_defines_role_and_active_columns(self):
        schema = SCHEMA_PATH.read_text(encoding="utf-8")
        self.assertIn("role VARCHAR(20) NOT NULL DEFAULT 'teacher'", schema)
        self.assertIn("is_active TINYINT(1) NOT NULL DEFAULT 1", schema)

    def test_compatibility_migration_is_additive(self):
        db_source = DB_PATH.read_text(encoding="utf-8")
        self.assertIn(
            '_add_column(cursor, "teachers", "role", '
            '"VARCHAR(20) NOT NULL DEFAULT \'teacher\'")',
            db_source,
        )
        self.assertIn(
            '_add_column(cursor, "teachers", "is_active", '
            '"TINYINT(1) NOT NULL DEFAULT 1")',
            db_source,
        )


if __name__ == "__main__":
    unittest.main()
