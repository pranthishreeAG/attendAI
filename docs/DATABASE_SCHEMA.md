# DATABASE SCHEMA
## Automated Attendance Monitoring using AI-powered Face Recognition

**Version:** 1.0  
**Database:** MySQL  
**Database Name:** attendance_db

---

## 1. Purpose

This document defines the database structure used by the Attendance Monitoring System.

It specifies:
- Database table names.
- Column names and data types.
- Primary keys and foreign keys.
- Relationships between tables.
- Database constraints.

All developers must follow this schema while implementing database operations.

## 2. Database Tables

### 2.1 teachers

Stores teacher login information.

| Column | Data Type | Constraint |
|---|---|---|
| teacher_id | INT | Primary Key, Auto Increment |
| name | VARCHAR(100) | NOT NULL |
| email | VARCHAR(150) | UNIQUE, NOT NULL |
| password_hash | VARCHAR(255) | NOT NULL |

### 2.2 classrooms

Stores classroom information.

| Column | Data Type | Constraint |
|---|---|---|
| classroom_id | INT | Primary Key, Auto Increment |
| classroom_name | VARCHAR(100) | NOT NULL |
| section | VARCHAR(50) | NULL |

### 2.3 subjects

Stores subject information.

| Column | Data Type | Constraint |
|---|---|---|
| subject_id | INT | Primary Key, Auto Increment |
| subject_name | VARCHAR(100) | NOT NULL |
| subject_code | VARCHAR(30) | UNIQUE |

### 2.4 teacher_assignments

Connects teachers with their assigned classrooms and subjects.

| Column | Data Type | Constraint |
|---|---|---|
| assignment_id | INT | Primary Key, Auto Increment |
| teacher_id | INT | Foreign Key |
| classroom_id | INT | Foreign Key |
| subject_id | INT | Foreign Key |

Unique combination:
- teacher_id
- classroom_id
- subject_id

### 2.5 students

Stores student information.

| Column | Data Type | Constraint |
|---|---|---|
| student_id | INT | Primary Key, Auto Increment |
| name | VARCHAR(100) | NOT NULL |
| usn | VARCHAR(30) | UNIQUE, NOT NULL |
| classroom_id | INT | Foreign Key |

### 2.6 student_face_embeddings

Stores numerical facial representations generated using DeepFace.

| Column | Data Type | Constraint |
|---|---|---|
| encoding_id | INT | Primary Key, Auto Increment |
| student_id | INT | Foreign Key |
| embedding | JSON | NOT NULL |
| model_name | VARCHAR(50) | NOT NULL |
| created_at | DATETIME | NOT NULL |

Important:
- Embeddings are numerical representations, not photographs.
- Embeddings must be generated using the agreed DeepFace model.
- All embeddings must use the same model and compatible representation.
- A student may have multiple reference embeddings.

### 2.7 attendance_sessions

Stores individual classroom attendance-processing sessions.

| Column | Data Type | Constraint |
|---|---|---|
| session_id | INT | Primary Key, Auto Increment |
| teacher_id | INT | Foreign Key |
| classroom_id | INT | Foreign Key |
| subject_id | INT | Foreign Key |
| attendance_date | DATE | NOT NULL |
| session_status | VARCHAR(30) | NOT NULL |
| created_at | DATETIME | NOT NULL |

Allowed session statuses:
- processing
- pending_review
- confirmed
- failed

### 2.8 attendance_records

Stores teacher-confirmed attendance records.

| Column | Data Type | Constraint |
|---|---|---|
| attendance_id | INT | Primary Key, Auto Increment |
| session_id | INT | Foreign Key |
| student_id | INT | Foreign Key |
| subject_id | INT | Foreign Key |
| attendance_date | DATE | NOT NULL |
| status | VARCHAR(20) | NOT NULL |
| verification_status | VARCHAR(30) | NOT NULL |

Allowed attendance statuses:
- present
- absent

Allowed verification status:
- teacher_confirmed

Unique constraint:
- student_id
- subject_id
- attendance_date

This prevents duplicate attendance records for the same student, subject and date.

---

## 3. Database Relationships

1. One teacher can have multiple assignments.
2. One classroom can contain multiple students.
3. One classroom can have multiple subjects.
4. One student can have multiple facial embeddings.
5. One attendance session belongs to one teacher, classroom and subject.
6. One attendance session can contain multiple attendance records.
7. One student can have only one confirmed attendance record per subject per date.

---

## 4. Database Naming Conventions

1. All table names must use lowercase letters and underscores.
2. All column names must use snake_case.
3. Primary keys must follow the format table_name_id.
4. Foreign keys must use the referenced table's primary key name.
5. Use appropriate MySQL data types.
6. Use foreign key constraints to maintain relationships.
7. Use parameterized SQL queries to prevent SQL injection.

---

## 5. Database Security Rules

1. Never store plain-text passwords.
2. Store password hashes generated using Werkzeug.
3. Restrict database access to the backend.
4. Never expose database credentials in public repositories.
5. Use environment variables for database configuration.
6. Protect facial embeddings as sensitive biometric information.
7. Only authorized teachers should access their assigned classroom records.
8. Use database transactions when confirming attendance.

---

## 6. Integration Rules

1. All developers must use the exact table names defined in this document.
2. All database queries must use the agreed column names.
3. Foreign key relationships must be maintained.
4. No developer should independently modify the database schema.
5. Any proposed changes must be discussed and approved by the team.
6. The database implementation must remain consistent with API_CONTRACT.md.

---

**END OF DATABASE SCHEMA**