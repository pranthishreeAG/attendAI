# API CONTRACT
## Automated Attendance Monitoring using AI-powered Face Recognition

**Version:** 1.0  
**Backend:** Python + Flask  
**Database:** MySQL  
**Face Recognition:** DeepFace  
**Frontend:** HTML, CSS, JavaScript, Bootstrap  
**Communication:** REST API (JSON)

---

## 1. Purpose

This document defines the API endpoints, request formats, response formats, function names and communication rules used by all modules of the project.

All four developers must follow this document while implementing their respective modules.

## 2. General Development Rules

1. Python variables and functions must use snake_case.
2. API endpoints must use consistent naming.
3. JSON keys must use snake_case.
4. All API responses must follow the agreed response structure.
5. All database operations must use the agreed database schema.
6. All IDs must use consistent data types.
7. Authentication must use Flask sessions.
8. Passwords must be hashed using Werkzeug.
9. Face recognition must use DeepFace.
10. Attendance must be confirmed by the teacher before being permanently recorded.

## 3. Standard API Response Format

### Success Response

```json
{
    "success": true,
    "message": "Operation successful",
    "data": {}
}
```

### Error Response

```json
{
    "success": false,
    "message": "An error occurred",
    "error_code": "VALIDATION_ERROR"
}
```

## 4. Authentication APIs

### 4.1 Teacher Login

**Endpoint:** `/api/auth/login`  
**Method:** POST  
**Content-Type:** application/json

Request:

```json
{
    "email": "teacher@example.com",
    "password": "password"
}
```

Successful response:

```json
{
    "success": true,
    "message": "Login successful",
    "data": {
        "teacher": {
            "teacher_id": 1,
            "name": "Teacher Name",
            "email": "teacher@example.com"
        }
    }
}
```

### 4.2 Teacher Logout

**Endpoint:** `/api/auth/logout`  
**Method:** POST

Destroys the current teacher session.

### 4.3 Current Teacher Details

**Endpoint:** `/api/auth/me`  
**Method:** GET

Returns the currently authenticated teacher's details.

## 5. Student Management APIs

### 5.1 Register Student

**Endpoint:** `/api/students`  
**Method:** POST  
**Content-Type:** multipart/form-data

Parameters:

- name
- usn
- classroom_id
- reference_photo

The backend registers the student and generates their facial embedding using DeepFace.

### 5.2 Get All Students

**Endpoint:** `/api/students`  
**Method:** GET

Returns students accessible to the authenticated teacher.

### 5.3 Get Student by ID

**Endpoint:** `/api/students/{student_id}`  
**Method:** GET

Returns the details of a particular student.

### 5.4 Update Student

**Endpoint:** `/api/students/{student_id}`  
**Method:** PUT

Updates student details.

## 6. Classroom APIs

### 6.1 Get Classrooms

**Endpoint:** `/api/classrooms`  
**Method:** GET

Returns classrooms assigned to the authenticated teacher.

### 6.2 Get Classroom Students

**Endpoint:** `/api/classrooms/{classroom_id}/students`  
**Method:** GET

Returns students belonging to a particular classroom.

## 7. Subject APIs

### 7.1 Get Subjects

**Endpoint:** `/api/subjects`  
**Method:** GET

Returns subjects accessible to the authenticated teacher.

### 7.2 Create Subject

**Endpoint:** `/api/subjects`  
**Method:** POST

Creates a subject if the teacher has the required permission.

## 8. Attendance APIs

### 8.1 Upload Classroom Photographs

**Endpoint:** `/api/attendance/upload`  
**Method:** POST  
**Content-Type:** multipart/form-data

Parameters:

- classroom_id
- subject_id
- attendance_date
- files[] (multiple photographs)

Backend responsibilities:

1. Validate the uploaded photographs.
2. Create an attendance session.
3. Detect multiple faces in each photograph.
4. Generate numerical facial embeddings.
5. Compare detected embeddings with registered student embeddings.
6. Identify recognized and unrecognized faces.
7. Avoid duplicate recognition across photographs.
8. Return proposed attendance for teacher review.

Attendance must NOT be finalized automatically.

### 8.2 Get Recognition Results

**Endpoint:** `/api/attendance/{session_id}`  
**Method:** GET

Returns recognition results for the selected session.
The response includes an `unknown_faces` list with each face's `face_index`,
`source_image`, recognition `distance`, and `facial_area` when detector
coordinates are available. Original images may be retrieved with
`GET /api/attendance/{session_id}/images/{filename}` by an authorized session
viewer. Face coordinates are not persisted, so they may be unavailable when
reloading an existing session.

### 8.2.1 View Unknown-Face Source Image

**Endpoint:** `/api/attendance/{session_id}/images/{filename}`  
**Method:** GET

Returns an original uploaded attendance image referenced by an unknown-face
proposal. Access is limited to the session's teacher or an administrator.

### 8.3 Confirm Attendance

**Endpoint:** `/api/attendance/{session_id}/confirm`  
**Method:** POST

Request:

```json
{
    "records": [
        {
            "student_id": 101,
            "status": "present"
        },
        {
            "student_id": 102,
            "status": "absent"
        }
    ]
}
```

Allowed statuses:

- present
- absent

The backend validates the teacher's reviewed records and saves the confirmed attendance.

### 8.4 View Attendance Records

**Endpoint:** `/api/attendance/records`  
**Method:** GET

Query parameters:

- classroom_id
- subject_id
- attendance_date

Returns confirmed attendance records.

### 8.5 Update Confirmed Attendance Status

**Endpoint:** `/api/attendance/records`  
**Method:** PUT  
**Access:** Teachers only. The teacher must own the attendance session and remain assigned to its classroom and subject. Administrators cannot update attendance.

Request fields:

- student_id
- subject_id
- attendance_date
- status (`present` or `absent`)

Only records belonging to confirmed sessions can be updated. Attempts to update an unconfirmed record return `409 SESSION_NOT_CONFIRMED`.

## 9. Face Recognition Module Interfaces

### 9.1 Encoding Module

File: `face_recognition/encoding.py`

Function:

```python
generate_embedding(image_path)
```

Purpose:

Generates a numerical facial embedding from a registered student's reference photograph.

### 9.2 Recognition Module

File: `face_recognition/recognition.py`

Function:

```python
recognize_students(image_paths, classroom_id)
```

Purpose:

- Process multiple classroom photographs.
- Detect multiple faces.
- Generate numerical embeddings.
- Compare embeddings with registered students.
- Identify recognized and unrecognized faces.
- Prevent duplicate recognition.

The function must return a structured result containing:

- recognized_students
- unrecognized_faces
- duplicate_faces
- review_required

The exact result structure will be finalized before module implementation.

## 10. HTTP Status Codes

| Status | Meaning |
|---|---|
| 200 | Successful request |
| 201 | Resource created |
| 400 | Invalid request |
| 401 | Authentication required |
| 403 | Permission denied |
| 404 | Resource not found |
| 409 | Conflict or duplicate |
| 500 | Internal server error |

## 11. Integration Rules

1. All developers must use the exact endpoint names defined here.
2. Frontend developers must use the exact request and response formats.
3. Backend developers must implement the agreed routes.
4. Database developers must follow DATABASE_SCHEMA.md.
5. Face recognition developers must follow the agreed function signatures.
6. All modules must use consistent variable names.
7. No developer should independently change an API or database field.
8. Proposed changes must be discussed with the team before implementation.

---

**END OF API CONTRACT**