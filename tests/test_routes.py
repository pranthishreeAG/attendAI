import csv
import unittest
import io
import os
import re
import uuid
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import app as attendance_app


class FakeCursor:
    def __init__(self, role="teacher", is_active=1, duplicate_email=False):
        self.role = role
        self.is_active = is_active
        self.duplicate_email = duplicate_email
        self.lastrowid = 99
        self.params = None
        self.executed_sql = None

    def execute(self, sql, params=None):
        self.sql = sql
        self.executed_sql = sql
        self.params = params

    def fetchone(self):
        sql = getattr(self, "sql", "")
        if "SELECT role, is_active" in sql:
            return {"role": self.role, "is_active": self.is_active}
        if "SELECT teacher_id FROM teachers WHERE email" in sql:
            return {"teacher_id": 12} if self.duplicate_email else None
        if "SELECT teacher_id, name, email, password_hash, role, is_active" in sql:
            return {
                "teacher_id": 7,
                "name": "Account",
                "email": "account@college.edu",
                "password_hash": attendance_app.generate_password_hash("long-password"),
                "role": self.role,
                "is_active": self.is_active,
            }
        if "FROM teachers WHERE email" in sql:
            return None
        return None

    def fetchall(self):
        sql = getattr(self, "sql", "")
        if "SELECT teacher_id, name, email, role, is_active" in sql:
            return [
                {
                    "teacher_id": 1,
                    "name": "Teacher One",
                    "email": "teacher1@college.edu",
                    "role": "teacher",
                    "is_active": 1,
                },
                {
                    "teacher_id": 2,
                    "name": "Teacher Two",
                    "email": "teacher2@college.edu",
                    "role": "teacher",
                    "is_active": 0,
                },
            ]
        return []


class FakeConnection:
    def __init__(self, role="teacher", is_active=1, duplicate_email=False):
        self.role = role
        self.is_active = is_active
        self.duplicate_email = duplicate_email
        self.cursor_instance = FakeCursor(role, is_active, duplicate_email)

    @contextmanager
    def cursor(self):
        yield self.cursor_instance


@contextmanager
def fake_get_connection(role="teacher", is_active=1, duplicate_email=False):
    yield FakeConnection(role, is_active, duplicate_email)


class AttendanceSecurityCursor:
    def __init__(
        self,
        role="teacher",
        session_status="pending_review",
        session_teacher_id=1,
        claim_rowcount=1,
    ):
        self.role = role
        self.session_status = session_status
        self.session_teacher_id = session_teacher_id
        self.claim_rowcount = claim_rowcount
        self.executed_sql = None
        self.params = None
        self.rowcount = 1

    def execute(self, sql, params=None):
        self.executed_sql = sql
        self.params = params
        if "UPDATE attendance_sessions" in sql and "session_status = 'confirmed'" in sql:
            self.rowcount = self.claim_rowcount

    def fetchone(self):
        sql = self.executed_sql or ""
        if "SELECT role, is_active" in sql:
            return {"role": self.role, "is_active": 1}
        if "SELECT assignment_id" in sql:
            return {"assignment_id": 1}
        if "SELECT * FROM attendance_sessions" in sql:
            return {
                "session_id": 10,
                "teacher_id": self.session_teacher_id,
                "classroom_id": 1,
                "subject_id": 2,
                "attendance_date": attendance_app.date(2026, 12, 7),
                "session_status": self.session_status,
            }
        return None

    def fetchall(self):
        sql = self.executed_sql or ""
        if "FROM attendance_records r" in sql:
            all_records = [
                {
                    "attendance_id": 101,
                    "session_id": 10,
                    "student_id": 1,
                    "name": "Own Student",
                    "usn": "USN001",
                    "subject_id": 2,
                    "attendance_date": attendance_app.date(2026, 12, 7),
                    "status": "present",
                    "verification_status": "teacher_confirmed",
                    "_teacher_id": 1,
                },
                {
                    "attendance_id": 102,
                    "session_id": 11,
                    "student_id": 2,
                    "name": "Other Student",
                    "usn": "USN002",
                    "subject_id": 2,
                    "attendance_date": attendance_app.date(2026, 12, 7),
                    "status": "absent",
                    "verification_status": "teacher_confirmed",
                    "_teacher_id": 2,
                },
            ]
            if self.role == "administrator":
                return all_records
            if "sess.teacher_id = %s" not in sql:
                return all_records
            return [record for record in all_records if record["_teacher_id"] == self.params[-1]]
        if "FROM students s" in sql:
            return [{
                "student_id": 1,
                "name": "Student",
                "usn": "USN001",
                "classroom_id": 1,
                "semester": None,
                "classroom_name": "Room",
                "section": "A",
                "has_embedding": True,
            }]
        return []


class AttendanceSecurityConnection:
    def __init__(
        self,
        role="teacher",
        session_status="pending_review",
        session_teacher_id=1,
        claim_rowcount=1,
    ):
        self.cursor_instance = AttendanceSecurityCursor(
            role,
            session_status,
            session_teacher_id,
            claim_rowcount,
        )

    @contextmanager
    def cursor(self):
        yield self.cursor_instance


@contextmanager
def attendance_security_connection(
    role="teacher",
    session_status="pending_review",
    session_teacher_id=1,
    claim_rowcount=1,
):
    yield AttendanceSecurityConnection(
        role,
        session_status,
        session_teacher_id,
        claim_rowcount,
    )


class AttendanceEditCursor:
    def __init__(self, state):
        self.state = state
        self.executed_sql = None
        self.params = None

    def execute(self, sql, params=None):
        self.executed_sql = sql
        self.params = params
        if "UPDATE attendance_records" in sql:
            self.state["updates"].append(params)

    def fetchone(self):
        sql = self.executed_sql or ""
        if "SELECT role, is_active" in sql:
            return {"role": self.state["role"], "is_active": 1}
        if "FROM attendance_records r" in sql and "FOR UPDATE" in sql:
            if not self.state["record_exists"]:
                return None
            return {
                "attendance_id": 101,
                "session_id": 10,
                "teacher_id": self.state["record_teacher_id"],
                "classroom_id": self.state["classroom_id"],
                "session_status": self.state["session_status"],
            }
        if "SELECT assignment_id" in sql:
            return {"assignment_id": 1} if self.state["assigned"] else None
        return None


class AttendanceEditConnection:
    def __init__(self, state):
        self.cursor_instance = AttendanceEditCursor(state)

    @contextmanager
    def cursor(self):
        yield self.cursor_instance


@contextmanager
def attendance_edit_connection(state):
    yield AttendanceEditConnection(state)


class AttendanceImageCursor:
    def __init__(self, session_teacher_id=1, assigned=True, unknown_proposal=True):
        self.session_teacher_id = session_teacher_id
        self.assigned = assigned
        self.unknown_proposal = unknown_proposal
        self.sql = ""

    def execute(self, sql, params=None):
        self.sql = sql

    def fetchone(self):
        if "SELECT role, is_active" in self.sql:
            return {"role": "teacher", "is_active": 1}
        if "FROM attendance_sessions WHERE session_id" in self.sql:
            return {
                "teacher_id": self.session_teacher_id,
                "classroom_id": 1,
                "subject_id": 2,
            }
        if "SELECT assignment_id" in self.sql:
            return {"assignment_id": 1} if self.assigned else None
        if "FROM attendance_proposals" in self.sql:
            return {"proposal_id": 3} if self.unknown_proposal else None
        return None


