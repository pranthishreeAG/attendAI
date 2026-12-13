from datetime import date, datetime
import csv
import hashlib
import hmac
import io
import json
import os
import secrets
import uuid
from functools import wraps
from pathlib import Path

import pymysql
from dotenv import load_dotenv
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask import Flask, jsonify, redirect, request, send_file, session
from flask import render_template
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

_SESSION_COOKIE_SECURE_ENV = os.getenv("SESSION_COOKIE_SECURE")

from db import (
    DatabaseError,
    enrolled_faces,
    get_connection,
    teacher_assignment,
    teacher_can_access_classroom,
)
from face_recognition.encoding import MODEL_NAME, generate_embedding
from face_recognition.encoding import FaceProcessingError
from face_recognition.recognition import recognize_students


# ---------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------

load_dotenv()

app = Flask(__name__)

secret_key = os.getenv("SECRET_KEY")
if not secret_key:
    raise RuntimeError("SECRET_KEY is missing from .env")


def _environment_flag(value, default=False):
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _app_is_production():
    return os.getenv("APP_ENV", "development").strip().lower() == "production"


def _session_cookie_secure_setting():
    value = _SESSION_COOKIE_SECURE_ENV
    if value is None:
        value = os.getenv("SESSION_COOKIE_SECURE")
    production = _app_is_production()
    if production and value is not None and not _environment_flag(value):
        raise RuntimeError("SESSION_COOKIE_SECURE cannot be disabled in production.")
    return _environment_flag(value, default=production)


def _rate_limit_storage_setting(value, production):
    storage_uri = value.strip() if value else ""
    if production and (not storage_uri or storage_uri.startswith("memory://")):
        raise RuntimeError(
            "RATELIMIT_STORAGE_URI must use shared storage in production."
        )
    return storage_uri or "memory://"

app.config["SECRET_KEY"] = secret_key
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = _session_cookie_secure_setting()
app.config["CSRF_ENABLED"] = True
app.config["RATELIMIT_ENABLED"] = True
app.config["RATELIMIT_HEADERS_ENABLED"] = True

rate_limit_storage_uri = _rate_limit_storage_setting(
    os.getenv("RATELIMIT_STORAGE_URI"),
    _app_is_production(),
)
limiter = Limiter(
    key_func=get_remote_address,
    app=app,
    storage_uri=rate_limit_storage_uri,
    default_limits=[],
)

BASE_DIR = Path(__file__).resolve().parent
UPLOAD_ROOT = BASE_DIR / "uploads"
REFERENCE_DIR = UPLOAD_ROOT / "references"
ATTENDANCE_DIR = UPLOAD_ROOT / "attendance"
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_ATTENDANCE_FILES = 8
MULTIPART_OVERHEAD_BYTES = 2 * 1024 * 1024
app.config["MAX_CONTENT_LENGTH"] = (
    MAX_ATTENDANCE_FILES * MAX_IMAGE_BYTES + MULTIPART_OVERHEAD_BYTES
)

ALLOWED_IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}
SPREADSHEET_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


# ---------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------

def api_error(message, error_code, status_code):
    return jsonify({
        "success": False,
        "message": message,
        "error_code": error_code
    }), status_code


def api_success(message, data=None, status_code=200):
    return jsonify({
        "success": True,
        "message": message,
        "data": {} if data is None else data
    }), status_code


def csrf_token():
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


@app.context_processor
def inject_csrf_token():
    return {"csrf_token": csrf_token}


@app.before_request
def protect_unsafe_requests():
    if not app.config.get("CSRF_ENABLED", True):
        return None
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return None

    expected = session.get("_csrf_token")
    provided = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")
    if (
        expected
        and provided
        and hmac.compare_digest(expected.encode("utf-8"), provided.encode("utf-8"))
    ):
        return None

    if request.path.startswith("/api/"):
        return api_error("CSRF token is missing or invalid", "CSRF_FAILED", 400)
    return "CSRF token is missing or invalid", 400


def login_required(func):
    @wraps(func)
    def decorated_function(*args, **kwargs):
        if "teacher_id" not in session:
            if request.path.startswith("/api/"):
                return api_error("Please log in first", "UNAUTHORIZED", 401)
            return redirect("/login")
        if not bool(session.get("is_active", True)):
            session.clear()
            if request.path.startswith("/api/"):
                return api_error("This account has been deactivated", "ACCOUNT_INACTIVE", 403)
            return redirect("/login")
        valid, message, error_code, status_code = validate_current_session()
        if not valid:
            if request.path.startswith("/api/"):
                return api_error(message, error_code, status_code)
            return redirect("/login")
        return func(*args, **kwargs)

    return decorated_function


def administrator_required(func):
    @wraps(func)
    def decorated_function(*args, **kwargs):
        if "teacher_id" not in session:
            if request.path.startswith("/api/"):
                return api_error("Please log in first", "UNAUTHORIZED", 401)
            return redirect("/login")
        if not bool(session.get("is_active", True)):
            session.clear()
            if request.path.startswith("/api/"):
                return api_error("This account has been deactivated", "ACCOUNT_INACTIVE", 403)
            return redirect("/login")
        valid, message, error_code, status_code = validate_current_session()
        if not valid:
            if request.path.startswith("/api/"):
                return api_error(message, error_code, status_code)
            return redirect("/login")
        if session.get("role") != "administrator":
            if request.path.startswith("/api/"):
                return api_error("Administrator access required", "FORBIDDEN", 403)
            return redirect("/dashboard")
        return func(*args, **kwargs)

    return decorated_function


def teacher_required(func):
    @wraps(func)
    def decorated_function(*args, **kwargs):
        if "teacher_id" not in session:
            if request.path.startswith("/api/"):
                return api_error("Please log in first", "UNAUTHORIZED", 401)
            return redirect("/login")
        if not bool(session.get("is_active", True)):
            session.clear()
            if request.path.startswith("/api/"):
                return api_error("This account has been deactivated", "ACCOUNT_INACTIVE", 403)
            return redirect("/login")
        valid, message, error_code, status_code = validate_current_session()
        if not valid:
            if request.path.startswith("/api/"):
                return api_error(message, error_code, status_code)
            return redirect("/login")
        if session.get("role") != "teacher":
            if request.path.startswith("/api/"):
                return api_error("Teacher access required", "FORBIDDEN", 403)
            return redirect("/admin/dashboard")
        return func(*args, **kwargs)

    return decorated_function


def positive_integer_string(value):
    """Return True only for a string containing a positive integer."""
    return isinstance(value, str) and value.isdigit() and int(value) > 0


def valid_positive_integer(value):
    """Accept a positive integer, but reject bool (bool subclasses int)."""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def valid_iso_date(value):
    """Require a real calendar date in YYYY-MM-DD format."""
    if not isinstance(value, str):
        return False
    try:
        parsed = date.fromisoformat(value)
        return parsed.isoformat() == value
    except ValueError:
        return False


def spreadsheet_safe_text(value):
    if not isinstance(value, str):
        return value
    trimmed = value.lstrip(" \t\r\n")
    if trimmed.startswith(SPREADSHEET_FORMULA_PREFIXES):
        return "'" + value
    return value


def valid_email(value):
    if not isinstance(value, str):
        return False
    value = value.strip().lower()
    if len(value) < 6 or len(value) > 150 or "@" not in value:
        return False
    local, _, domain = value.partition("@")
    return bool(local) and "." in domain and " " not in value


def valid_image_upload(file_storage):
    """Check that an uploaded file has a filename and allowed extension."""
    if file_storage is None or not file_storage.filename:
        return False

    safe_name = secure_filename(file_storage.filename)
    if not safe_name or "." not in safe_name:
        return False

    extension = safe_name.rsplit(".", 1)[1].lower()
    return extension in ALLOWED_IMAGE_EXTENSIONS


def image_format(data):
    """Confirm the file contents match JPG, PNG or WEBP, not only the file name."""
    if not data or len(data) > MAX_IMAGE_BYTES:
        return None
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"RIFF") and len(data) >= 12 and data[8:12] == b"WEBP":
        return "webp"
    return None


def save_image(data, folder):
    folder.mkdir(parents=True, exist_ok=True)
    extension = image_format(data)
    filename = f"{uuid.uuid4().hex}.{extension}"
    path = folder / filename
    path.write_bytes(data)
    return path


def read_upload(file_storage):
    if not valid_image_upload(file_storage):
        return None, "Use a JPG, JPEG, PNG or WEBP image."
    data = file_storage.read()
    if not image_format(data):
        return None, "The file is not a valid JPG, PNG or WEBP image, or it is larger than 5 MB."
    return data, None


def json_body():
    if not request.is_json:
        return None, api_error("Request must contain JSON data", "INVALID_CONTENT_TYPE", 400)
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return None, api_error("Invalid JSON data", "INVALID_JSON", 400)
    return data, None


def current_teacher_id():
    return int(session["teacher_id"])


def validate_current_session():
    """Refresh role/status from the account row and invalidate stale sessions."""
    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT role, is_active FROM teachers WHERE teacher_id = %s",
                    (current_teacher_id(),),
                )
                account = cursor.fetchone()
    except DatabaseError:
        return False, "Account status could not be verified", "DATABASE_UNAVAILABLE", 503

    if account is None:
        session.clear()
        return False, "Account no longer exists", "UNAUTHORIZED", 401

    role = account.get("role") if account else None
    if role not in ("administrator", "teacher"):
        session.clear()
        return False, "This account has an invalid role", "INVALID_ACCOUNT_ROLE", 403
    is_active = bool(account.get("is_active", 1))
    if not is_active:
        session.clear()
        return False, "This account has been deactivated", "ACCOUNT_INACTIVE", 403

    if session.get("role") != role:
        session.clear()
        return False, "Your account role changed. Please log in again", "ACCOUNT_CHANGED", 401

    session["role"] = role
    session["is_active"] = is_active
    return True, None, None, None


def classroom_students(cursor, classroom_id):
    cursor.execute(
        """
        SELECT s.student_id, s.name, s.usn, s.classroom_id, s.semester,
               c.classroom_name, c.section,
               EXISTS(
                   SELECT 1 FROM student_face_embeddings e WHERE e.student_id = s.student_id
               ) AS has_embedding
        FROM students s
        JOIN classrooms c ON c.classroom_id = s.classroom_id
        WHERE s.classroom_id = %s
        ORDER BY s.name
        """,
        (classroom_id,),
    )
    rows = cursor.fetchall()
    for row in rows:
        row["has_embedding"] = bool(row["has_embedding"])
    return rows


# ---------------------------------------------------------------------
# Error handlers
# ---------------------------------------------------------------------

@app.errorhandler(404)
def not_found(error):
    if request.path.startswith("/api/"):
        return api_error("API endpoint not found", "NOT_FOUND", 404)
    if "teacher_id" not in session:
        return redirect("/login")
    return redirect(
        "/admin/dashboard"
        if session.get("role") == "administrator"
        else "/dashboard"
    )


@app.errorhandler(405)
def method_not_allowed(error):
    return api_error("Method not allowed for this endpoint", "METHOD_NOT_ALLOWED", 405)


