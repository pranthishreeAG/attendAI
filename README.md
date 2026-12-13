# AttendAI

College mini-project for automated classroom attendance. A teacher registers students, the app turns each reference photo into a numerical face embedding with DeepFace, and later classroom photographs are compared against those stored numbers.

## Stack

- Python and Flask for the web application
- MySQL for teachers, classrooms, subjects, students, embeddings and attendance
- DeepFace Facenet embeddings compared with cosine distance
- Flask sessions and Werkzeug password hashes
- HTML, CSS, JavaScript and Bootstrap for the interface

## Setup

1. Create a MySQL database user, or use your existing root account.
2. Copy `.env.example` to `.env`.
3. Set `SECRET_KEY` and `DB_PASSWORD`. Do not commit `.env`.
4. Install packages and start the app:

```bash
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:5000. The first successful database call creates the configured database (default `attendance_db`) if it does not exist. Existing tables are kept. New columns are added only when they are missing.

To create the first administrator, run `python create_test_admin.py` after configuring the intended application database. The script displays the configured database and requires its exact name as confirmation. It refuses to create another administrator or overwrite an existing account. The application database helper prepares missing tables and additive columns when the script connects. Do not run this command until you have verified that the configured database is the intended demo database.

`activate_test_admin.py` is a separate account-promotion utility, not first-run setup. It requires the exact configured database and account email to be confirmed before changing an existing account's role and active status.

## Security configuration

Local HTTP development uses `APP_ENV=development` and `SESSION_COOKIE_SECURE=false`. For HTTPS deployment, set `APP_ENV=production` and `SESSION_COOKIE_SECURE=true`; the app enables Secure session cookies by default and refuses to start if that setting is explicitly disabled. Production also requires `RATELIMIT_STORAGE_URI` to point to shared storage (for example Redis); in-memory limiter storage is only for local development.

Login is limited to five attempts per minute and registration to five attempts per hour per client IP. State-changing browser requests require the CSRF token rendered into the page. If deployed behind a proxy, configure trusted proxy handling separately before relying on client IP rate limits.

## How recognition works

Registration stores a Facenet embedding, which is a list of numbers, in `student_face_embeddings`. A classroom photo is split into faces, each face becomes an embedding with the same model, and each new vector is compared with stored vectors using cosine distance.

DeepFace's published Facenet cosine threshold is **0.40**. A smaller distance means the faces are more alike.

- Distance below 0.30: the student is proposed as present.
- Distance from 0.30 up to 0.40: the match is uncertain. The student stays absent until the teacher changes it.
- Distance of 0.40 or more: the face is unknown.
- The same student cannot be recognized twice in one session.

Attendance is written only after the teacher confirms the review. One student can have only one record for a subject on a given date.

This threshold is the library default, with a stricter band for borderline matches. It has not been calibrated on a labeled set of your own classroom photos. Test it with clear, front-facing photographs before relying on it in class.

## Tests

```bash
venv\Scripts\python.exe -m unittest discover tests
```
