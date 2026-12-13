"""MySQL connection and schema setup.

Credentials come from environment variables. They are never hard-coded.
"""

import os
from contextlib import contextmanager
from pathlib import Path

from dotenv import load_dotenv
import pymysql
from pymysql.cursors import DictCursor

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env", override=True)
SCHEMA_PATH = BASE_DIR / "sql" / "schema.sql"

DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
DB_PORT = int(os.getenv("DB_PORT", "3306"))
DB_USER = os.getenv("DB_USER", "root")
DB_PASSWORD = os.getenv("DB_PASSWORD", "")
DB_NAME = os.getenv("DB_NAME", "attendance_db")

_ready = False


class DatabaseError(Exception):
    """Raised when MySQL cannot be reached or the schema cannot be prepared."""


def _connect(database=None):
    try:
        return pymysql.connect(
            host=DB_HOST,
            port=DB_PORT,
            user=DB_USER,
            password=DB_PASSWORD,
            database=database,
            cursorclass=DictCursor,
            autocommit=False,
            charset="utf8mb4",
        )
    except pymysql.MySQLError as exc:
        raise DatabaseError(
            "Cannot connect to MySQL. Check DB_HOST, DB_USER, DB_PASSWORD and DB_NAME in .env."
        ) from exc


def _column_exists(cursor, table_name, column_name):
    cursor.execute(
        """
        SELECT COUNT(*) AS total
        FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND COLUMN_NAME = %s
        """,
        (DB_NAME, table_name, column_name),
    )
    return cursor.fetchone()["total"] > 0


def _add_column(cursor, table_name, column_name, definition):
    if not _column_exists(cursor, table_name, column_name):
        cursor.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {definition}")


def init_db():
    """Create the database and tables if they are missing. Existing rows stay."""
    global _ready
    if _ready:
        return

    server = _connect()
    try:
        with server.cursor() as cursor:
            cursor.execute(
                f"CREATE DATABASE IF NOT EXISTS `{DB_NAME}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
        server.commit()
    finally:
        server.close()

    connection = _connect(DB_NAME)
    try:
        script = SCHEMA_PATH.read_text(encoding="utf-8")
        statements = [part.strip() for part in script.split(";") if part.strip()]
        with connection.cursor() as cursor:
            for statement in statements:
                # Skip comment-only fragments.
                lines = [
                    line for line in statement.splitlines()
                    if line.strip() and not line.strip().startswith("--")
                ]
                if not lines:
                    continue
                cursor.execute(statement)

            # Older databases created from the original schema do not have these columns.
            _add_column(cursor, "teachers", "role", "VARCHAR(20) NOT NULL DEFAULT 'teacher'")
            _add_column(cursor, "teachers", "is_active", "TINYINT(1) NOT NULL DEFAULT 1")
            _add_column(cursor, "classrooms", "teacher_id", "INT NULL")
            _add_column(cursor, "students", "semester", "VARCHAR(30) NULL")
            _add_column(cursor, "students", "photo_path", "VARCHAR(255) NULL")
            _add_column(cursor, "students", "photo_sha256", "CHAR(64) NULL")
            _add_column(cursor, "attendance_sessions", "error_message", "VARCHAR(255) NULL")
        connection.commit()
    except pymysql.MySQLError as exc:
        connection.rollback()
        raise DatabaseError("The database schema could not be prepared.") from exc
    finally:
        connection.close()

    _ready = True


@contextmanager
def get_connection():
    init_db()
    connection = _connect(DB_NAME)
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def teacher_can_access_classroom(cursor, teacher_id, classroom_id):
    cursor.execute(
        """
        SELECT classroom_id, classroom_name, section, teacher_id
        FROM classrooms
        WHERE classroom_id = %s
          AND (
                teacher_id = %s
                OR EXISTS (
                    SELECT 1 FROM teacher_assignments
                    WHERE classroom_id = %s AND teacher_id = %s
                )
          )
        """,
        (classroom_id, teacher_id, classroom_id, teacher_id),
    )
    return cursor.fetchone()


def teacher_assignment(cursor, teacher_id, classroom_id, subject_id):
    cursor.execute(
        """
        SELECT assignment_id
        FROM teacher_assignments
        WHERE teacher_id = %s AND classroom_id = %s AND subject_id = %s
        """,
        (teacher_id, classroom_id, subject_id),
    )
    return cursor.fetchone()


def enrolled_faces(cursor, classroom_id):
    """Load stored embeddings for one classroom. The vectors stay on the server."""
    cursor.execute(
        """
        SELECT s.student_id, s.name, s.usn, e.embedding, e.model_name
        FROM students s
        JOIN student_face_embeddings e ON e.student_id = s.student_id
        WHERE s.classroom_id = %s
        ORDER BY s.student_id, e.encoding_id
        """,
        (classroom_id,),
    )
    grouped = {}
    for row in cursor.fetchall():
        student = grouped.setdefault(
            row["student_id"],
            {
                "student_id": row["student_id"],
                "name": row["name"],
                "usn": row["usn"],
                "embeddings": [],
            },
        )
        student["embeddings"].append(
            {"vector": row["embedding"], "model_name": row["model_name"]}
        )
    return list(grouped.values())