@app.errorhandler(429)
def rate_limit_exceeded(error):
    if request.path.startswith("/api/"):
        return api_error(
            "Too many authentication attempts. Try again later.",
            "RATE_LIMITED",
            429,
        )
    return "Too many requests. Please try again later.", 429


@app.errorhandler(413)
def request_too_large(error):
    return api_error("Uploaded request is too large", "REQUEST_TOO_LARGE", 413)


@app.errorhandler(500)
def internal_server_error(error):
    return api_error("Internal server error", "INTERNAL_SERVER_ERROR", 500)


@app.errorhandler(DatabaseError)
def database_unavailable(error):
    return api_error(str(error), "DATABASE_UNAVAILABLE", 503)


# ---------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------

@app.route("/", methods=["GET"])
def home():
    if "teacher_id" in session:
        return redirect(
            "/admin/dashboard"
            if session.get("role") == "administrator"
            else "/dashboard"
        )
    return redirect("/login")


@app.route("/api/health", methods=["GET"])
def health():
    return api_success(
        "Attendance Monitoring Backend is running",
        {
            "project": "Automated Attendance Monitoring using AI-powered Face Recognition",
            "status": "running"
        }
    )


@app.route("/login")
def login_page():
    if "teacher_id" in session:
        return redirect(
            "/admin/dashboard"
            if session.get("role") == "administrator"
            else "/dashboard"
        )
    return render_template("login.html")


@app.route("/dashboard")
@teacher_required
def dashboard_page():
    return render_template("dashboard.html", active="dashboard")


@app.route("/students")
@teacher_required
def students_page():
    return render_template("students.html", active="students")


@app.route("/classrooms")
@teacher_required
def classrooms_page():
    return render_template("classrooms.html", active="classrooms")


@app.route("/attendance")
@teacher_required
def attendance_page():
    return render_template("attendance.html", active="attendance")


@app.route("/reports")
@teacher_required
def reports_page():
    return render_template("reports.html", active="reports")


@app.route("/admin/dashboard")
@administrator_required
def admin_dashboard_page():
    return render_template("admin/dashboard.html", active="admin_dashboard")


@app.route("/admin/teachers")
@administrator_required
def admin_teachers_page():
    return render_template("admin/teachers.html", active="admin_teachers")


@app.route("/admin/students")
@administrator_required
def admin_students_page():
    return render_template("admin/students.html", active="admin_students")


@app.route("/admin/classrooms")
@administrator_required
def admin_classrooms_page():
    return render_template("admin/classrooms.html", active="admin_classrooms")


@app.route("/admin/subjects")
@administrator_required
def admin_subjects_page():
    return render_template("admin/subjects.html", active="admin_subjects")


@app.route("/admin/assignments")
@administrator_required
def admin_assignments_page():
    return render_template("admin/assignments.html", active="admin_assignments")


@app.route("/admin/reports")
@administrator_required
def admin_reports_page():
    return render_template("admin/reports.html", active="admin_reports")


# ---------------------------------------------------------------------
# Authentication APIs
# ---------------------------------------------------------------------

@app.route("/api/auth/register", methods=["POST"])
@limiter.limit("5 per hour")
def teacher_register():
    data, error = json_body()
    if error:
        return error

    name = data.get("name")
    email = data.get("email")
    password = data.get("password")
    if not isinstance(name, str) or not isinstance(email, str) or not isinstance(password, str):
        return api_error("Name, email and password must be text", "INVALID_FIELDS", 400)

    name = name.strip()
    email = email.strip().lower()
    if len(name) < 2 or len(name) > 100:
        return api_error("Enter the teacher's full name", "INVALID_FIELDS", 400)
    if not valid_email(email):
        return api_error("Enter a valid email address", "INVALID_EMAIL", 400)
    if len(password) < 8:
        return api_error("Password must be at least 8 characters", "WEAK_PASSWORD", 400)

    password_hash = generate_password_hash(password)
    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT teacher_id FROM teachers WHERE email = %s", (email,))
                if cursor.fetchone():
                    return api_error("An account with this email already exists", "EMAIL_EXISTS", 409)
                cursor.execute(
                    """
                    INSERT INTO teachers
                        (name, email, password_hash, role, is_active)
                    VALUES (%s, %s, %s, 'teacher', 0)
                    """,
                    (name, email, password_hash),
                )
                teacher_id = cursor.lastrowid
    except DatabaseError as exc:
        return api_error(str(exc), "DATABASE_UNAVAILABLE", 503)

    return api_success(
        "Registration successful. Wait for administrator approval before logging in.",
        {"teacher": {
            "teacher_id": teacher_id,
            "name": name,
            "email": email,
            "role": "teacher",
            "is_active": False,
        }},
        201,
    )


@app.route("/api/auth/login", methods=["POST"])
@limiter.limit("5 per minute")
def teacher_login():
    data, error = json_body()
    if error:
        return error

    email = data.get("email")
    password = data.get("password")
    if not isinstance(email, str) or not isinstance(password, str):
        return api_error("Email and password must be text", "INVALID_FIELDS", 400)

    email = email.strip().lower()
    if not email or not password:
        return api_error("Email and password are required", "MISSING_FIELDS", 400)
    if not valid_email(email):
        return api_error("Enter a valid email address", "INVALID_EMAIL", 400)

    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT teacher_id, name, email, password_hash, role, is_active
                    FROM teachers
                    WHERE email = %s
                    """,
                    (email,),
                )
                teacher = cursor.fetchone()
    except DatabaseError as exc:
        return api_error(str(exc), "DATABASE_UNAVAILABLE", 503)

    if teacher is None or not check_password_hash(teacher["password_hash"], password):
        return api_error("Email or password is incorrect", "INVALID_CREDENTIALS", 401)
    if not bool(teacher.get("is_active", 1)):
        return api_error("This account has been deactivated", "ACCOUNT_INACTIVE", 403)

    role = teacher.get("role")
    if role not in ("administrator", "teacher"):
        return api_error("This account has an invalid role", "INVALID_ACCOUNT_ROLE", 403)

    session.clear()
    session["teacher_id"] = teacher["teacher_id"]
    session["teacher_name"] = teacher["name"]
    session["teacher_email"] = teacher["email"]
    session["role"] = role
    session["is_active"] = True
    return api_success(
        "Login successful",
        {"teacher": {
            "teacher_id": teacher["teacher_id"],
            "name": teacher["name"],
            "email": teacher["email"],
            "role": role,
            "is_active": True,
        }},
    )


@app.route("/api/auth/me", methods=["GET"])
@login_required
def current_teacher():
    return api_success(
        "Authenticated teacher session",
        {
            "teacher_id": session["teacher_id"],
            "name": session.get("teacher_name"),
            "email": session.get("teacher_email"),
            "role": session.get("role", "teacher"),
            "is_active": bool(session.get("is_active", True)),
        },
    )


@app.route("/api/auth/logout", methods=["POST"])
def teacher_logout():
    session.clear()
    return api_success("Logout successful")


# ---------------------------------------------------------------------
# Administrator account APIs
# ---------------------------------------------------------------------

@app.route("/api/admin/teachers", methods=["GET"])
@administrator_required
def get_admin_teachers():
    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT teacher_id, name, email, role, is_active
                    FROM teachers
                    WHERE role = 'teacher'
                    ORDER BY name, teacher_id
                    """
                )
                teachers = cursor.fetchall()
    except DatabaseError as exc:
        return api_error(str(exc), "DATABASE_UNAVAILABLE", 503)

    for teacher in teachers:
        teacher["is_active"] = bool(teacher["is_active"])
    return api_success("Teacher accounts retrieved", {"teachers": teachers})


@app.route("/api/admin/teachers", methods=["POST"])
@administrator_required
def create_admin_teacher():
    data, error = json_body()
    if error:
        return error

    name = data.get("name")
    email = data.get("email")
    password = data.get("password")
    if not isinstance(name, str) or not isinstance(email, str) or not isinstance(password, str):
        return api_error("Name, email and password must be text", "INVALID_FIELDS", 400)

    name = name.strip()
    email = email.strip().lower()
    if len(name) < 2 or len(name) > 100:
        return api_error("Enter the teacher's full name", "INVALID_FIELDS", 400)
    if not valid_email(email):
        return api_error("Enter a valid email address", "INVALID_EMAIL", 400)
    if len(password) < 8:
        return api_error("Password must be at least 8 characters", "WEAK_PASSWORD", 400)

    password_hash = generate_password_hash(password)
    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT teacher_id FROM teachers WHERE email = %s",
                    (email,),
                )
                if cursor.fetchone():
                    return api_error(
                        "An account with this email already exists",
                        "EMAIL_EXISTS",
                        409,
                    )
                cursor.execute(
                    """
                    INSERT INTO teachers
                        (name, email, password_hash, role, is_active)
                    VALUES (%s, %s, %s, 'teacher', 1)
                    """,
                    (name, email, password_hash),
                )
                teacher_id = cursor.lastrowid
    except pymysql.err.IntegrityError:
        return api_error(
            "An account with this email already exists",
            "EMAIL_EXISTS",
            409,
        )
    except DatabaseError:
        return api_error(
            "Database operation unavailable",
            "DATABASE_UNAVAILABLE",
            503,
        )

    return api_success(
        "Teacher account created",
        {
            "teacher": {
                "teacher_id": teacher_id,
                "name": name,
                "email": email,
                "role": "teacher",
                "is_active": True,
            }
        },
        201,
    )


