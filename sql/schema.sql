-- Safe schema for attendance_db.
-- CREATE TABLE IF NOT EXISTS never deletes existing rows.
-- Extra columns on older databases are added by db.py.

CREATE TABLE IF NOT EXISTS teachers (
    teacher_id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    email VARCHAR(150) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    role VARCHAR(20) NOT NULL DEFAULT 'teacher',
    is_active TINYINT(1) NOT NULL DEFAULT 1
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS classrooms (
    classroom_id INT AUTO_INCREMENT PRIMARY KEY,
    classroom_name VARCHAR(100) NOT NULL,
    section VARCHAR(50) NULL,
    teacher_id INT NULL,
    CONSTRAINT fk_classrooms_teacher
        FOREIGN KEY (teacher_id) REFERENCES teachers(teacher_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS subjects (
    subject_id INT AUTO_INCREMENT PRIMARY KEY,
    subject_name VARCHAR(100) NOT NULL,
    subject_code VARCHAR(30) NOT NULL UNIQUE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS teacher_assignments (
    assignment_id INT AUTO_INCREMENT PRIMARY KEY,
    teacher_id INT NOT NULL,
    classroom_id INT NOT NULL,
    subject_id INT NOT NULL,
    CONSTRAINT uq_teacher_class_subject UNIQUE (teacher_id, classroom_id, subject_id),
    CONSTRAINT fk_assign_teacher FOREIGN KEY (teacher_id) REFERENCES teachers(teacher_id),
    CONSTRAINT fk_assign_classroom FOREIGN KEY (classroom_id) REFERENCES classrooms(classroom_id),
    CONSTRAINT fk_assign_subject FOREIGN KEY (subject_id) REFERENCES subjects(subject_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS students (
    student_id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    usn VARCHAR(30) NOT NULL UNIQUE,
    classroom_id INT NOT NULL,
    semester VARCHAR(30) NULL,
    photo_path VARCHAR(255) NULL,
    photo_sha256 CHAR(64) NULL,
    CONSTRAINT fk_students_classroom FOREIGN KEY (classroom_id) REFERENCES classrooms(classroom_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS student_face_embeddings (
    encoding_id INT AUTO_INCREMENT PRIMARY KEY,
    student_id INT NOT NULL,
    embedding JSON NOT NULL,
    model_name VARCHAR(50) NOT NULL,
    created_at DATETIME NOT NULL,
    CONSTRAINT fk_embeddings_student
        FOREIGN KEY (student_id) REFERENCES students(student_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS attendance_sessions (
    session_id INT AUTO_INCREMENT PRIMARY KEY,
    teacher_id INT NOT NULL,
    classroom_id INT NOT NULL,
    subject_id INT NOT NULL,
    attendance_date DATE NOT NULL,
    session_status VARCHAR(30) NOT NULL,
    created_at DATETIME NOT NULL,
    error_message VARCHAR(255) NULL,
    CONSTRAINT fk_sessions_teacher FOREIGN KEY (teacher_id) REFERENCES teachers(teacher_id),
    CONSTRAINT fk_sessions_classroom FOREIGN KEY (classroom_id) REFERENCES classrooms(classroom_id),
    CONSTRAINT fk_sessions_subject FOREIGN KEY (subject_id) REFERENCES subjects(subject_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS attendance_records (
    attendance_id INT AUTO_INCREMENT PRIMARY KEY,
    session_id INT NOT NULL,
    student_id INT NOT NULL,
    subject_id INT NOT NULL,
    attendance_date DATE NOT NULL,
    status VARCHAR(20) NOT NULL,
    verification_status VARCHAR(30) NOT NULL,
    CONSTRAINT uq_student_subject_date UNIQUE (student_id, subject_id, attendance_date),
    CONSTRAINT fk_records_session FOREIGN KEY (session_id) REFERENCES attendance_sessions(session_id),
    CONSTRAINT fk_records_student FOREIGN KEY (student_id) REFERENCES students(student_id),
    CONSTRAINT fk_records_subject FOREIGN KEY (subject_id) REFERENCES subjects(subject_id)
) ENGINE=InnoDB;

-- Proposed matches live here until the teacher confirms attendance.
-- They are not final attendance records.
CREATE TABLE IF NOT EXISTS attendance_proposals (
    proposal_id INT AUTO_INCREMENT PRIMARY KEY,
    session_id INT NOT NULL,
    student_id INT NULL,
    proposed_status VARCHAR(20) NOT NULL,
    distance DOUBLE NULL,
    confidence DOUBLE NULL,
    face_index INT NOT NULL,
    source_image VARCHAR(255) NULL,
    CONSTRAINT fk_proposals_session
        FOREIGN KEY (session_id) REFERENCES attendance_sessions(session_id) ON DELETE CASCADE,
    CONSTRAINT fk_proposals_student
        FOREIGN KEY (student_id) REFERENCES students(student_id)
) ENGINE=InnoDB;