class AttendanceImageConnection:
    def __init__(self, session_teacher_id=1, assigned=True, unknown_proposal=True):
        self.cursor_instance = AttendanceImageCursor(
            session_teacher_id,
            assigned,
            unknown_proposal,
        )

    @contextmanager
    def cursor(self):
        yield self.cursor_instance


@contextmanager
def attendance_image_connection(session_teacher_id=1, assigned=True, unknown_proposal=True):
    yield AttendanceImageConnection(session_teacher_id, assigned, unknown_proposal)


class AttendanceUploadCursor:
    def __init__(self, state, fail_on_proposal_persist=False, proposal_exception=None):
        self.state = state
        self.fail_on_proposal_persist = fail_on_proposal_persist
        self.proposal_exception = proposal_exception or attendance_app.pymysql.MySQLError
        self.executed_sql = None
        self.params = None
        self.lastrowid = 99
        self.rowcount = 0

    def execute(self, sql, params=None):
        self.executed_sql = sql
        self.params = params
        self.rowcount = 0
        if "INSERT INTO attendance_sessions" in sql:
            self.state["session_id"] = self.lastrowid
            self.state["teacher_id"] = params[0]
            self.state["session_status"] = "processing"
        elif "SET session_status = 'pending_review'" in sql:
            if self.fail_on_proposal_persist:
                raise self.proposal_exception("proposal persistence failed")
            self.state["session_status"] = "pending_review"
        elif "WHERE session_id = %s AND teacher_id = %s" in sql:
            session_id = params[1]
            teacher_id = params[2]
            if (
                self.state["session_id"] == session_id
                and self.state["teacher_id"] == teacher_id
                and self.state["session_status"] == "processing"
            ):
                self.state["session_status"] = "failed"
                self.rowcount = 1

    def fetchone(self):
        sql = self.executed_sql or ""
        if "FROM classrooms" in sql:
            return {
                "classroom_id": 1,
                "classroom_name": "Room",
                "section": "A",
                "teacher_id": None,
            }
        if "SELECT assignment_id" in sql:
            return {"assignment_id": 1}
        if "SELECT session_id FROM attendance_sessions" in sql:
            return None
        return None

    def fetchall(self):
        return []


class AttendanceUploadConnection:
    def __init__(self, state, fail_on_proposal_persist=False, proposal_exception=None):
        self.state = state
        self.cursor_instance = AttendanceUploadCursor(
            state,
            fail_on_proposal_persist,
            proposal_exception,
        )

    @contextmanager
    def cursor(self):
        yield self.cursor_instance


@contextmanager
def attendance_upload_connection(state, fail_on_proposal_persist=False, proposal_exception=None):
    previous_state = dict(state)
    connection = AttendanceUploadConnection(
        state,
        fail_on_proposal_persist,
        proposal_exception,
    )
    try:
        yield connection
        state["commits"] += 1
    except Exception:
        state.clear()
        state.update(previous_state)
        state["rollbacks"] += 1
        raise


class ConfirmationRollbackCursor:
    def __init__(self, connection):
        self.connection = connection
        self.executed_sql = None
        self.params = None
        self.rowcount = 0

    def execute(self, sql, params=None):
        self.executed_sql = sql
        self.params = params
        self.rowcount = 0
        if "UPDATE attendance_sessions" in sql and "session_status = 'confirmed'" in sql:
            if self.connection.session_status == "pending_review":
                self.connection.session_status = "confirmed"
                self.rowcount = 1
        elif "UPDATE attendance_records" in sql:
            attendance_id = params[-1]
            if attendance_id == 101:
                self.connection.updated_record_ids.append(attendance_id)
                self.rowcount = 1

    def fetchone(self):
        sql = self.executed_sql or ""
        if "SELECT role, is_active" in sql:
            return {"role": "teacher", "is_active": 1}
        if "SELECT assignment_id" in sql:
            return {"assignment_id": 1}
        if "SELECT * FROM attendance_sessions" in sql:
            return {
                "session_id": 10,
                "teacher_id": 1,
                "classroom_id": 1,
                "subject_id": 2,
                "attendance_date": attendance_app.date(2026, 12, 7),
                "session_status": self.connection.session_status,
            }
        if "SELECT attendance_id, session_id FROM attendance_records" in sql:
            attendance_id = {1: 101, 2: 102}[self.params[0]]
            return {"attendance_id": attendance_id, "session_id": 10}
        return None

    def fetchall(self):
        sql = self.executed_sql or ""
        if "FROM students s" in sql:
            return [
                {
                    "student_id": student_id,
                    "name": "Student {}".format(student_id),
                    "usn": "USN00{}".format(student_id),
                    "classroom_id": 1,
                    "semester": None,
                    "classroom_name": "Room",
                    "section": "A",
                    "has_embedding": True,
                }
                for student_id in (1, 2)
            ]
        return []


class ConfirmationRollbackConnection:
    def __init__(self):
        self.session_status = "pending_review"
        self.updated_record_ids = []
        self.committed = False
        self.rolled_back = False
        self.cursor_instance = ConfirmationRollbackCursor(self)

    @contextmanager
    def cursor(self):
        yield self.cursor_instance

    def commit(self):
        self.committed = True

    def rollback(self):
        self.session_status = "pending_review"
        self.updated_record_ids.clear()
        self.rolled_back = True


@contextmanager
def confirmation_rollback_connection(connection):
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise


class StatusCursor:
    def __init__(self, target_role="teacher", target_exists=True, database_error=False):
        self.target_role = target_role
        self.target_exists = target_exists
        self.database_error = database_error
        self.executed_sql = None
        self.params = None

    def execute(self, sql, params=None):
        self.executed_sql = sql
        self.params = params

    def fetchone(self):
        if "SELECT teacher_id, name, email, role, is_active" in self.executed_sql:
            if not self.target_exists or self.target_role != "teacher":
                return None
            return {
                "teacher_id": 7,
                "name": "New Teacher",
                "email": "new@college.edu",
                "role": "teacher",
                "is_active": 1,
                "password_hash": "sensitive",
            }
        return None


class StatusConnection:
    def __init__(self, target_role="teacher", target_exists=True, database_error=False):
        self.cursor_instance = StatusCursor(target_role, target_exists, database_error)

    @contextmanager
    def cursor(self):
        yield self.cursor_instance


@contextmanager
def status_get_connection(admin_role="administrator", target_role="teacher", target_exists=True, database_error=False):
    calls = getattr(status_get_connection, "calls", 0) + 1
    status_get_connection.calls = calls
    if calls == 1:
        yield FakeConnection(admin_role, 1)
    elif database_error:
        raise attendance_app.DatabaseError("Database unavailable")
        yield
    else:
        yield StatusConnection(target_role, target_exists)