@app.route("/api/admin/teachers/<int:teacher_id>/status", methods=["PATCH"])
@administrator_required
def update_admin_teacher_status(teacher_id):
    data, error = json_body()
    if error:
        return error

    if "is_active" not in data:
        return api_error("is_active is required", "INVALID_STATUS", 400)
    is_active = data["is_active"]
    if not isinstance(is_active, bool):
        return api_error("is_active must be a boolean", "INVALID_STATUS", 400)

    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT teacher_id, name, email, role, is_active
                    FROM teachers
                    WHERE teacher_id = %s AND role = 'teacher'
                    """,
                    (teacher_id,),
                )
                teacher = cursor.fetchone()
                if teacher is None:
                    return api_error("Teacher account not found", "NOT_FOUND", 404)

                cursor.execute(
                    """
                    UPDATE teachers
                    SET is_active = %s
                    WHERE teacher_id = %s AND role = 'teacher'
                    """,
                    (1 if is_active else 0, teacher_id),
                )
    except DatabaseError:
        return api_error(
            "Database operation unavailable",
            "DATABASE_UNAVAILABLE",
            503,
        )

    teacher["is_active"] = is_active
    return api_success(
        "Teacher account status updated",
        {
            "teacher": {
                "teacher_id": teacher["teacher_id"],
                "name": teacher["name"],
                "email": teacher["email"],
                "role": "teacher",
                "is_active": is_active,
            }
        },
    )


# ---------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------

@app.route("/api/dashboard", methods=["GET"])
@login_required
def dashboard_stats():
    teacher_id = current_teacher_id()
    with get_connection() as connection:
        with connection.cursor() as cursor:
            if session.get("role") == "administrator":
                cursor.execute(
                    """
                    SELECT
                        (SELECT COUNT(*) FROM teachers WHERE role = 'teacher') AS teacher_count,
                        (SELECT COUNT(*) FROM students) AS student_count,
                        (SELECT COUNT(*) FROM classrooms) AS classroom_count,
                        (SELECT COUNT(*) FROM subjects) AS subject_count,
                        (SELECT COUNT(*) FROM attendance_sessions
                         WHERE session_status = 'confirmed') AS confirmed_sessions
                    """
                )
                counts = cursor.fetchone()
                cursor.execute(
                    """
                    SELECT
                        SUM(status = 'present') AS present_count,
                        COUNT(*) AS total_count
                    FROM attendance_records
                    WHERE verification_status = 'teacher_confirmed'
                    """
                )
                attendance = cursor.fetchone()
                cursor.execute(
                    """
                    SELECT s.session_id, s.attendance_date, s.session_status,
                           c.classroom_name, sub.subject_name
                    FROM attendance_sessions s
                    JOIN classrooms c ON c.classroom_id = s.classroom_id
                    JOIN subjects sub ON sub.subject_id = s.subject_id
                    WHERE s.session_status = 'confirmed'
                    ORDER BY s.created_at DESC
                    LIMIT 5
                    """
                )
                recent = cursor.fetchall()
            else:
                cursor.execute(
                    """
                    SELECT
                        (SELECT COUNT(*) FROM students s
                         JOIN classrooms c ON c.classroom_id = s.classroom_id
                         WHERE c.teacher_id = %s
                            OR EXISTS (
                                SELECT 1 FROM teacher_assignments a
                                WHERE a.classroom_id = c.classroom_id AND a.teacher_id = %s
                            )) AS student_count,
                        (SELECT COUNT(*) FROM classrooms c
                         WHERE c.teacher_id = %s
                            OR EXISTS (
                                SELECT 1 FROM teacher_assignments a
                                WHERE a.classroom_id = c.classroom_id AND a.teacher_id = %s
                            )) AS classroom_count,
                        (SELECT COUNT(DISTINCT subject_id) FROM teacher_assignments
                         WHERE teacher_id = %s) AS subject_count,
                        (SELECT COUNT(*) FROM attendance_sessions
                         WHERE teacher_id = %s AND session_status = 'confirmed') AS confirmed_sessions
                    """,
                    (teacher_id, teacher_id, teacher_id, teacher_id, teacher_id, teacher_id),
                )
                counts = cursor.fetchone()
                cursor.execute(
                    """
                    SELECT
                        SUM(status = 'present') AS present_count,
                        COUNT(*) AS total_count
                    FROM attendance_records r
                    JOIN attendance_sessions s ON s.session_id = r.session_id
                    WHERE s.teacher_id = %s AND s.session_status = 'confirmed'
                    """,
                    (teacher_id,),
                )
                attendance = cursor.fetchone()
                cursor.execute(
                    """
                    SELECT s.session_id, s.attendance_date, s.session_status,
                           c.classroom_name, sub.subject_name
                    FROM attendance_sessions s
                    JOIN classrooms c ON c.classroom_id = s.classroom_id
                    JOIN subjects sub ON sub.subject_id = s.subject_id
                    WHERE s.teacher_id = %s
                    ORDER BY s.created_at DESC
                    LIMIT 5
                    """,
                    (teacher_id,),
                )
                recent = cursor.fetchall()

    total = attendance["total_count"] or 0
    present = attendance["present_count"] or 0
    percent = round((present / total) * 100, 1) if total else 0
    for row in recent:
        row["attendance_date"] = row["attendance_date"].isoformat()
    counts["average_attendance_percent"] = percent
    counts["recent_sessions"] = recent
    return api_success("Dashboard statistics", counts)


# ---------------------------------------------------------------------
# Student APIs
# ---------------------------------------------------------------------

@app.route("/api/students", methods=["POST"])
@administrator_required
def register_student():
    if not request.mimetype == "multipart/form-data":
        return api_error("Request must use multipart/form-data", "INVALID_CONTENT_TYPE", 400)

    name = request.form.get("name", "").strip()
    usn = request.form.get("usn", "").strip().upper()
    classroom_id = request.form.get("classroom_id", "").strip()
    semester = request.form.get("semester", "").strip()
    consent = request.form.get("consent", "").strip().lower()
    reference_photo = request.files.get("reference_photo")

    if not name or not usn or not classroom_id or reference_photo is None:
        return api_error("Name, USN, classroom and reference photo are required", "MISSING_FIELDS", 400)
    if len(name) > 100 or len(usn) > 30 or len(semester) > 30:
        return api_error("One of the text fields is too long", "INVALID_FIELDS", 400)
    if consent != "yes":
        return api_error(
            "Confirm that the student has consented to facial attendance before uploading a photo",
            "CONSENT_REQUIRED",
            400,
        )
    if not positive_integer_string(classroom_id):
        return api_error("Invalid classroom ID", "INVALID_CLASSROOM_ID", 400)

    image_data, image_error = read_upload(reference_photo)
    if image_error:
        return api_error(image_error, "INVALID_FILE_TYPE", 400)

    photo_hash = hashlib.sha256(image_data).hexdigest()
    saved_path = None
    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT classroom_id FROM classrooms WHERE classroom_id = %s",
                    (int(classroom_id),),
                )
                classroom = cursor.fetchone()
                if classroom is None:
                    return api_error("Classroom not found", "NOT_FOUND", 404)
                cursor.execute("SELECT student_id FROM students WHERE usn = %s", (usn,))
                if cursor.fetchone():
                    return api_error("A student with this USN already exists", "DUPLICATE_USN", 409)

                saved_path = save_image(image_data, REFERENCE_DIR)
                relative_photo = str(saved_path.relative_to(BASE_DIR))
                cursor.execute(
                    """
                    INSERT INTO students (name, usn, classroom_id, semester, photo_path, photo_sha256)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (name, usn, int(classroom_id), semester or None, relative_photo, photo_hash),
                )
                student_id = cursor.lastrowid
                vector = generate_embedding(str(saved_path))
                cursor.execute(
                    """
                    INSERT INTO student_face_embeddings (student_id, embedding, model_name, created_at)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (student_id, json.dumps(vector), MODEL_NAME, datetime.now()),
                )
    except FaceProcessingError as exc:
        if saved_path and saved_path.exists():
            saved_path.unlink()
        return api_error(str(exc), "FACE_PROCESSING_FAILED", 400)
    except DatabaseError as exc:
        if saved_path and saved_path.exists():
            saved_path.unlink()
        return api_error(str(exc), "DATABASE_UNAVAILABLE", 503)
    except Exception:
        if saved_path and saved_path.exists():
            saved_path.unlink()
        raise

    return api_success(
        "Student registered and facial embedding stored",
        {"student_id": student_id, "name": name, "usn": usn, "embedding_model": MODEL_NAME},
        201,
    )


@app.route("/api/students", methods=["GET"])
@login_required
def get_all_students():
    teacher_id = current_teacher_id()
    with get_connection() as connection:
        with connection.cursor() as cursor:
            if session.get("role") == "administrator":
                cursor.execute(
                    """
                    SELECT s.student_id, s.name, s.usn, s.classroom_id, s.semester,
                           c.classroom_name, c.section,
                           EXISTS(
                               SELECT 1 FROM student_face_embeddings e WHERE e.student_id = s.student_id
                           ) AS has_embedding
                    FROM students s
                    JOIN classrooms c ON c.classroom_id = s.classroom_id
                    ORDER BY c.classroom_name, s.name
                    """
                )
            else:
                cursor.execute(
                    """
                    SELECT s.student_id, s.name, s.usn, s.classroom_id, s.semester,
                           c.classroom_name, c.section,
                           EXISTS(
                               SELECT 1 FROM student_face_embeddings e WHERE e.student_id = s.student_id
                           ) AS has_embedding
                    FROM students s
                    JOIN classrooms c ON c.classroom_id = s.classroom_id
                    WHERE c.teacher_id = %s
                       OR EXISTS (
                           SELECT 1 FROM teacher_assignments a
                           WHERE a.classroom_id = c.classroom_id AND a.teacher_id = %s
                       )
                    ORDER BY c.classroom_name, s.name
                    """,
                    (teacher_id, teacher_id),
                )
            students = cursor.fetchall()
    for student in students:
        student["has_embedding"] = bool(student["has_embedding"])
    return api_success("Students retrieved", {"students": students})


@app.route("/api/students/<int:student_id>", methods=["GET"])
@login_required
def get_student_by_id(student_id):
    if student_id <= 0:
        return api_error("Invalid student ID", "INVALID_STUDENT_ID", 400)

    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT s.student_id, s.name, s.usn, s.classroom_id, s.semester,
                       c.classroom_name, c.section,
                       EXISTS(
                           SELECT 1 FROM student_face_embeddings e WHERE e.student_id = s.student_id
                       ) AS has_embedding
                FROM students s
                JOIN classrooms c ON c.classroom_id = s.classroom_id
                WHERE s.student_id = %s
                """,
                (student_id,),
            )
            student = cursor.fetchone()
            if student is None:
                return api_error("Student not found", "NOT_FOUND", 404)
            if (
                session.get("role") != "administrator"
                and teacher_can_access_classroom(cursor, current_teacher_id(), student["classroom_id"]) is None
            ):
                return api_error("You do not have access to this student", "FORBIDDEN", 403)
    student["has_embedding"] = bool(student["has_embedding"])
    return api_success("Student retrieved", {"student": student})


@app.route("/api/students/<int:student_id>", methods=["PUT"])
@administrator_required
def update_student(student_id):
    if student_id <= 0:
        return api_error("Invalid student ID", "INVALID_STUDENT_ID", 400)

    data, error = json_body()
    if error:
        return error

    name = data.get("name")
    usn = data.get("usn")
    classroom_id = data.get("classroom_id")
    semester = data.get("semester", "")

    if not isinstance(name, str) or not isinstance(usn, str):
        return api_error("Name and USN must be text", "INVALID_FIELDS", 400)
    if semester is None:
        semester = ""
    if not isinstance(semester, str):
        return api_error("Semester must be text", "INVALID_FIELDS", 400)

    name = name.strip()
    usn = usn.strip().upper()
    semester = semester.strip()
    if not name or not usn or classroom_id is None:
        return api_error("Name, USN and classroom ID are required", "MISSING_FIELDS", 400)
    if (
        isinstance(classroom_id, bool)
        or not (valid_positive_integer(classroom_id) or positive_integer_string(classroom_id))
    ):
        return api_error("Invalid classroom ID", "INVALID_CLASSROOM_ID", 400)

    classroom_id = int(classroom_id)
    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT student_id, classroom_id, photo_path FROM students WHERE student_id = %s", (student_id,))
                existing = cursor.fetchone()
                if existing is None:
                    return api_error("Student not found", "NOT_FOUND", 404)
                cursor.execute(
                    "SELECT classroom_id FROM classrooms WHERE classroom_id = %s",
                    (classroom_id,),
                )
                if cursor.fetchone() is None:
                    return api_error("Classroom not found", "NOT_FOUND", 404)
                cursor.execute(
                    "SELECT student_id FROM students WHERE usn = %s AND student_id <> %s",
                    (usn, student_id),
                )
                if cursor.fetchone():
                    return api_error("A student with this USN already exists", "DUPLICATE_USN", 409)
                cursor.execute(
                    """
                    UPDATE students
                    SET name = %s, usn = %s, classroom_id = %s, semester = %s
                    WHERE student_id = %s
                    """,
                    (name, usn, classroom_id, semester or None, student_id),
                )
    except DatabaseError as exc:
        return api_error(str(exc), "DATABASE_UNAVAILABLE", 503)

    return api_success("Student updated", {"student_id": student_id})


@app.route("/api/students/<int:student_id>/photo", methods=["POST"])
@administrator_required
def replace_student_photo(student_id):
    reference_photo = request.files.get("reference_photo")
    consent = request.form.get("consent", "").strip().lower()
    if consent != "yes":
        return api_error("Student consent is required before replacing a facial photo", "CONSENT_REQUIRED", 400)
    if reference_photo is None:
        return api_error("Reference photo is required", "MISSING_PHOTO", 400)
    image_data, image_error = read_upload(reference_photo)
    if image_error:
        return api_error(image_error, "INVALID_FILE_TYPE", 400)

    photo_hash = hashlib.sha256(image_data).hexdigest()
    saved_path = None
    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT student_id, classroom_id, photo_path, photo_sha256 FROM students WHERE student_id = %s",
                    (student_id,),
                )
                student = cursor.fetchone()
                if student is None:
                    return api_error("Student not found", "NOT_FOUND", 404)
                if student["photo_sha256"] == photo_hash:
                    return api_success("This photo is already registered, so the embedding was not regenerated")

                saved_path = save_image(image_data, REFERENCE_DIR)
                vector = generate_embedding(str(saved_path))
                cursor.execute("DELETE FROM student_face_embeddings WHERE student_id = %s", (student_id,))
                cursor.execute(
                    """
                    INSERT INTO student_face_embeddings (student_id, embedding, model_name, created_at)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (student_id, json.dumps(vector), MODEL_NAME, datetime.now()),
                )
                cursor.execute(
                    "UPDATE students SET photo_path = %s, photo_sha256 = %s WHERE student_id = %s",
                    (str(saved_path.relative_to(BASE_DIR)), photo_hash, student_id),
                )
                old_path = student["photo_path"]
    except FaceProcessingError as exc:
        if saved_path and saved_path.exists():
            saved_path.unlink()
        return api_error(str(exc), "FACE_PROCESSING_FAILED", 400)
    except DatabaseError as exc:
        if saved_path and saved_path.exists():
            saved_path.unlink()
        return api_error(str(exc), "DATABASE_UNAVAILABLE", 503)

    if old_path:
        old_file = BASE_DIR / old_path
        if old_file.exists() and old_file.resolve().is_relative_to(UPLOAD_ROOT.resolve()):
            old_file.unlink()
    return api_success("Facial photo replaced and a new embedding was stored")


@app.route("/api/students/<int:student_id>", methods=["DELETE"])
@administrator_required
def delete_student(student_id):
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT student_id, classroom_id, photo_path FROM students WHERE student_id = %s",
                (student_id,),
            )
            student = cursor.fetchone()
            if student is None:
                return api_error("Student not found", "NOT_FOUND", 404)
            cursor.execute(
                "SELECT attendance_id FROM attendance_records WHERE student_id = %s LIMIT 1",
                (student_id,),
            )
            if cursor.fetchone():
                return api_error(
                    "This student has attendance history, so the record was kept",
                    "STUDENT_HAS_ATTENDANCE",
                    409,
                )
            cursor.execute("DELETE FROM attendance_proposals WHERE student_id = %s", (student_id,))
            cursor.execute("DELETE FROM students WHERE student_id = %s", (student_id,))
            photo_path = student["photo_path"]
    if photo_path:
        photo = BASE_DIR / photo_path
        if photo.exists() and photo.resolve().is_relative_to(UPLOAD_ROOT.resolve()):
            photo.unlink()
    return api_success("Student deleted")


@app.route("/api/students/<int:student_id>/photo", methods=["GET"])
@administrator_required
def student_photo(student_id):
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT classroom_id, photo_path FROM students WHERE student_id = %s",
                (student_id,),
            )
            student = cursor.fetchone()
            if student is None or not student["photo_path"]:
                return api_error("Photo not found", "NOT_FOUND", 404)
            photo = (BASE_DIR / student["photo_path"]).resolve()
    if not photo.is_relative_to(UPLOAD_ROOT.resolve()) or not photo.exists():
        return api_error("Photo not found", "NOT_FOUND", 404)
    return send_file(photo)


# ---------------------------------------------------------------------
# Classroom APIs
# ---------------------------------------------------------------------

@app.route("/api/classrooms", methods=["GET"])
@login_required
def get_classrooms():
    teacher_id = current_teacher_id()
    with get_connection() as connection:
        with connection.cursor() as cursor:
            if session.get("role") == "administrator":
                cursor.execute(
                    """
                    SELECT c.classroom_id, c.classroom_name, c.section,
                           COUNT(DISTINCT s.student_id) AS student_count
                    FROM classrooms c
                    LEFT JOIN students s ON s.classroom_id = c.classroom_id
                    GROUP BY c.classroom_id, c.classroom_name, c.section
                    ORDER BY c.classroom_name, c.section
                    """
                )
            else:
                cursor.execute(
                    """
                    SELECT c.classroom_id, c.classroom_name, c.section,
                           COUNT(DISTINCT s.student_id) AS student_count
                    FROM classrooms c
                    LEFT JOIN students s ON s.classroom_id = c.classroom_id
                    WHERE c.teacher_id = %s
                       OR EXISTS (
                           SELECT 1 FROM teacher_assignments a
                           WHERE a.classroom_id = c.classroom_id AND a.teacher_id = %s
                       )
                    GROUP BY c.classroom_id, c.classroom_name, c.section
                    ORDER BY c.classroom_name, c.section
                    """,
                    (teacher_id, teacher_id),
                )
            classrooms = cursor.fetchall()
    return api_success("Classrooms retrieved", {"classrooms": classrooms})


@app.route("/api/classrooms", methods=["POST"])
@administrator_required
def create_classroom():
    data, error = json_body()
    if error:
        return error
    classroom_name = data.get("classroom_name")
    section = data.get("section", "")
    if not isinstance(classroom_name, str) or not isinstance(section, str):
        return api_error("Classroom name and section must be text", "INVALID_FIELDS", 400)
    classroom_name = classroom_name.strip()
    section = section.strip()
    if not classroom_name or len(classroom_name) > 100 or len(section) > 50:
        return api_error("Enter a classroom name up to 100 characters", "INVALID_FIELDS", 400)

    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO classrooms (classroom_name, section)
                VALUES (%s, %s)
                """,
                (classroom_name, section or None),
            )
            classroom_id = cursor.lastrowid
    return api_success(
        "Classroom created",
        {"classroom_id": classroom_id, "classroom_name": classroom_name, "section": section or None},
        201,
    )


@app.route("/api/classrooms/<int:classroom_id>", methods=["PUT"])
@administrator_required
def update_classroom(classroom_id):
    data, error = json_body()
    if error:
        return error
    classroom_name = data.get("classroom_name")
    section = data.get("section", "")
    if not isinstance(classroom_name, str) or not isinstance(section, str):
        return api_error("Classroom name and section must be text", "INVALID_FIELDS", 400)
    classroom_name = classroom_name.strip()
    section = section.strip()
    if not classroom_name:
        return api_error("Classroom name is required", "MISSING_FIELDS", 400)

    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT classroom_id FROM classrooms WHERE classroom_id = %s",
                (classroom_id,),
            )
            if cursor.fetchone() is None:
                return api_error("Classroom not found", "NOT_FOUND", 404)
            cursor.execute(
                "UPDATE classrooms SET classroom_name = %s, section = %s WHERE classroom_id = %s",
                (classroom_name, section or None, classroom_id),
            )
    return api_success("Classroom updated", {"classroom_id": classroom_id})


@app.route("/api/classrooms/<int:classroom_id>", methods=["DELETE"])
@administrator_required
def delete_classroom(classroom_id):
    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT classroom_id FROM classrooms WHERE classroom_id = %s",
                    (classroom_id,),
                )
                if cursor.fetchone() is None:
                    return api_error("Classroom not found", "NOT_FOUND", 404)
                cursor.execute(
                    "SELECT student_id FROM students WHERE classroom_id = %s LIMIT 1",
                    (classroom_id,),
                )
                if cursor.fetchone():
                    return api_error(
                        "Remove or move students before deleting this classroom",
                        "CLASSROOM_IN_USE",
                        409,
                    )
                cursor.execute(
                    "SELECT assignment_id FROM teacher_assignments WHERE classroom_id = %s LIMIT 1",
                    (classroom_id,),
                )
                if cursor.fetchone():
                    return api_error(
                        "Remove teacher assignments before deleting this classroom",
                        "CLASSROOM_IN_USE",
                        409,
                    )
                cursor.execute(
                    "SELECT session_id FROM attendance_sessions WHERE classroom_id = %s LIMIT 1",
                    (classroom_id,),
                )
                if cursor.fetchone():
                    return api_error(
                        "This classroom has attendance history and cannot be deleted",
                        "CLASSROOM_HAS_ATTENDANCE",
                        409,
                    )
                cursor.execute(
                    "DELETE FROM classrooms WHERE classroom_id = %s",
                    (classroom_id,),
                )
    except pymysql.err.IntegrityError:
        return api_error(
            "This classroom cannot be deleted while it is in use",
            "CLASSROOM_IN_USE",
            409,
        )
    except DatabaseError:
        return api_error(
            "Database operation unavailable",
            "DATABASE_UNAVAILABLE",
            503,
        )
    return api_success("Classroom deleted", {"classroom_id": classroom_id})


@app.route("/api/classrooms/<int:classroom_id>/students", methods=["GET"])
@login_required
def get_classroom_students(classroom_id):
    if classroom_id <= 0:
        return api_error("Invalid classroom ID", "INVALID_CLASSROOM_ID", 400)
    with get_connection() as connection:
        with connection.cursor() as cursor:
            if (
                session.get("role") != "administrator"
                and teacher_can_access_classroom(cursor, current_teacher_id(), classroom_id) is None
            ):
                return api_error("Classroom not found", "NOT_FOUND", 404)
            students = classroom_students(cursor, classroom_id)
    return api_success("Classroom students retrieved", {"students": students})


# ---------------------------------------------------------------------
# Subject APIs
# ---------------------------------------------------------------------