class RouteTests(unittest.TestCase):
    def setUp(self):
        self._security_config = {
            "CSRF_ENABLED": attendance_app.app.config.get("CSRF_ENABLED"),
            "RATELIMIT_ENABLED": attendance_app.app.config.get("RATELIMIT_ENABLED"),
        }
        attendance_app.app.config["CSRF_ENABLED"] = False
        attendance_app.app.config["RATELIMIT_ENABLED"] = False
        self.addCleanup(self._restore_security_config)
        self.client = attendance_app.app.test_client()

    def _restore_security_config(self):
        for key, value in self._security_config.items():
            attendance_app.app.config[key] = value

    def _csrf_token_for(self, client):
        page = client.get("/login")
        token_match = re.search(
            rb'name="csrf-token" content="([^"]+)"',
            page.data,
        )
        self.assertIsNotNone(token_match)
        return token_match.group(1).decode("ascii")

    def test_health(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["success"])

    def test_dashboard_requires_login(self):
        response = self.client.get("/dashboard")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])

    def test_login_page_loads(self):
        response = self.client.get("/login")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Create a teacher account", response.data)
        self.assertRegex(response.data, rb'name="csrf-token" content="[^"]+"')

    def test_auth_endpoints_reject_missing_csrf_token(self):
        with patch.dict(attendance_app.app.config, {"CSRF_ENABLED": True}):
            page = self.client.get("/login")
            token_match = re.search(
                rb'name="csrf-token" content="([^"]+)"',
                page.data,
            )
            self.assertIsNotNone(token_match)
            token = token_match.group(1).decode("ascii")

            for path in ("/api/auth/login", "/api/auth/register"):
                missing = self.client.post(path, json={})
                self.assertEqual(missing.status_code, 400)
                self.assertEqual(missing.get_json()["error_code"], "CSRF_FAILED")

                valid = self.client.post(
                    path,
                    json={},
                    headers={"X-CSRF-Token": token},
                )
                self.assertEqual(valid.status_code, 400)
                self.assertNotEqual(valid.get_json()["error_code"], "CSRF_FAILED")

    def test_attendance_upload_rejects_missing_csrf_token(self):
        with patch.dict(attendance_app.app.config, {"CSRF_ENABLED": True}):
            with patch.object(
                attendance_app,
                "get_connection",
                side_effect=AssertionError("CSRF rejection must precede database access"),
            ):
                response = self.client.post(
                    "/api/attendance/upload",
                    data={},
                    content_type="multipart/form-data",
                )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error_code"], "CSRF_FAILED")

    def test_attendance_upload_accepts_token_from_the_current_session(self):
        with patch.dict(attendance_app.app.config, {"CSRF_ENABLED": True}):
            token = self._csrf_token_for(self.client)
            with self.client.session_transaction() as flask_session:
                flask_session["teacher_id"] = 1
                flask_session["teacher_name"] = "Teacher One"
                flask_session["teacher_email"] = "teacher1@college.edu"
                flask_session["role"] = "teacher"
                flask_session["is_active"] = True

            with patch.object(
                attendance_app,
                "get_connection",
                lambda: fake_get_connection("teacher", 1),
            ):
                response = self.client.post(
                    "/api/attendance/upload",
                    data={},
                    content_type="multipart/form-data",
                    headers={"X-CSRF-Token": token},
                )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error_code"], "MISSING_FIELDS")

    def test_admin_mutation_rejects_missing_csrf_token_before_database_access(self):
        with patch.dict(attendance_app.app.config, {"CSRF_ENABLED": True}):
            with self.client.session_transaction() as flask_session:
                flask_session["teacher_id"] = 2
                flask_session["teacher_name"] = "Administrator"
                flask_session["teacher_email"] = "admin@college.edu"
                flask_session["role"] = "administrator"
                flask_session["is_active"] = True

            with patch.object(
                attendance_app,
                "get_connection",
                side_effect=AssertionError("CSRF rejection must precede database access"),
            ):
                response = self.client.post(
                    "/api/admin/teachers",
                    json={},
                )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error_code"], "CSRF_FAILED")

    def test_logout_rejects_missing_csrf_token_and_preserves_session(self):
        with patch.dict(attendance_app.app.config, {"CSRF_ENABLED": True}):
            with self.client.session_transaction() as flask_session:
                flask_session["teacher_id"] = 1
                flask_session["role"] = "teacher"
                flask_session["is_active"] = True

            with patch.object(
                attendance_app,
                "get_connection",
                side_effect=AssertionError("CSRF rejection must precede database access"),
            ):
                response = self.client.post("/api/auth/logout")

            with self.client.session_transaction() as flask_session:
                self.assertEqual(flask_session["teacher_id"], 1)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error_code"], "CSRF_FAILED")

    def test_csrf_token_from_another_session_is_rejected(self):
        with patch.dict(attendance_app.app.config, {"CSRF_ENABLED": True}):
            current_session_token = self._csrf_token_for(self.client)
            other_client = attendance_app.app.test_client()
            other_session_token = self._csrf_token_for(other_client)
            self.assertNotEqual(current_session_token, other_session_token)

            response = self.client.post(
                "/api/auth/login",
                json={},
                headers={"X-CSRF-Token": other_session_token},
            )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error_code"], "CSRF_FAILED")

    def test_login_and_registration_are_rate_limited(self):
        with patch.dict(attendance_app.app.config, {"RATELIMIT_ENABLED": True}):
            for path in ("/api/auth/login", "/api/auth/register"):
                remote_address = "rate-test-" + uuid.uuid4().hex
                responses = [
                    self.client.post(
                        path,
                        json={},
                        environ_overrides={"REMOTE_ADDR": remote_address},
                    )
                    for _ in range(6)
                ]
                self.assertEqual(responses[-1].status_code, 429)
                self.assertEqual(responses[-1].get_json()["error_code"], "RATE_LIMITED")

    def test_login_rejects_empty_json(self):
        response = self.client.post("/api/auth/login", json={})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.get_json()["success"])

    def test_register_rejects_short_password(self):
        response = self.client.post("/api/auth/register", json={
            "name": "Ada Lovelace",
            "email": "ada@college.edu",
            "password": "short",
        })
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error_code"], "WEAK_PASSWORD")

    def test_students_require_login(self):
        response = self.client.get("/api/students")
        self.assertEqual(response.status_code, 401)

    def test_teacher_session_can_open_dashboard(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["teacher_name"] = "Teacher One"
            flask_session["teacher_email"] = "teacher@college.edu"
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("teacher", 1),
        ):
            response = self.client.get("/dashboard")
        self.assertEqual(response.status_code, 200)

    def test_administrator_session_is_redirected_away_from_teacher_dashboard(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 2
            flask_session["teacher_name"] = "Administrator"
            flask_session["teacher_email"] = "admin@college.edu"
            flask_session["role"] = "administrator"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("administrator", 1),
        ):
            response = self.client.get("/dashboard")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/admin/dashboard", response.headers["Location"])

    def test_me_reports_role_and_account_status(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["teacher_name"] = "Teacher One"
            flask_session["teacher_email"] = "teacher@college.edu"
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("teacher", 1),
        ):
            response = self.client.get("/api/auth/me")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()["data"]
        self.assertEqual(data["role"], "teacher")
        self.assertTrue(data["is_active"])

    def test_inactive_session_is_cleared(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["role"] = "teacher"
            flask_session["is_active"] = False
        response = self.client.get("/dashboard")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])
        with self.client.session_transaction() as flask_session:
            self.assertNotIn("teacher_id", flask_session)

    def test_role_change_invalidates_existing_session(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("administrator", 1),
        ):
            response = self.client.get("/api/auth/me")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.get_json()["error_code"], "ACCOUNT_CHANGED")
        with self.client.session_transaction() as flask_session:
            self.assertNotIn("teacher_id", flask_session)

    def test_public_registration_ignores_requested_administrator_role(self):
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("teacher", 1),
        ):
            response = self.client.post("/api/auth/register", json={
                "name": "Public Teacher",
                "email": "public@college.edu",
                "password": "long-password",
                "role": "administrator",
            })
        self.assertEqual(response.status_code, 201)
        self.assertIn("Wait for administrator approval", response.get_json()["message"])
        data = response.get_json()["data"]["teacher"]
        self.assertEqual(data["role"], "teacher")
        self.assertFalse(data["is_active"])

    def test_login_rejects_inactive_account(self):
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("teacher", 0),
        ):
            response = self.client.post("/api/auth/login", json={
                "email": "account@college.edu",
                "password": "long-password",
            })
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()["error_code"], "ACCOUNT_INACTIVE")

    def test_administrator_login_returns_administrator_role(self):
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("administrator", 1),
        ):
            response = self.client.post("/api/auth/login", json={
                "email": "account@college.edu",
                "password": "long-password",
            })
        self.assertEqual(response.status_code, 200)
        data = response.get_json()["data"]["teacher"]
        self.assertEqual(data["role"], "administrator")
        self.assertTrue(data["is_active"])

    def test_admin_teachers_requires_authentication(self):
        response = self.client.get("/api/admin/teachers")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.get_json()["error_code"], "UNAUTHORIZED")

    def test_admin_teachers_denies_teacher_access(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["teacher_name"] = "Teacher One"
            flask_session["teacher_email"] = "teacher1@college.edu"
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("teacher", 1),
        ):
            response = self.client.get("/api/admin/teachers")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()["error_code"], "FORBIDDEN")

    def test_admin_teachers_lists_safe_teacher_fields(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 2
            flask_session["teacher_name"] = "Administrator"
            flask_session["teacher_email"] = "admin@college.edu"
            flask_session["role"] = "administrator"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("administrator", 1),
        ):
            response = self.client.get("/api/admin/teachers")
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        teachers = payload["data"]["teachers"]
        self.assertEqual(len(teachers), 2)
        expected_keys = {
            "teacher_id",
            "name",
            "email",
            "role",
            "is_active",
        }
        for teacher in teachers:
            self.assertEqual(set(teacher.keys()), expected_keys)
            self.assertNotIn("password_hash", teacher)
            self.assertIsInstance(teacher["is_active"], bool)

    def test_admin_teachers_database_error_returns_503(self):
        @contextmanager
        def database_error_connection():
            raise attendance_app.DatabaseError("Database unavailable")
            yield

        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 2
            flask_session["teacher_name"] = "Administrator"
            flask_session["teacher_email"] = "admin@college.edu"
            flask_session["role"] = "administrator"
            flask_session["is_active"] = True

        connection_calls = {"count": 0}

        def get_connection_for_request():
            connection_calls["count"] += 1
            if connection_calls["count"] == 1:
                return fake_get_connection("administrator", 1)
            return database_error_connection()

        with patch.object(
            attendance_app,
            "get_connection",
            get_connection_for_request,
        ):
            response = self.client.get("/api/admin/teachers")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()["error_code"], "DATABASE_UNAVAILABLE")

    def test_admin_create_teacher_requires_authentication(self):
        response = self.client.post("/api/admin/teachers", json={
            "name": "New Teacher",
            "email": "new@college.edu",
            "password": "valid-password",
        })
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.get_json()["error_code"], "UNAUTHORIZED")

    def test_admin_create_teacher_denies_teacher_access(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["teacher_name"] = "Teacher One"
            flask_session["teacher_email"] = "teacher1@college.edu"
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("teacher", 1),
        ):
            response = self.client.post("/api/admin/teachers", json={
                "name": "New Teacher",
                "email": "new@college.edu",
                "password": "valid-password",
            })
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()["error_code"], "FORBIDDEN")

    def test_admin_create_teacher_validates_fields_and_password(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 2
            flask_session["teacher_name"] = "Administrator"
            flask_session["teacher_email"] = "admin@college.edu"
            flask_session["role"] = "administrator"
            flask_session["is_active"] = True

        cases = [
            ({"name": "", "email": "new@college.edu", "password": "valid-password"}, "INVALID_FIELDS"),
            ({"name": "New Teacher", "email": "invalid", "password": "valid-password"}, "INVALID_EMAIL"),
            ({"name": "New Teacher", "email": "new@college.edu", "password": "short"}, "WEAK_PASSWORD"),
        ]
        for body, error_code in cases:
            with self.subTest(error_code=error_code):
                with patch.object(
                    attendance_app,
                    "get_connection",
                    lambda: fake_get_connection("administrator", 1),
                ):
                    response = self.client.post("/api/admin/teachers", json=body)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.get_json()["error_code"], error_code)

    def test_admin_create_teacher_hashes_and_forces_teacher_status(self):
        connection = FakeConnection("administrator", 1)

        @contextmanager
        def admin_connection():
            yield connection

        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 2
            flask_session["teacher_name"] = "Administrator"
            flask_session["teacher_email"] = "admin@college.edu"
            flask_session["role"] = "administrator"
            flask_session["is_active"] = True
        with patch.object(attendance_app, "get_connection", admin_connection):
            response = self.client.post("/api/admin/teachers", json={
                "name": "  New Teacher  ",
                "email": "  NEW@COLLEGE.EDU ",
                "password": "valid-password",
                "role": "administrator",
                "is_active": 0,
            })

        self.assertEqual(response.status_code, 201)
        payload = response.get_json()["data"]["teacher"]
        self.assertEqual(payload["role"], "teacher")
        self.assertTrue(payload["is_active"])
        inserted_params = None
        for item in [connection.cursor_instance]:
            if "INSERT INTO teachers" in item.executed_sql:
                inserted_params = item.params
        self.assertIsNotNone(inserted_params)
        name, email, password_hash = inserted_params
        self.assertEqual(name, "New Teacher")
        self.assertEqual(email, "new@college.edu")
        self.assertTrue(attendance_app.check_password_hash(password_hash, "valid-password"))

    def test_admin_create_teacher_duplicate_email_returns_409(self):
        connection = FakeConnection("administrator", 1, duplicate_email=True)

        @contextmanager
        def admin_connection():
            yield connection

        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 2
            flask_session["teacher_name"] = "Administrator"
            flask_session["teacher_email"] = "admin@college.edu"
            flask_session["role"] = "administrator"
            flask_session["is_active"] = True
        with patch.object(attendance_app, "get_connection", admin_connection):
            response = self.client.post("/api/admin/teachers", json={
                "name": "New Teacher",
                "email": "existing@college.edu",
                "password": "valid-password",
            })

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()["error_code"], "EMAIL_EXISTS")

    def test_admin_create_teacher_database_error_returns_503(self):
        connection_calls = {"count": 0}

        @contextmanager
        def error_connection():
            connection_calls["count"] += 1
            if connection_calls["count"] == 1:
                yield FakeConnection("administrator", 1)
            else:
                raise attendance_app.DatabaseError("Database unavailable")
                yield

        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 2
            flask_session["teacher_name"] = "Administrator"
            flask_session["teacher_email"] = "admin@college.edu"
            flask_session["role"] = "administrator"
            flask_session["is_active"] = True
        with patch.object(attendance_app, "get_connection", error_connection):
            response = self.client.post("/api/admin/teachers", json={
                "name": "New Teacher",
                "email": "new@college.edu",
                "password": "valid-password",
            })

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()["error_code"], "DATABASE_UNAVAILABLE")

    def test_admin_update_status_requires_authentication(self):
        response = self.client.patch(
            "/api/admin/teachers/7/status",
            json={"is_active": False},
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.get_json()["error_code"], "UNAUTHORIZED")

    def test_admin_update_status_denies_teacher_access(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["teacher_name"] = "Teacher One"
            flask_session["teacher_email"] = "teacher1@college.edu"
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("teacher", 1),
        ):
            response = self.client.patch(
                "/api/admin/teachers/7/status",
                json={"is_active": False},
            )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()["error_code"], "FORBIDDEN")

    def test_admin_update_status_rejects_missing_or_invalid_value(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 2
            flask_session["teacher_name"] = "Administrator"
            flask_session["teacher_email"] = "admin@college.edu"
            flask_session["role"] = "administrator"
            flask_session["is_active"] = True

        for body in ({}, {"is_active": "true"}, {"is_active": 1}, {"is_active": None}):
            with self.subTest(body=body):
                with patch.object(
                    attendance_app,
                    "get_connection",
                    lambda: fake_get_connection("administrator", 1),
                ):
                    response = self.client.patch(
                        "/api/admin/teachers/7/status",
                        json=body,
                    )
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.get_json()["error_code"], "INVALID_STATUS")

    def test_admin_can_activate_and_deactivate_teacher(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 2
            flask_session["teacher_name"] = "Administrator"
            flask_session["teacher_email"] = "admin@college.edu"
            flask_session["role"] = "administrator"
            flask_session["is_active"] = True

        for requested_status in (True, False):
            status_get_connection.calls = 0
            with self.subTest(is_active=requested_status):
                with patch.object(
                    attendance_app,
                    "get_connection",
                    lambda: status_get_connection(
                        target_role="teacher",
                        target_exists=True,
                    ),
                ):
                    response = self.client.patch(
                        "/api/admin/teachers/7/status",
                        json={"is_active": requested_status},
                    )
                self.assertEqual(response.status_code, 200)
                teacher = response.get_json()["data"]["teacher"]
                self.assertEqual(teacher["is_active"], requested_status)
                self.assertNotIn("password_hash", response.get_json()["data"]["teacher"])

    def test_admin_update_status_unknown_teacher_returns_404(self):
        status_get_connection.calls = 0
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 2
            flask_session["teacher_name"] = "Administrator"
            flask_session["teacher_email"] = "admin@college.edu"
            flask_session["role"] = "administrator"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: status_get_connection(target_exists=False),
        ):
            response = self.client.patch(
                "/api/admin/teachers/999/status",
                json={"is_active": False},
            )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.get_json()["error_code"], "NOT_FOUND")

    def test_admin_update_status_never_modifies_administrator_target(self):
        status_get_connection.calls = 0
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 2
            flask_session["teacher_name"] = "Administrator"
            flask_session["teacher_email"] = "admin@college.edu"
            flask_session["role"] = "administrator"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: status_get_connection(target_role="administrator", target_exists=True),
        ):
            response = self.client.patch(
                "/api/admin/teachers/7/status",
                json={"is_active": False},
            )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.get_json()["error_code"], "NOT_FOUND")

    def test_admin_update_status_database_error_returns_503(self):
        status_get_connection.calls = 0
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 2
            flask_session["teacher_name"] = "Administrator"
            flask_session["teacher_email"] = "admin@college.edu"
            flask_session["role"] = "administrator"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: status_get_connection(database_error=True),
        ):
            response = self.client.patch(
                "/api/admin/teachers/7/status",
                json={"is_active": False},
            )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()["error_code"], "DATABASE_UNAVAILABLE")

    def test_admin_dashboard_requires_authentication(self):
        response = self.client.get("/admin/dashboard")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])

    def test_admin_dashboard_denies_teacher_access(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["teacher_name"] = "Teacher One"
            flask_session["teacher_email"] = "teacher1@college.edu"
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("teacher", 1),
        ):
            response = self.client.get("/admin/dashboard")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/dashboard", response.headers["Location"])

    def test_administrator_can_open_admin_pages(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 2
            flask_session["teacher_name"] = "Administrator"
            flask_session["teacher_email"] = "admin@college.edu"
            flask_session["role"] = "administrator"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("administrator", 1),
        ):
            dashboard = self.client.get("/admin/dashboard")
            teachers = self.client.get("/admin/teachers")
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn(b"Administrator Dashboard", dashboard.data)
        self.assertEqual(teachers.status_code, 200)
        self.assertIn(b"Teacher Management", teachers.data)

    def test_teacher_cannot_open_academic_admin_pages(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["teacher_name"] = "Teacher One"
            flask_session["teacher_email"] = "teacher1@college.edu"
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("teacher", 1),
        ):
            for path in (
                "/admin/students",
                "/admin/classrooms",
                "/admin/subjects",
                "/admin/assignments",
            ):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 302)
                self.assertIn("/dashboard", response.headers["Location"])

    def test_teacher_cannot_register_modify_or_delete_students(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["teacher_name"] = "Teacher One"
            flask_session["teacher_email"] = "teacher1@college.edu"
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("teacher", 1),
        ):
            post_response = self.client.post("/api/students")
            put_response = self.client.put("/api/students/7", json={"name": "Changed"})
            delete_response = self.client.delete("/api/students/7")
            photo_response = self.client.post("/api/students/7/photo")
        for response in (post_response, put_response, delete_response, photo_response):
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.get_json()["error_code"], "FORBIDDEN")

    def test_teacher_cannot_create_edit_classrooms(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["teacher_name"] = "Teacher One"
            flask_session["teacher_email"] = "teacher1@college.edu"
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("teacher", 1),
        ):
            post_response = self.client.post(
                "/api/classrooms",
                json={"classroom_name": "Test", "section": "A"},
            )
            put_response = self.client.put(
                "/api/classrooms/7",
                json={"classroom_name": "Changed", "section": "B"},
            )
        self.assertEqual(post_response.status_code, 403)
        self.assertEqual(put_response.status_code, 403)

    def test_teacher_classroom_page_has_read_only_controls(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["teacher_name"] = "Teacher One"
            flask_session["teacher_email"] = "teacher1@college.edu"
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("teacher", 1),
        ):
            classrooms = self.client.get("/classrooms")
            dashboard = self.client.get("/dashboard")

        self.assertEqual(classrooms.status_code, 200)
        for forbidden_control in (
            b'id="classroomForm"',
            b'id="subjectForm"',
            b'id="editClassroomForm"',
        ):
            self.assertNotIn(forbidden_control, classrooms.data)
        self.assertIn(b'id="classroomStudentsForm"', classrooms.data)
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn(b"View students", dashboard.data)
        self.assertIn(b"View your assigned classrooms and subjects", dashboard.data)

    def test_assignment_requires_active_teacher_and_valid_ids(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 2
            flask_session["teacher_name"] = "Administrator"
            flask_session["teacher_email"] = "admin@college.edu"
            flask_session["role"] = "administrator"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("administrator", 1),
        ):
            invalid = self.client.post(
                "/api/admin/assignments",
                json={"teacher_id": 0, "classroom_id": 1, "subject_id": 1},
            )
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(invalid.get_json()["error_code"], "INVALID_ASSIGNMENT")

    def test_teacher_cannot_delete_academic_records(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["teacher_name"] = "Teacher One"
            flask_session["teacher_email"] = "teacher1@college.edu"
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("teacher", 1),
        ):
            classroom = self.client.delete("/api/classrooms/7")
            subject = self.client.delete("/api/subjects/7")
            assignment = self.client.delete("/api/admin/assignments/7")
        for response in (classroom, subject, assignment):
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.get_json()["error_code"], "FORBIDDEN")

    def test_admin_academic_pages_include_management_controls(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 2
            flask_session["teacher_name"] = "Administrator"
            flask_session["teacher_email"] = "admin@college.edu"
            flask_session["role"] = "administrator"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("administrator", 1),
        ):
            students = self.client.get("/admin/students")
            classrooms = self.client.get("/admin/classrooms")
            subjects = self.client.get("/admin/subjects")
            assignments = self.client.get("/admin/assignments")
        self.assertEqual(students.status_code, 200)
        self.assertIn(b"Replace enrollment photo", students.data)
        self.assertIn(b"Edit student", students.data)
        self.assertEqual(classrooms.status_code, 200)
        self.assertIn(b"Create classroom", classrooms.data)
        self.assertEqual(subjects.status_code, 200)
        self.assertIn(b"Edit subject", subjects.data)
        self.assertEqual(assignments.status_code, 200)
        self.assertIn(b"Edit assignment", assignments.data)

    def test_administrator_cannot_open_teacher_pages(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 2
            flask_session["teacher_name"] = "Administrator"
            flask_session["teacher_email"] = "admin@college.edu"
            flask_session["role"] = "administrator"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("administrator", 1),
        ):
            for path in ("/dashboard", "/students", "/classrooms", "/attendance", "/reports"):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 302)
                self.assertIn("/admin/dashboard", response.headers["Location"])
            admin_reports = self.client.get("/admin/reports")
        self.assertEqual(admin_reports.status_code, 200)
        self.assertIn(b"Attendance Reports", admin_reports.data)
        self.assertNotIn(b"data-edit-status", admin_reports.data)
        self.assertNotIn(b"data-save-record", admin_reports.data)

    def test_teacher_cannot_access_unassigned_classroom_api(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["teacher_name"] = "Teacher One"
            flask_session["teacher_email"] = "teacher1@college.edu"
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("teacher", 1),
        ):
            response = self.client.get("/api/classrooms/999/students")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.get_json()["error_code"], "NOT_FOUND")

    def test_teacher_cannot_upload_attendance_unassigned(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["teacher_name"] = "Teacher One"
            flask_session["teacher_email"] = "teacher1@college.edu"
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("teacher", 1),
        ):
            response = self.client.post(
                "/api/attendance/upload",
                data={
                    "classroom_id": "999",
                    "subject_id": "999",
                    "attendance_date": "2026-12-07",
                    "files[]": (io.BytesIO(b"\xff\xd8\xffdummy"), "room.jpg"),
                },
                content_type="multipart/form-data",
            )
        self.assertEqual(response.status_code, 403)
        self.assertIn(
            response.get_json()["error_code"],
            ("FORBIDDEN", "SUBJECT_NOT_ASSIGNED"),
        )

    def test_teacher_cannot_create_subject(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["teacher_name"] = "Teacher One"
            flask_session["teacher_email"] = "teacher1@college.edu"
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("teacher", 1),
        ):
            response = self.client.post(
                "/api/subjects",
                json={
                    "subject_name": "Unauthorized",
                    "subject_code": "BAD101",
                },
            )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()["error_code"], "FORBIDDEN")

    def test_administrator_can_open_reports_page(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 2
            flask_session["teacher_name"] = "Administrator"
            flask_session["teacher_email"] = "admin@college.edu"
            flask_session["role"] = "administrator"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("administrator", 1),
        ):
            response = self.client.get("/admin/reports")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Attendance Reports", response.data)

    def test_teacher_cannot_open_administrator_reports_page(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["teacher_name"] = "Teacher One"
            flask_session["teacher_email"] = "teacher1@college.edu"
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("teacher", 1),
        ):
            response = self.client.get("/admin/reports")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/dashboard", response.headers["Location"])

    def test_teacher_reports_reject_unassigned_classroom_subject(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["teacher_name"] = "Teacher One"
            flask_session["teacher_email"] = "teacher1@college.edu"
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("teacher", 1),
        ):
            response = self.client.get(
                "/api/reports",
                query_string={
                    "classroom_id": "999",
                    "subject_id": "999",
                    "from_date": "2026-12-01",
                    "to_date": "2026-12-07",
                },
            )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()["error_code"], "FORBIDDEN")

    def test_teacher_cannot_retrieve_other_teachers_attendance_records(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: attendance_security_connection("teacher"),
        ):
            response = self.client.get(
                "/api/attendance/records",
                query_string={
                    "classroom_id": "1",
                    "subject_id": "2",
                    "attendance_date": "2026-12-07",
                },
            )
        records = response.get_json()["data"]["records"]
        self.assertEqual(response.status_code, 200)
        self.assertEqual([record["_teacher_id"] for record in records], [1])

    def test_assigned_teacher_can_retrieve_own_attendance_records(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: attendance_security_connection("teacher"),
        ):
            response = self.client.get(
                "/api/attendance/records",
                query_string={
                    "classroom_id": "1",
                    "subject_id": "2",
                    "attendance_date": "2026-12-07",
                },
            )
        records = response.get_json()["data"]["records"]
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["session_id"], 10)

    def test_administrator_can_retrieve_all_attendance_records(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 2
            flask_session["role"] = "administrator"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: attendance_security_connection("administrator"),
        ):
            response = self.client.get(
                "/api/attendance/records",
                query_string={
                    "classroom_id": "1",
                    "subject_id": "2",
                    "attendance_date": "2026-12-07",
                },
            )
        records = response.get_json()["data"]["records"]
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(records), 2)

    def _attendance_edit_state(self, **overrides):
        state = {
            "role": "teacher",
            "record_teacher_id": 1,
            "classroom_id": 1,
            "session_status": "confirmed",
            "assigned": True,
            "record_exists": True,
            "updates": [],
        }
        state.update(overrides)
        return state

    def _edit_attendance_record(self, role, state):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 2 if role == "administrator" else 1
            flask_session["role"] = role
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: attendance_edit_connection(state),
        ):
            return self.client.put(
                "/api/attendance/records",
                json={
                    "student_id": 1,
                    "subject_id": 2,
                    "attendance_date": "2026-12-07",
                    "status": "absent",
                },
            )

    def test_assigned_teacher_can_update_confirmed_attendance(self):
        state = self._attendance_edit_state()
        response = self._edit_attendance_record("teacher", state)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(state["updates"], [("absent", 101, 10)])

    def test_administrator_cannot_update_attendance(self):
        state = self._attendance_edit_state(role="administrator")
        response = self._edit_attendance_record("administrator", state)

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()["error_code"], "FORBIDDEN")
        self.assertEqual(state["updates"], [])

    def test_teacher_cannot_update_another_teachers_record(self):
        state = self._attendance_edit_state(record_teacher_id=2)
        response = self._edit_attendance_record("teacher", state)

        self.assertEqual(response.status_code, 404)
        self.assertEqual(state["updates"], [])

    def test_teacher_cannot_update_record_in_unassigned_classroom(self):
        state = self._attendance_edit_state(assigned=False)
        response = self._edit_attendance_record("teacher", state)

        self.assertEqual(response.status_code, 403)
        self.assertEqual(state["updates"], [])

    def test_teacher_cannot_update_unconfirmed_attendance(self):
        state = self._attendance_edit_state(session_status="pending_review")
        response = self._edit_attendance_record("teacher", state)

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()["error_code"], "SESSION_NOT_CONFIRMED")
        self.assertEqual(state["updates"], [])

    def test_assigned_teacher_can_view_unknown_face_source_image(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        with TemporaryDirectory() as temp_dir:
            attendance_dir = Path(temp_dir)
            session_dir = attendance_dir / "10"
            session_dir.mkdir()
            (session_dir / "photo.png").write_bytes(b"test-image")
            with patch.object(attendance_app, "ATTENDANCE_DIR", attendance_dir):
                with patch.object(
                    attendance_app,
                    "get_connection",
                    lambda: attendance_image_connection(),
                ):
                    response = self.client.get("/api/attendance/10/images/photo.png")
                    response_body = response.get_data()
                    response.close()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response_body, b"test-image")

    def test_teacher_cannot_view_another_teachers_unknown_face_image(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: attendance_image_connection(session_teacher_id=2),
        ):
            response = self.client.get("/api/attendance/10/images/photo.png")

        self.assertEqual(response.status_code, 404)

    def test_already_confirmed_session_cannot_be_confirmed_again(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: attendance_security_connection(
                "teacher",
                session_status="confirmed",
                session_teacher_id=1,
            ),
        ):
            response = self.client.post(
                "/api/attendance/10/confirm",
                json={"records": [{"student_id": 1, "status": "present"}]},
            )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()["error_code"], "SESSION_ALREADY_CONFIRMED")

    def test_concurrent_confirmation_loses_status_claim(self):
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: attendance_security_connection(
                "teacher",
                session_status="pending_review",
                session_teacher_id=1,
                claim_rowcount=0,
            ),
        ):
            response = self.client.post(
                "/api/attendance/10/confirm",
                json={"records": [{"student_id": 1, "status": "present"}]},
            )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()["error_code"], "SESSION_NOT_PENDING_REVIEW")

    def test_unexpected_record_update_rowcount_rolls_back_confirmation(self):
        connection = ConfirmationRollbackConnection()
        connection_calls = {"count": 0}

        def get_connection_for_request():
            connection_calls["count"] += 1
            if connection_calls["count"] == 1:
                return fake_get_connection("teacher", 1)
            return confirmation_rollback_connection(connection)

        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            get_connection_for_request,
        ):
            response = self.client.post(
                "/api/attendance/10/confirm",
                json={
                    "records": [
                        {"student_id": 1, "status": "present"},
                        {"student_id": 2, "status": "absent"},
                    ],
                },
            )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()["error_code"], "DATABASE_UNAVAILABLE")
        self.assertTrue(connection.rolled_back)
        self.assertFalse(connection.committed)
        self.assertEqual(connection.session_status, "pending_review")
        self.assertEqual(connection.updated_record_ids, [])

    def test_attendance_csv_neutralizes_formula_prefixes_in_names_and_usns(self):
        unsafe_values = ("=1+1", "+1+1", "-1+1", "@SUM(A1:A2)", "\t=1+1", "\r=1+1")
        rows = [
            {
                "student_id": index,
                "name": value,
                "usn": value,
                "classes_conducted": 1,
                "classes_attended": 1,
                "classes_absent": 0,
                "attendance_percent": 100.0,
            }
            for index, value in enumerate(unsafe_values, start=1)
        ]
        rows.append({
            "student_id": 7,
            "name": "Ada Lovelace",
            "usn": "USN007",
            "classes_conducted": 1,
            "classes_attended": 0,
            "classes_absent": 1,
            "attendance_percent": 0.0,
        })

        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 2
            flask_session["role"] = "administrator"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("administrator", 1),
        ), patch.object(
            attendance_app,
            "report_rows",
            return_value=(1, rows),
        ):
            response = self.client.get(
                "/api/reports/export",
                query_string={"classroom_id": "1", "subject_id": "2"},
            )

        self.assertEqual(response.status_code, 200)
        exported = list(csv.DictReader(io.StringIO(response.get_data(as_text=True))))
        self.assertEqual(len(exported), len(rows))
        for row, value in zip(exported, unsafe_values):
            self.assertEqual(row["name"], "'" + value)
            self.assertEqual(row["usn"], "'" + value)
        self.assertEqual(exported[-1]["name"], "Ada Lovelace")
        self.assertEqual(exported[-1]["usn"], "USN007")
        self.assertEqual(exported[-1]["classes_absent"], "1")

    def test_session_cookie_secure_setting_is_environment_configurable(self):
        with patch.dict(os.environ, {"APP_ENV": "development"}, clear=True):
            with patch.object(attendance_app, "_SESSION_COOKIE_SECURE_ENV", "true"):
                self.assertTrue(attendance_app._session_cookie_secure_setting())
            with patch.object(attendance_app, "_SESSION_COOKIE_SECURE_ENV", "false"):
                self.assertFalse(attendance_app._session_cookie_secure_setting())

    def test_production_requires_secure_cookies_and_shared_rate_limit_storage(self):
        with patch.dict(os.environ, {"APP_ENV": "production"}, clear=True):
            with patch.object(attendance_app, "_SESSION_COOKIE_SECURE_ENV", None):
                self.assertTrue(attendance_app._session_cookie_secure_setting())
            with patch.object(attendance_app, "_SESSION_COOKIE_SECURE_ENV", "false"):
                with self.assertRaises(RuntimeError):
                    attendance_app._session_cookie_secure_setting()

            self.assertEqual(
                attendance_app._rate_limit_storage_setting(
                    "redis://127.0.0.1:6379/0",
                    production=True,
                ),
                "redis://127.0.0.1:6379/0",
            )
            for value in (None, "", "memory://"):
                with self.assertRaises(RuntimeError):
                    attendance_app._rate_limit_storage_setting(value, production=True)

        self.assertEqual(
            attendance_app._rate_limit_storage_setting(None, production=False),
            "memory://",
        )

    def test_upload_request_limit_supports_eight_maximum_size_images(self):
        self.assertEqual(
            attendance_app.app.config["MAX_CONTENT_LENGTH"],
            attendance_app.MAX_ATTENDANCE_FILES * attendance_app.MAX_IMAGE_BYTES
            + attendance_app.MULTIPART_OVERHEAD_BYTES,
        )
        self.assertEqual(attendance_app.MAX_ATTENDANCE_FILES, 8)
        valid_image = b"\xff\xd8\xff" + b"x" * (attendance_app.MAX_IMAGE_BYTES - 3)
        oversized_image = valid_image + b"x"
        self.assertEqual(attendance_app.image_format(valid_image), "jpg")
        self.assertIsNone(attendance_app.image_format(oversized_image))

    def test_near_limit_multipart_request_reaches_per_image_validation(self):
        body_size = attendance_app.app.config["MAX_CONTENT_LENGTH"] - 1024 * 1024
        image_data = b"\xff\xd8\xff" + b"x" * (body_size - 3)
        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: fake_get_connection("teacher", 1),
        ):
            response = self.client.post(
                "/api/attendance/upload",
                data={
                    "classroom_id": "1",
                    "subject_id": "2",
                    "attendance_date": "2026-12-07",
                    "files[]": (io.BytesIO(image_data), "large.jpg"),
                },
                content_type="multipart/form-data",
            )
        self.addCleanup(response.request.environ["wsgi.input"].close)
        self.addCleanup(response.request.close)
        self.addCleanup(response.close)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error_code"], "INVALID_FILE_TYPE")

    def _post_attendance_upload_for_failure(self, failure):
        state = {
            "session_id": None,
            "session_status": None,
            "teacher_id": None,
            "commits": 0,
            "rollbacks": 0,
        }
        connection_calls = {"count": 0}

        def get_connection_for_request():
            connection_calls["count"] += 1
            if connection_calls["count"] == 1:
                return fake_get_connection("teacher", 1)
            return attendance_upload_connection(
                state,
                fail_on_proposal_persist=(
                    failure in ("proposal_persistence", "database_error")
                    and connection_calls["count"] == 3
                ),
                proposal_exception=(
                    attendance_app.DatabaseError
                    if failure == "database_error"
                    else attendance_app.pymysql.MySQLError
                ),
            )

        with self.client.session_transaction() as flask_session:
            flask_session["teacher_id"] = 1
            flask_session["role"] = "teacher"
            flask_session["is_active"] = True
        patches = [
            patch.object(attendance_app, "get_connection", get_connection_for_request),
            patch.object(attendance_app, "read_upload", return_value=(b"image", None)),
            patch.object(
                attendance_app,
                "save_image",
                side_effect=(
                    OSError("storage unavailable") if failure == "photo_storage" else None
                ),
                return_value="virtual-photo.jpg",
            ),
            patch.object(
                attendance_app,
                "enrolled_faces",
                return_value=[{"student_id": 1}] if failure == "face_processing" else [],
            ),
        ]
        if failure == "face_processing":
            patches.append(
                patch.object(
                    attendance_app,
                    "recognize_students",
                    side_effect=attendance_app.FaceProcessingError("recognition failed"),
                )
            )
        with patches[0], patches[1], patches[2], patches[3]:
            if len(patches) == 5:
                with patches[4]:
                    response = self.client.post(
                        "/api/attendance/upload",
                        data={
                            "classroom_id": "1",
                            "subject_id": "2",
                            "attendance_date": "2026-12-07",
                            "files[]": (io.BytesIO(b"image"), "room.jpg"),
                        },
                        content_type="multipart/form-data",
                    )
            else:
                response = self.client.post(
                    "/api/attendance/upload",
                    data={
                        "classroom_id": "1",
                        "subject_id": "2",
                        "attendance_date": "2026-12-07",
                        "files[]": (io.BytesIO(b"image"), "room.jpg"),
                    },
                    content_type="multipart/form-data",
                )
        return response, state

    def test_face_processing_failure_marks_upload_session_failed(self):
        response, state = self._post_attendance_upload_for_failure("face_processing")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error_code"], "FACE_PROCESSING_FAILED")
        self.assertEqual(state["session_status"], "failed")
        self.assertEqual(state["teacher_id"], 1)

    def test_proposal_persistence_failure_marks_upload_session_failed(self):
        for failure in ("proposal_persistence", "database_error"):
            with self.subTest(failure=failure):
                with self.assertLogs(attendance_app.app.logger, level="ERROR") as logged:
                    response, state = self._post_attendance_upload_for_failure(failure)
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.get_json()["error_code"], "DATABASE_UNAVAILABLE")
                self.assertEqual(response.get_json()["message"], "Database operation unavailable")
                self.assertNotIn("proposal persistence failed", response.get_data(as_text=True))
                self.assertEqual(str(logged.records[0].exc_info[1]), "proposal persistence failed")
                self.assertEqual(state["rollbacks"], 1)
                self.assertEqual(state["session_status"], "failed")
                self.assertEqual(state["teacher_id"], 1)

    def test_photo_storage_failure_marks_upload_session_failed(self):
        with self.assertLogs(attendance_app.app.logger, level="ERROR"):
            response, state = self._post_attendance_upload_for_failure("photo_storage")
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.get_json()["error_code"], "UPLOAD_STORAGE_FAILED")
        self.assertEqual(state["session_status"], "failed")
        self.assertEqual(state["teacher_id"], 1)

    def test_failure_marker_preserves_confirmed_or_other_teacher_sessions(self):
        for owner_id, status in ((1, "confirmed"), (2, "processing")):
            with self.subTest(owner_id=owner_id, status=status):
                state = {
                    "session_id": 99,
                    "session_status": status,
                    "teacher_id": owner_id,
                    "commits": 0,
                    "rollbacks": 0,
                }
                with patch.object(
                    attendance_app,
                    "get_connection",
                    lambda: attendance_upload_connection(state),
                ):
                    attendance_app._mark_session_failed(99, 1, "processing failed")
                self.assertEqual(state["session_status"], status)
                self.assertEqual(state["teacher_id"], owner_id)

    def test_failure_marker_preserves_same_owner_pending_review_session(self):
        state = {
            "session_id": 99,
            "session_status": "pending_review",
            "teacher_id": 1,
            "commits": 0,
            "rollbacks": 0,
        }
        with patch.object(
            attendance_app,
            "get_connection",
            lambda: attendance_upload_connection(state),
        ):
            attendance_app._mark_session_failed(99, 1, "processing failed")
        self.assertEqual(state["session_status"], "pending_review")
        self.assertEqual(state["teacher_id"], 1)


if __name__ == "__main__":
    unittest.main()