@app.route("/api/subjects", methods=["GET"])
@login_required
def get_subjects():
    teacher_id = current_teacher_id()
    classroom_filter = request.args.get("classroom_id", "").strip()
    if session.get("role") == "administrator":
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT subject_id, subject_name, subject_code
                    FROM subjects
                    ORDER BY subject_name, subject_code
                    """
                )
                subjects = cursor.fetchall()
        return api_success("Subjects retrieved", {"subjects": subjects})

    params = [teacher_id]
    classroom_sql = ""
    if classroom_filter:
        if not positive_integer_string(classroom_filter):
            return api_error("Invalid classroom ID", "INVALID_CLASSROOM_ID", 400)
        classroom_sql = " AND a.classroom_id = %s"
        params.append(int(classroom_filter))

    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                f"""
                SELECT a.assignment_id, a.classroom_id, a.subject_id,
                       c.classroom_name, c.section,
                       sub.subject_name, sub.subject_code
                FROM teacher_assignments a
                JOIN classrooms c ON c.classroom_id = a.classroom_id
                JOIN subjects sub ON sub.subject_id = a.subject_id
                WHERE a.teacher_id = %s {classroom_sql}
                ORDER BY c.classroom_name, sub.subject_name
                """,
                params,
            )
            subjects = cursor.fetchall()
    return api_success("Subjects retrieved", {"subjects": subjects})


@app.route("/api/subjects", methods=["POST"])
@administrator_required
def add_subject():
    data, error = json_body()
    if error:
        return error

    subject_name = data.get("subject_name")
    subject_code = data.get("subject_code")
    classroom_id = data.get("classroom_id")
    if not isinstance(subject_name, str) or not isinstance(subject_code, str):
        return api_error("Subject name and subject code must be text", "INVALID_FIELDS", 400)
    subject_name = subject_name.strip()
    subject_code = subject_code.strip().upper()
    if not subject_name or not subject_code:
        return api_error("Subject name and subject code are required", "MISSING_FIELDS", 400)
    if len(subject_name) > 100 or len(subject_code) > 30:
        return api_error("Subject name or code is too long", "INVALID_FIELDS", 400)

    if session.get("role") == "administrator":
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT subject_id FROM subjects WHERE subject_code = %s",
                    (subject_code,),
                )
                if cursor.fetchone():
                    return api_error(
                        "A subject with this code already exists",
                        "DUPLICATE_SUBJECT",
                        409,
                    )
                cursor.execute(
                    "INSERT INTO subjects (subject_name, subject_code) VALUES (%s, %s)",
                    (subject_name, subject_code),
                )
                subject_id = cursor.lastrowid
        return api_success(
            "Subject created",
            {
                "subject_id": subject_id,
                "subject_name": subject_name,
                "subject_code": subject_code,
            },
            201,
        )

    if isinstance(classroom_id, bool) or not (
        valid_positive_integer(classroom_id) or positive_integer_string(str(classroom_id) if classroom_id is not None else "")
    ):
        return api_error("Choose a classroom for this subject", "INVALID_CLASSROOM_ID", 400)
    classroom_id = int(classroom_id)

    with get_connection() as connection:
        with connection.cursor() as cursor:
            if teacher_can_access_classroom(cursor, current_teacher_id(), classroom_id) is None:
                return api_error("You do not have access to that classroom", "FORBIDDEN", 403)
            cursor.execute("SELECT subject_id FROM subjects WHERE subject_code = %s", (subject_code,))
            existing = cursor.fetchone()
            if existing:
                subject_id = existing["subject_id"]
            else:
                cursor.execute(
                    "INSERT INTO subjects (subject_name, subject_code) VALUES (%s, %s)",
                    (subject_name, subject_code),
                )
                subject_id = cursor.lastrowid
            if teacher_assignment(cursor, current_teacher_id(), classroom_id, subject_id):
                return api_error("This subject is already linked to that classroom", "DUPLICATE_ASSIGNMENT", 409)
            cursor.execute(
                """
                INSERT INTO teacher_assignments (teacher_id, classroom_id, subject_id)
                VALUES (%s, %s, %s)
                """,
                (current_teacher_id(), classroom_id, subject_id),
            )
    return api_success(
        "Subject saved and linked to the classroom",
        {"subject_id": subject_id, "subject_code": subject_code, "classroom_id": classroom_id},
        201,
    )


@app.route("/api/subjects/<int:subject_id>", methods=["PUT"])
@administrator_required
def update_subject(subject_id):
    data, error = json_body()
    if error:
        return error
    subject_name = data.get("subject_name")
    subject_code = data.get("subject_code")
    if not isinstance(subject_name, str) or not isinstance(subject_code, str):
        return api_error("Subject name and subject code must be text", "INVALID_FIELDS", 400)
    subject_name = subject_name.strip()
    subject_code = subject_code.strip().upper()
    if not subject_name or not subject_code or len(subject_name) > 100 or len(subject_code) > 30:
        return api_error("Enter a valid subject name and code", "INVALID_FIELDS", 400)

    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT subject_id FROM subjects WHERE subject_id = %s",
                    (subject_id,),
                )
                if cursor.fetchone() is None:
                    return api_error("Subject not found", "NOT_FOUND", 404)
                cursor.execute(
                    "SELECT subject_id FROM subjects WHERE subject_code = %s AND subject_id <> %s",
                    (subject_code, subject_id),
                )
                if cursor.fetchone():
                    return api_error("A subject with this code already exists", "DUPLICATE_SUBJECT", 409)
                cursor.execute(
                    "UPDATE subjects SET subject_name = %s, subject_code = %s WHERE subject_id = %s",
                    (subject_name, subject_code, subject_id),
                )
    except pymysql.err.IntegrityError:
        return api_error("A subject with this code already exists", "DUPLICATE_SUBJECT", 409)
    except DatabaseError:
        return api_error("Database operation unavailable", "DATABASE_UNAVAILABLE", 503)
    return api_success(
        "Subject updated",
        {"subject_id": subject_id, "subject_name": subject_name, "subject_code": subject_code},
    )


@app.route("/api/subjects/<int:subject_id>", methods=["DELETE"])
@administrator_required
def delete_subject(subject_id):
    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT subject_id FROM subjects WHERE subject_id = %s",
                    (subject_id,),
                )
                if cursor.fetchone() is None:
                    return api_error("Subject not found", "NOT_FOUND", 404)
                cursor.execute(
                    "SELECT assignment_id FROM teacher_assignments WHERE subject_id = %s LIMIT 1",
                    (subject_id,),
                )
                if cursor.fetchone():
                    return api_error(
                        "Remove teacher assignments before deleting this subject",
                        "SUBJECT_IN_USE",
                        409,
                    )
                cursor.execute(
                    "SELECT session_id FROM attendance_sessions WHERE subject_id = %s LIMIT 1",
                    (subject_id,),
                )
                if cursor.fetchone():
                    return api_error(
                        "This subject has attendance history and cannot be deleted",
                        "SUBJECT_HAS_ATTENDANCE",
                        409,
                    )
                cursor.execute("DELETE FROM subjects WHERE subject_id = %s", (subject_id,))
    except DatabaseError:
        return api_error("Database operation unavailable", "DATABASE_UNAVAILABLE", 503)
    return api_success("Subject deleted", {"subject_id": subject_id})


@app.route("/api/admin/assignments", methods=["GET"])
@administrator_required
def get_admin_assignments():
    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT a.assignment_id, a.teacher_id, t.name AS teacher_name,
                           a.classroom_id, c.classroom_name, c.section,
                           a.subject_id, s.subject_name, s.subject_code
                    FROM teacher_assignments a
                    JOIN teachers t ON t.teacher_id = a.teacher_id
                    JOIN classrooms c ON c.classroom_id = a.classroom_id
                    JOIN subjects s ON s.subject_id = a.subject_id
                    ORDER BY t.name, c.classroom_name, s.subject_name
                    """
                )
                assignments = cursor.fetchall()
    except DatabaseError:
        return api_error("Database operation unavailable", "DATABASE_UNAVAILABLE", 503)
    return api_success("Teacher assignments retrieved", {"assignments": assignments})


@app.route("/api/admin/assignments", methods=["POST"])
@administrator_required
def create_admin_assignment():
    data, error = json_body()
    if error:
        return error
    teacher_id = data.get("teacher_id")
    classroom_id = data.get("classroom_id")
    subject_id = data.get("subject_id")
    if (
        isinstance(teacher_id, bool)
        or isinstance(classroom_id, bool)
        or isinstance(subject_id, bool)
        or not valid_positive_integer(teacher_id)
        or not valid_positive_integer(classroom_id)
        or not valid_positive_integer(subject_id)
    ):
        return api_error("Valid teacher, classroom and subject IDs are required", "INVALID_ASSIGNMENT", 400)

    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT teacher_id FROM teachers
                    WHERE teacher_id = %s AND role = 'teacher' AND is_active = 1
                    """,
                    (teacher_id,),
                )
                if cursor.fetchone() is None:
                    return api_error("Active teacher not found", "INVALID_TEACHER", 404)
                cursor.execute(
                    "SELECT classroom_id FROM classrooms WHERE classroom_id = %s",
                    (classroom_id,),
                )
                if cursor.fetchone() is None:
                    return api_error("Classroom not found", "INVALID_CLASSROOM", 404)
                cursor.execute(
                    "SELECT subject_id FROM subjects WHERE subject_id = %s",
                    (subject_id,),
                )
                if cursor.fetchone() is None:
                    return api_error("Subject not found", "INVALID_SUBJECT", 404)
                cursor.execute(
                    """
                    SELECT assignment_id FROM teacher_assignments
                    WHERE teacher_id = %s AND classroom_id = %s AND subject_id = %s
                    """,
                    (teacher_id, classroom_id, subject_id),
                )
                if cursor.fetchone():
                    return api_error(
                        "This teacher is already assigned to the classroom and subject",
                        "DUPLICATE_ASSIGNMENT",
                        409,
                    )
                cursor.execute(
                    """
                    INSERT INTO teacher_assignments
                        (teacher_id, classroom_id, subject_id)
                    VALUES (%s, %s, %s)
                    """,
                    (teacher_id, classroom_id, subject_id),
                )
                assignment_id = cursor.lastrowid
    except pymysql.err.IntegrityError:
        return api_error(
            "This assignment already exists or references invalid data",
            "INVALID_ASSIGNMENT",
            409,
        )
    except DatabaseError:
        return api_error("Database operation unavailable", "DATABASE_UNAVAILABLE", 503)
    return api_success(
        "Teacher assigned",
        {"assignment_id": assignment_id},
        201,
    )


@app.route("/api/admin/assignments/<int:assignment_id>", methods=["PUT"])
@administrator_required
def update_admin_assignment(assignment_id):
    data, error = json_body()
    if error:
        return error
    teacher_id = data.get("teacher_id")
    classroom_id = data.get("classroom_id")
    subject_id = data.get("subject_id")
    if (
        isinstance(teacher_id, bool)
        or isinstance(classroom_id, bool)
        or isinstance(subject_id, bool)
        or not valid_positive_integer(teacher_id)
        or not valid_positive_integer(classroom_id)
        or not valid_positive_integer(subject_id)
    ):
        return api_error("Valid teacher, classroom and subject IDs are required", "INVALID_ASSIGNMENT", 400)

    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT assignment_id FROM teacher_assignments WHERE assignment_id = %s",
                    (assignment_id,),
                )
                if cursor.fetchone() is None:
                    return api_error("Assignment not found", "NOT_FOUND", 404)
                cursor.execute(
                    """
                    SELECT teacher_id FROM teachers
                    WHERE teacher_id = %s AND role = 'teacher' AND is_active = 1
                    """,
                    (teacher_id,),
                )
                if cursor.fetchone() is None:
                    return api_error("Active teacher not found", "INVALID_TEACHER", 404)
                cursor.execute(
                    "SELECT classroom_id FROM classrooms WHERE classroom_id = %s",
                    (classroom_id,),
                )
                if cursor.fetchone() is None:
                    return api_error("Classroom not found", "INVALID_CLASSROOM", 404)
                cursor.execute(
                    "SELECT subject_id FROM subjects WHERE subject_id = %s",
                    (subject_id,),
                )
                if cursor.fetchone() is None:
                    return api_error("Subject not found", "INVALID_SUBJECT", 404)
                cursor.execute(
                    """
                    SELECT assignment_id FROM teacher_assignments
                    WHERE teacher_id = %s AND classroom_id = %s AND subject_id = %s
                      AND assignment_id <> %s
                    """,
                    (teacher_id, classroom_id, subject_id, assignment_id),
                )
                if cursor.fetchone():
                    return api_error(
                        "This teacher is already assigned to the classroom and subject",
                        "DUPLICATE_ASSIGNMENT",
                        409,
                    )
                cursor.execute(
                    """
                    UPDATE teacher_assignments
                    SET teacher_id = %s, classroom_id = %s, subject_id = %s
                    WHERE assignment_id = %s
                    """,
                    (teacher_id, classroom_id, subject_id, assignment_id),
                )
    except pymysql.err.IntegrityError:
        return api_error("The assignment references invalid data", "INVALID_ASSIGNMENT", 409)
    except DatabaseError:
        return api_error("Database operation unavailable", "DATABASE_UNAVAILABLE", 503)
    return api_success(
        "Teacher assignment updated",
        {"assignment_id": assignment_id},
    )


@app.route("/api/admin/assignments/<int:assignment_id>", methods=["DELETE"])
@administrator_required
def delete_admin_assignment(assignment_id):
    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT assignment_id FROM teacher_assignments WHERE assignment_id = %s",
                    (assignment_id,),
                )
                if cursor.fetchone() is None:
                    return api_error("Assignment not found", "NOT_FOUND", 404)
                cursor.execute(
                    "DELETE FROM teacher_assignments WHERE assignment_id = %s",
                    (assignment_id,),
                )
    except DatabaseError:
        return api_error("Database operation unavailable", "DATABASE_UNAVAILABLE", 503)
    return api_success("Teacher assignment removed", {"assignment_id": assignment_id})


# ---------------------------------------------------------------------
# Attendance APIs
# ---------------------------------------------------------------------

def build_review(cursor, session_row):
    students = classroom_students(cursor, session_row["classroom_id"])
    cursor.execute(
        """
        SELECT proposal_id, student_id, proposed_status, distance, confidence, face_index, source_image
        FROM attendance_proposals
        WHERE session_id = %s
        ORDER BY face_index
        """,
        (session_row["session_id"],),
    )
    proposals = cursor.fetchall()
    by_student = {}
    unknown_faces = []
    for proposal in proposals:
        if proposal["student_id"] is None or proposal["proposed_status"] == "unknown":
            unknown_faces.append(proposal)
        elif proposal["proposed_status"] == "duplicate":
            continue
        else:
            by_student[proposal["student_id"]] = proposal

    records = []
    recognized = 0
    uncertain = 0
    for student in students:
        proposal = by_student.get(student["student_id"])
        if proposal and proposal["proposed_status"] == "present":
            status = "present"
            match = "recognized"
            recognized += 1
        elif proposal and proposal["proposed_status"] == "uncertain":
            status = "absent"
            match = "uncertain"
            uncertain += 1
        else:
            status = "absent"
            match = "not_seen"
        records.append({
            "student_id": student["student_id"],
            "name": student["name"],
            "usn": student["usn"],
            "status": status,
            "match": match,
            "distance": None if proposal is None else proposal["distance"],
            "confidence": None if proposal is None else proposal["confidence"],
        })

    session_copy = dict(session_row)
    session_copy["attendance_date"] = session_row["attendance_date"].isoformat()
    session_copy["created_at"] = session_row["created_at"].isoformat(sep=" ", timespec="minutes")
    return {
        "session": session_copy,
        "records": records,
        "unknown_faces": [
            {
                "face_index": face["face_index"],
                "source_image": face["source_image"],
                "distance": face["distance"],
                "facial_area": None,
            }
            for face in unknown_faces
        ],
        "summary": {
            "recognized": recognized,
            "uncertain": uncertain,
            "unknown_faces": len(unknown_faces),
            "class_size": len(students),
        },
    }


@app.route("/api/attendance/upload", methods=["POST"])
@teacher_required
def upload_attendance():
    if request.mimetype != "multipart/form-data":
        return api_error("Request must contain multipart form data", "INVALID_CONTENT_TYPE", 400)

    classroom_id = request.form.get("classroom_id", "").strip()
    subject_id = request.form.get("subject_id", "").strip()
    attendance_date = request.form.get("attendance_date", "").strip()
    uploaded_files = request.files.getlist("files[]")

    if not classroom_id or not subject_id or not attendance_date or not uploaded_files:
        return api_error(
            "Classroom, subject, attendance date and photos are required",
            "MISSING_FIELDS",
            400,
        )
    if not positive_integer_string(classroom_id):
        return api_error("Invalid classroom ID", "INVALID_CLASSROOM_ID", 400)
    if not positive_integer_string(subject_id):
        return api_error("Invalid subject ID", "INVALID_SUBJECT_ID", 400)
    if not valid_iso_date(attendance_date):
        return api_error(
            "Attendance date must be a valid date in YYYY-MM-DD format",
            "INVALID_ATTENDANCE_DATE",
            400,
        )
    if len(uploaded_files) > MAX_ATTENDANCE_FILES:
        return api_error("Upload up to 8 classroom photographs at a time", "TOO_MANY_FILES", 400)

    images = []
    for uploaded_file in uploaded_files:
        data, image_error = read_upload(uploaded_file)
        if image_error:
            return api_error(image_error, "INVALID_FILE_TYPE", 400)
        images.append(data)

    classroom_id = int(classroom_id)
    subject_id = int(subject_id)
    saved_paths = []
    session_id = None
    teacher_id = current_teacher_id()
    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                if teacher_can_access_classroom(cursor, teacher_id, classroom_id) is None:
                    return api_error("You do not have access to that classroom", "FORBIDDEN", 403)
                if teacher_assignment(cursor, teacher_id, classroom_id, subject_id) is None:
                    return api_error(
                        "Link this subject to the classroom before taking attendance",
                        "SUBJECT_NOT_ASSIGNED",
                        403,
                    )
                cursor.execute(
                    """
                    SELECT session_id FROM attendance_sessions
                    WHERE classroom_id = %s AND subject_id = %s
                      AND attendance_date = %s AND session_status = 'confirmed'
                    LIMIT 1
                    """,
                    (classroom_id, subject_id, attendance_date),
                )
                if cursor.fetchone():
                    return api_error(
                        "Attendance for this class, subject and date is already confirmed",
                        "DUPLICATE_ATTENDANCE",
                        409,
                    )
                cursor.execute(
                    """
                    UPDATE attendance_sessions
                    SET session_status = 'failed', error_message = 'Replaced by a newer upload'
                    WHERE teacher_id = %s AND classroom_id = %s AND subject_id = %s
                      AND attendance_date = %s AND session_status = 'pending_review'
                    """,
                    (teacher_id, classroom_id, subject_id, attendance_date),
                )
                cursor.execute(
                    """
                    INSERT INTO attendance_sessions
                        (teacher_id, classroom_id, subject_id, attendance_date, session_status, created_at)
                    VALUES (%s, %s, %s, %s, 'processing', %s)
                    """,
                    (teacher_id, classroom_id, subject_id, attendance_date, datetime.now()),
                )
                session_id = cursor.lastrowid
                enrolled = enrolled_faces(cursor, classroom_id)

        for data in images:
            saved_paths.append(save_image(data, ATTENDANCE_DIR / str(session_id)))

        if not enrolled:
            result = {
                "recognized_students": [],
                "uncertain_matches": [],
                "unrecognized_faces": [],
                "duplicate_faces": [],
                "review_required": True,
                "face_detection_counts": None,
                "face_diagnostics": [],
            }
            warning = "No registered facial embeddings were found for this classroom."
        else:
            result = recognize_students(saved_paths, enrolled)
            detected = (
                result["recognized_students"]
                or result["uncertain_matches"]
                or result["unrecognized_faces"]
                or result["duplicate_faces"]
            )
            warning = None if detected else "No faces were detected in the uploaded photographs."

        with get_connection() as connection:
            with connection.cursor() as cursor:
                for match in result["recognized_students"]:
                    cursor.execute(
                        """
                        INSERT INTO attendance_proposals
                            (session_id, student_id, proposed_status, distance, confidence, face_index, source_image)
                        VALUES (%s, %s, 'present', %s, %s, %s, %s)
                        """,
                        (session_id, match["student_id"], match["distance"], match["confidence"],
                         match["face_index"], match["source_image"]),
                    )
                for match in result["uncertain_matches"]:
                    cursor.execute(
                        """
                        INSERT INTO attendance_proposals
                            (session_id, student_id, proposed_status, distance, confidence, face_index, source_image)
                        VALUES (%s, %s, 'uncertain', %s, %s, %s, %s)
                        """,
                        (session_id, match["student_id"], match["distance"], match["confidence"],
                         match["face_index"], match["source_image"]),
                    )
                for face in result["unrecognized_faces"]:
                    cursor.execute(
                        """
                        INSERT INTO attendance_proposals
                            (session_id, student_id, proposed_status, distance, confidence, face_index, source_image)
                        VALUES (%s, NULL, 'unknown', %s, NULL, %s, %s)
                        """,
                        (session_id, face.get("nearest_distance"), face["face_index"], face.get("source_image")),
                    )
                for face in result["duplicate_faces"]:
                    cursor.execute(
                        """
                        INSERT INTO attendance_proposals
                            (session_id, student_id, proposed_status, distance, confidence, face_index, source_image)
                        VALUES (%s, %s, 'duplicate', %s, NULL, %s, %s)
                        """,
                        (session_id, face["student_id"], face["distance"], face["face_index"], face.get("source_image")),
                    )
                cursor.execute(
                    """
                    UPDATE attendance_sessions
                    SET session_status = 'pending_review', error_message = %s
                    WHERE session_id = %s
                    """,
                    (warning, session_id),
                )
                cursor.execute("SELECT * FROM attendance_sessions WHERE session_id = %s", (session_id,))
                session_row = cursor.fetchone()
                review = build_review(cursor, session_row)
    except FaceProcessingError as exc:
        _mark_session_failed(session_id, teacher_id, str(exc))
        return api_error(str(exc), "FACE_PROCESSING_FAILED", 400)
    except OSError:
        _mark_session_failed(session_id, teacher_id, "Attendance photo storage failed")
        app.logger.exception("Unable to save photos for attendance session %s", session_id)
        return api_error(
            "Attendance photos could not be saved",
            "UPLOAD_STORAGE_FAILED",
            500,
        )
    except DatabaseError:
        app.logger.exception(
            "Database error during attendance upload for session %s",
            session_id,
        )
        _mark_session_failed(session_id, teacher_id, "Database operation unavailable")
        return api_error("Database operation unavailable", "DATABASE_UNAVAILABLE", 503)
    except pymysql.MySQLError:
        app.logger.exception(
            "Database error during attendance upload for session %s",
            session_id,
        )
        _mark_session_failed(session_id, teacher_id, "Database operation unavailable")
        return api_error("Database operation unavailable", "DATABASE_UNAVAILABLE", 503)

    review["duplicate_faces"] = result["duplicate_faces"]
    review["face_detection_counts"] = result.get("face_detection_counts")
    review["face_diagnostics"] = result.get("face_diagnostics", [])
    areas_by_face_index = {
        face["face_index"]: face.get("facial_area")
        for face in result["unrecognized_faces"]
    }
    for face in review["unknown_faces"]:
        face["facial_area"] = areas_by_face_index.get(face["face_index"])
    return api_success("Classroom photo processed. Review the results before confirming.", review)


def _mark_session_failed(session_id, teacher_id, message):
    if not session_id:
        return
    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE attendance_sessions
                    SET session_status = 'failed', error_message = %s
                    WHERE session_id = %s AND teacher_id = %s
                      AND session_status = 'processing'
                    """,
                    (message[:255], session_id, teacher_id),
                )
    except (DatabaseError, pymysql.MySQLError):
        app.logger.exception("Unable to mark attendance session %s as failed", session_id)


@app.route("/api/attendance/<int:session_id>", methods=["GET"])
@login_required
def get_attendance_session(session_id):
    if session_id <= 0:
        return api_error("Invalid attendance session ID", "INVALID_SESSION_ID", 400)
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT * FROM attendance_sessions WHERE session_id = %s", (session_id,))
            session_row = cursor.fetchone()
            if session_row is None:
                return api_error("Attendance session not found", "NOT_FOUND", 404)
            if (
                session.get("role") != "administrator"
                and session_row["teacher_id"] != current_teacher_id()
            ):
                return api_error("Attendance session not found", "NOT_FOUND", 404)
            if (
                session.get("role") != "administrator"
                and teacher_assignment(
                    cursor,
                    current_teacher_id(),
                    session_row["classroom_id"],
                    session_row["subject_id"],
                ) is None
            ):
                return api_error(
                    "You do not have access to this class and subject",
                    "FORBIDDEN",
                    403,
                )
            review = build_review(cursor, session_row)
    return api_success("Attendance session retrieved", review)


@app.route("/api/attendance/<int:session_id>/images/<filename>", methods=["GET"])
@login_required
def attendance_session_image(session_id, filename):
    if session_id <= 0 or not filename or Path(filename).name != filename:
        return api_error("Attendance image not found", "NOT_FOUND", 404)

    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT teacher_id, classroom_id, subject_id FROM attendance_sessions WHERE session_id = %s",
                (session_id,),
            )
            session_row = cursor.fetchone()
            if session_row is None:
                return api_error("Attendance image not found", "NOT_FOUND", 404)
            if session.get("role") != "administrator":
                if session_row["teacher_id"] != current_teacher_id():
                    return api_error("Attendance image not found", "NOT_FOUND", 404)
                if teacher_assignment(
                    cursor,
                    current_teacher_id(),
                    session_row["classroom_id"],
                    session_row["subject_id"],
                ) is None:
                    return api_error("You do not have access to this image", "FORBIDDEN", 403)
            cursor.execute(
                """
                SELECT proposal_id FROM attendance_proposals
                WHERE session_id = %s AND proposed_status = 'unknown' AND source_image = %s
                LIMIT 1
                """,
                (session_id, filename),
            )
            if cursor.fetchone() is None:
                return api_error("Attendance image not found", "NOT_FOUND", 404)

    image_directory = (ATTENDANCE_DIR / str(session_id)).resolve()
    image_path = (image_directory / filename).resolve()
    if (
        not image_path.is_relative_to(image_directory)
        or image_path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}
        or not image_path.is_file()
    ):
        return api_error("Attendance image not found", "NOT_FOUND", 404)
    return send_file(image_path)


@app.route("/api/attendance/<int:session_id>/confirm", methods=["POST"])
@login_required
def confirm_attendance(session_id):
    if session_id <= 0:
        return api_error("Invalid attendance session ID", "INVALID_SESSION_ID", 400)

    data, error = json_body()
    if error:
        return error
    records = data.get("records")
    if not isinstance(records, list) or not records:
        return api_error("Attendance records are required", "MISSING_RECORDS", 400)

    seen_student_ids = set()
    cleaned = []
    for record in records:
        if not isinstance(record, dict):
            return api_error("Each attendance record must be an object", "INVALID_RECORD", 400)
        student_id = record.get("student_id")
        status = record.get("status")
        if not valid_positive_integer(student_id):
            return api_error("Invalid student ID", "INVALID_STUDENT_ID", 400)
        if status not in ("present", "absent"):
            return api_error(
                "Each record requires a valid status: present or absent",
                "INVALID_RECORD",
                400,
            )
        if student_id in seen_student_ids:
            return api_error("Duplicate student IDs are not allowed", "DUPLICATE_STUDENT_ID", 400)
        seen_student_ids.add(student_id)
        cleaned.append({"student_id": student_id, "status": status})

    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT * FROM attendance_sessions WHERE session_id = %s", (session_id,))
                session_row = cursor.fetchone()
                if session_row is None:
                    return api_error("Attendance session not found", "NOT_FOUND", 404)
                if (
                    session.get("role") != "administrator"
                    and session_row["teacher_id"] != current_teacher_id()
                ):
                    return api_error("Attendance session not found", "NOT_FOUND", 404)
                if (
                    session.get("role") != "administrator"
                    and teacher_assignment(
                        cursor,
                        current_teacher_id(),
                        session_row["classroom_id"],
                        session_row["subject_id"],
                    ) is None
                ):
                    return api_error(
                        "You do not have access to this class and subject",
                        "FORBIDDEN",
                        403,
                    )
                if session_row["session_status"] == "confirmed":
                    return api_error(
                        "This session is already confirmed",
                        "SESSION_ALREADY_CONFIRMED",
                        409,
                    )
                if session_row["session_status"] != "pending_review":
                    return api_error(
                        "This session cannot be confirmed",
                        "SESSION_NOT_PENDING_REVIEW",
                        409,
                    )
                students = classroom_students(cursor, session_row["classroom_id"])
                expected_ids = {student["student_id"] for student in students}
                if seen_student_ids != expected_ids:
                    return api_error(
                        "Confirm every student in the classroom exactly once",
                        "INCOMPLETE_REVIEW",
                        400,
                    )
                cursor.execute(
                    """
                    SELECT student_id, proposed_status FROM attendance_proposals
                    WHERE session_id = %s AND proposed_status = 'uncertain'
                    """,
                    (session_id,),
                )
                uncertain_ids = {row["student_id"] for row in cursor.fetchall()}
                existing_by_student = {}
                for record in cleaned:
                    cursor.execute(
                        """
                        SELECT attendance_id, session_id FROM attendance_records
                        WHERE student_id = %s AND subject_id = %s AND attendance_date = %s
                        """,
                        (record["student_id"], session_row["subject_id"], session_row["attendance_date"]),
                    )
                    existing = cursor.fetchone()
                    if existing and existing["session_id"] != session_id:
                        return api_error(
                            "Attendance for this subject and date already exists",
                            "DUPLICATE_ATTENDANCE",
                            409,
                        )
                    existing_by_student[record["student_id"]] = existing
                cursor.execute(
                    """
                    UPDATE attendance_sessions
                    SET session_status = 'confirmed', error_message = NULL
                    WHERE session_id = %s AND session_status = 'pending_review'
                    """,
                    (session_id,),
                )
                if cursor.rowcount != 1:
                    return api_error(
                        "This session is no longer pending review",
                        "SESSION_NOT_PENDING_REVIEW",
                        409,
                    )
                for record in cleaned:
                    existing = existing_by_student[record["student_id"]]
                    if existing:
                        cursor.execute(
                            """
                            UPDATE attendance_records
                            SET status = %s, verification_status = 'teacher_confirmed', session_id = %s
                            WHERE attendance_id = %s
                            """,
                            (record["status"], session_id, existing["attendance_id"]),
                        )
                        if cursor.rowcount != 1:
                            raise DatabaseError(
                                "An existing attendance record could not be updated"
                            )
                    else:
                        cursor.execute(
                            """
                            INSERT INTO attendance_records
                                (session_id, student_id, subject_id, attendance_date, status, verification_status)
                            VALUES (%s, %s, %s, %s, %s, 'teacher_confirmed')
                            """,
                            (
                                session_id,
                                record["student_id"],
                                session_row["subject_id"],
                                session_row["attendance_date"],
                                record["status"],
                            ),
                        )
    except pymysql.err.IntegrityError:
        return api_error(
            "Attendance for this subject and date already exists",
            "DUPLICATE_ATTENDANCE",
            409,
        )
    except DatabaseError as exc:
        return api_error(str(exc), "DATABASE_UNAVAILABLE", 503)

    present_count = sum(record["status"] == "present" for record in cleaned)
    return api_success(
        "Attendance confirmed",
        {
            "session_id": session_id,
            "present": present_count,
            "absent": len(cleaned) - present_count,
            "uncertain_left_for_teacher": len(uncertain_ids),
        },
    )


@app.route("/api/attendance/records", methods=["GET"])
@login_required
def get_attendance_records():
    classroom_id = request.args.get("classroom_id", "").strip()
    subject_id = request.args.get("subject_id", "").strip()
    attendance_date = request.args.get("attendance_date", "").strip()

    if not classroom_id or not subject_id or not attendance_date:
        return api_error(
            "Classroom ID, subject ID and attendance date are required",
            "MISSING_FILTERS",
            400,
        )
    if not positive_integer_string(classroom_id):
        return api_error("Invalid classroom ID", "INVALID_CLASSROOM_ID", 400)
    if not positive_integer_string(subject_id):
        return api_error("Invalid subject ID", "INVALID_SUBJECT_ID", 400)
    if not valid_iso_date(attendance_date):
        return api_error(
            "Attendance date must be a valid date in YYYY-MM-DD format",
            "INVALID_ATTENDANCE_DATE",
            400,
        )

    with get_connection() as connection:
        with connection.cursor() as cursor:
            if (
                session.get("role") != "administrator"
                and teacher_assignment(cursor, current_teacher_id(), int(classroom_id), int(subject_id)) is None
            ):
                return api_error("You do not have access to that class and subject", "FORBIDDEN", 403)
            owner_filter = ""
            params = [int(classroom_id), int(subject_id), attendance_date]
            if session.get("role") != "administrator":
                owner_filter = " AND sess.teacher_id = %s"
                params.append(current_teacher_id())
            cursor.execute(
                f"""
                SELECT r.attendance_id, r.session_id, r.student_id, s.name, s.usn,
                       r.subject_id, r.attendance_date, r.status, r.verification_status
                FROM attendance_records r
                JOIN students s ON s.student_id = r.student_id
                JOIN attendance_sessions sess ON sess.session_id = r.session_id
                WHERE sess.classroom_id = %s AND r.subject_id = %s AND r.attendance_date = %s
                  AND sess.session_status = 'confirmed'
                  {owner_filter}
                ORDER BY s.name
                """,
                tuple(params),
            )
            records = cursor.fetchall()
    for record in records:
        record["attendance_date"] = record["attendance_date"].isoformat()
    return api_success("Attendance records retrieved", {"records": records})


@app.route("/api/attendance/records", methods=["PUT"])
@teacher_required
def edit_attendance_record():
    data, error = json_body()
    if error:
        return error
    student_id = data.get("student_id")
    subject_id = data.get("subject_id")
    attendance_date = data.get("attendance_date")
    status = data.get("status")
    if not valid_positive_integer(student_id) or not valid_positive_integer(subject_id):
        return api_error("Student and subject are required", "INVALID_FIELDS", 400)
    if not valid_iso_date(attendance_date) or status not in ("present", "absent"):
        return api_error("A valid date and status are required", "INVALID_FIELDS", 400)

    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT r.attendance_id, r.session_id, sess.teacher_id,
                       sess.classroom_id, sess.session_status
                FROM attendance_records r
                JOIN attendance_sessions sess ON sess.session_id = r.session_id
                WHERE r.student_id = %s AND r.subject_id = %s AND r.attendance_date = %s
                FOR UPDATE
                """,
                (student_id, subject_id, attendance_date),
            )
            record = cursor.fetchone()
            if record is None:
                return api_error("Attendance record not found", "NOT_FOUND", 404)
            if record["teacher_id"] != current_teacher_id():
                return api_error("Attendance record not found", "NOT_FOUND", 404)
            if teacher_assignment(
                cursor,
                current_teacher_id(),
                record["classroom_id"],
                subject_id,
            ) is None:
                return api_error("You do not have access to this record", "FORBIDDEN", 403)
            if record["session_status"] != "confirmed":
                return api_error(
                    "Only confirmed attendance records can be updated",
                    "SESSION_NOT_CONFIRMED",
                    409,
                )
            cursor.execute(
                """
                UPDATE attendance_records
                SET status = %s, verification_status = 'teacher_confirmed'
                WHERE attendance_id = %s AND session_id = %s
                """,
                (status, record["attendance_id"], record["session_id"]),
            )
    return api_success("Attendance record updated")


# ---------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------

def report_rows(cursor, teacher_id, classroom_id, subject_id, from_date, to_date):
    if teacher_id is None:
        cursor.execute(
            """
            SELECT COUNT(DISTINCT session_id) AS total_classes
            FROM attendance_sessions
            WHERE classroom_id = %s AND subject_id = %s
              AND session_status = 'confirmed'
              AND attendance_date BETWEEN %s AND %s
            """,
            (classroom_id, subject_id, from_date, to_date),
        )
    else:
        cursor.execute(
            """
            SELECT COUNT(DISTINCT session_id) AS total_classes
            FROM attendance_sessions
            WHERE teacher_id = %s AND classroom_id = %s AND subject_id = %s
              AND session_status = 'confirmed'
              AND attendance_date BETWEEN %s AND %s
            """,
            (teacher_id, classroom_id, subject_id, from_date, to_date),
        )
    total_classes = cursor.fetchone()["total_classes"]

    teacher_filter = ""
    params = [
        subject_id,
        from_date,
        to_date,
        classroom_id,
        subject_id,
        from_date,
        to_date,
        classroom_id,
    ]
    if teacher_id is not None:
        teacher_filter = "AND sess.teacher_id = %s"
        params = [
            subject_id,
            from_date,
            to_date,
            classroom_id,
            subject_id,
            from_date,
            to_date,
            teacher_id,
            classroom_id,
        ]

    cursor.execute(
        f"""
        SELECT s.student_id, s.name, s.usn,
               COUNT(DISTINCT CASE WHEN r.status = 'present' THEN sess.session_id END)
                   AS classes_attended
        FROM students s
        LEFT JOIN attendance_records r
            ON r.student_id = s.student_id
           AND r.subject_id = %s
           AND r.attendance_date BETWEEN %s AND %s
           AND r.verification_status = 'teacher_confirmed'
        LEFT JOIN attendance_sessions sess
            ON sess.session_id = r.session_id
           AND sess.classroom_id = %s
           AND sess.subject_id = %s
           AND sess.session_status = 'confirmed'
           AND sess.attendance_date BETWEEN %s AND %s
           {teacher_filter}
        WHERE s.classroom_id = %s
        GROUP BY s.student_id, s.name, s.usn
        ORDER BY s.name
        """,
        params,
    )
    rows = []
    for row in cursor.fetchall():
        attended = int(row["classes_attended"] or 0)
        attended = min(attended, total_classes)
        percent = round((attended / total_classes) * 100, 1) if total_classes else 0
        percent = min(percent, 100.0)
        rows.append({
            "student_id": row["student_id"],
            "name": row["name"],
            "usn": row["usn"],
            "classes_conducted": total_classes,
            "classes_attended": attended,
            "classes_absent": max(total_classes - attended, 0),
            "attendance_percent": percent,
        })
    return total_classes, rows


@app.route("/api/reports", methods=["GET"])
@login_required
def attendance_report():
    classroom_id = request.args.get("classroom_id", "").strip()
    subject_id = request.args.get("subject_id", "").strip()
    teacher_id = request.args.get("teacher_id", "").strip()
    from_date = request.args.get("from_date", "").strip() or "2000-01-01"
    to_date = request.args.get("to_date", "").strip() or date.today().isoformat()
    if not positive_integer_string(classroom_id) or not positive_integer_string(subject_id):
        return api_error("Classroom and subject are required", "MISSING_FILTERS", 400)
    if not valid_iso_date(from_date) or not valid_iso_date(to_date) or from_date > to_date:
        return api_error("Enter a valid date range", "INVALID_DATE_RANGE", 400)
    if teacher_id and not positive_integer_string(teacher_id):
        return api_error("Invalid teacher ID", "INVALID_TEACHER_ID", 400)

    with get_connection() as connection:
        with connection.cursor() as cursor:
            report_teacher_id = None
            if session.get("role") == "administrator" and teacher_id:
                cursor.execute(
                    """
                    SELECT teacher_id FROM teachers
                    WHERE teacher_id = %s AND role = 'teacher'
                    """,
                    (int(teacher_id),),
                )
                if cursor.fetchone() is None:
                    return api_error("Teacher not found", "NOT_FOUND", 404)
                report_teacher_id = int(teacher_id)
                cursor.execute(
                    """
                    SELECT assignment_id FROM teacher_assignments
                    WHERE teacher_id = %s AND classroom_id = %s AND subject_id = %s
                    """,
                    (report_teacher_id, int(classroom_id), int(subject_id)),
                )
                if cursor.fetchone() is None:
                    return api_error(
                        "This teacher is not assigned to the selected classroom and subject",
                        "SUBJECT_NOT_ASSIGNED",
                        403,
                    )
            if (
                session.get("role") != "administrator"
                and teacher_assignment(cursor, current_teacher_id(), int(classroom_id), int(subject_id)) is None
            ):
                return api_error("You do not have access to that class and subject", "FORBIDDEN", 403)
            total_classes, rows = report_rows(
                cursor,
                report_teacher_id if session.get("role") == "administrator" else current_teacher_id(),
                int(classroom_id),
                int(subject_id),
                from_date,
                to_date,
            )
    return api_success(
        "Attendance report",
        {
            "classroom_id": int(classroom_id),
            "subject_id": int(subject_id),
            "teacher_id": int(teacher_id) if teacher_id else None,
            "from_date": from_date,
            "to_date": to_date,
            "classes_conducted": total_classes,
            "students": rows,
        },
    )


@app.route("/api/reports/export", methods=["GET"])
@login_required
def export_report():
    classroom_id = request.args.get("classroom_id", "").strip()
    subject_id = request.args.get("subject_id", "").strip()
    teacher_id = request.args.get("teacher_id", "").strip()
    from_date = request.args.get("from_date", "").strip() or "2000-01-01"
    to_date = request.args.get("to_date", "").strip() or date.today().isoformat()
    if not positive_integer_string(classroom_id) or not positive_integer_string(subject_id):
        return api_error("Classroom and subject are required", "MISSING_FILTERS", 400)
    if not valid_iso_date(from_date) or not valid_iso_date(to_date) or from_date > to_date:
        return api_error("Enter a valid date range", "INVALID_DATE_RANGE", 400)
    if teacher_id and not positive_integer_string(teacher_id):
        return api_error("Invalid teacher ID", "INVALID_TEACHER_ID", 400)

    with get_connection() as connection:
        with connection.cursor() as cursor:
            report_teacher_id = None
            if session.get("role") == "administrator" and teacher_id:
                cursor.execute(
                    "SELECT teacher_id FROM teachers WHERE teacher_id = %s AND role = 'teacher'",
                    (int(teacher_id),),
                )
                if cursor.fetchone() is None:
                    return api_error("Teacher not found", "NOT_FOUND", 404)
                report_teacher_id = int(teacher_id)
                cursor.execute(
                    """
                    SELECT assignment_id FROM teacher_assignments
                    WHERE teacher_id = %s AND classroom_id = %s AND subject_id = %s
                    """,
                    (report_teacher_id, int(classroom_id), int(subject_id)),
                )
                if cursor.fetchone() is None:
                    return api_error(
                        "This teacher is not assigned to the selected classroom and subject",
                        "SUBJECT_NOT_ASSIGNED",
                        403,
                    )
            if (
                session.get("role") != "administrator"
                and teacher_assignment(cursor, current_teacher_id(), int(classroom_id), int(subject_id)) is None
            ):
                return api_error("You do not have access to that class and subject", "FORBIDDEN", 403)
            _, rows = report_rows(
                cursor,
                report_teacher_id if session.get("role") == "administrator" else current_teacher_id(),
                int(classroom_id),
                int(subject_id),
                from_date,
                to_date,
            )

    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer,
        fieldnames=["student_id", "name", "usn", "classes_conducted", "classes_attended", "classes_absent", "attendance_percent"],
    )
    writer.writeheader()
    safe_rows = (
        {
            **row,
            "name": spreadsheet_safe_text(row["name"]),
            "usn": spreadsheet_safe_text(row["usn"]),
        }
        for row in rows
    )
    writer.writerows(safe_rows)
    payload = io.BytesIO(buffer.getvalue().encode("utf-8"))
    return send_file(
        payload,
        mimetype="text/csv",
        as_attachment=True,
        download_name="attendance-report.csv",
    )


# ---------------------------------------------------------------------
# Run application
# ---------------------------------------------------------------------

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
