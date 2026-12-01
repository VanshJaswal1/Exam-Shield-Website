"""
database.py - SQLite database setup and helper functions for ExamShield India.
Uses parameterized SQL queries throughout to prevent SQL injection.
"""

import os
import sqlite3
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "examshield.db")

INDIAN_STATES_AND_UTS = [
    "Andhra Pradesh",
    "Arunachal Pradesh",
    "Assam",
    "Bihar",
    "Chhattisgarh",
    "Goa",
    "Gujarat",
    "Haryana",
    "Himachal Pradesh",
    "Jharkhand",
    "Karnataka",
    "Kerala",
    "Madhya Pradesh",
    "Maharashtra",
    "Manipur",
    "Meghalaya",
    "Mizoram",
    "Nagaland",
    "Odisha",
    "Punjab",
    "Rajasthan",
    "Sikkim",
    "Tamil Nadu",
    "Telangana",
    "Tripura",
    "Uttar Pradesh",
    "Uttarakhand",
    "West Bengal",
    "Andaman and Nicobar Islands",
    "Chandigarh",
    "Dadra and Nagar Haveli and Daman and Diu",
    "Delhi",
    "Jammu and Kashmir",
    "Ladakh",
    "Lakshadweep",
    "Puducherry",
]


def get_db_connection(db_path=None):
    """Return a SQLite connection with row_factory enabled and foreign keys on."""
    path = db_path or DB_PATH
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def now_str():
    """Return current local timestamp formatted cleanly."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def init_db(db_path=None):
    """Create all required tables if they do not exist, and apply safe column migrations."""
    conn = get_db_connection(db_path)
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS universities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            state TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            phone TEXT NOT NULL,
            department TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS teachers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            university_id INTEGER NOT NULL,
            full_name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            phone TEXT NOT NULL,
            department TEXT NOT NULL,
            designation TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (university_id) REFERENCES universities(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS students (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            university_id INTEGER,
            full_name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            phone TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            state TEXT NOT NULL,
            university_name TEXT NOT NULL,
            course TEXT NOT NULL,
            branch TEXT NOT NULL,
            semester TEXT NOT NULL,
            roll_number TEXT NOT NULL,
            identity_number TEXT NOT NULL UNIQUE,
            face_label INTEGER UNIQUE,
            consent_given INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            FOREIGN KEY (university_id) REFERENCES universities(id) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS student_profiles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL UNIQUE,
            identity_proof_type TEXT NOT NULL,
            identity_proof_ref TEXT NOT NULL,
            demo_doc_path TEXT,
            profile_photo_path TEXT,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS face_references (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER,
            university_id INTEGER,
            target_type TEXT,
            target_id INTEGER,
            face_label INTEGER NOT NULL,
            image_path TEXT NOT NULL,
            photo_label TEXT,
            uploaded_by_teacher_id INTEGER,
            source TEXT NOT NULL DEFAULT 'teacher_upload',
            created_at TEXT NOT NULL,
            FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
            FOREIGN KEY (university_id) REFERENCES universities(id) ON DELETE CASCADE,
            FOREIGN KEY (uploaded_by_teacher_id) REFERENCES teachers(id) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS exams (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            university_id INTEGER NOT NULL,
            teacher_id INTEGER NOT NULL,
            exam_name TEXT NOT NULL,
            subject TEXT NOT NULL,
            description TEXT,
            exam_date TEXT NOT NULL,
            duration_minutes INTEGER NOT NULL,
            total_marks INTEGER NOT NULL,
            password_hash TEXT NOT NULL,
            open_to_all INTEGER NOT NULL DEFAULT 1,
            access_mode TEXT NOT NULL DEFAULT 'all',
            verification_version INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL,
            FOREIGN KEY (university_id) REFERENCES universities(id) ON DELETE CASCADE,
            FOREIGN KEY (teacher_id) REFERENCES teachers(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS quizzes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            university_id INTEGER,
            teacher_id INTEGER,
            student_creator_id INTEGER,
            quiz_name TEXT NOT NULL,
            subject TEXT NOT NULL,
            password_hash TEXT,
            marks_per_question INTEGER NOT NULL DEFAULT 1,
            is_practice INTEGER NOT NULL DEFAULT 0,
            open_to_all INTEGER NOT NULL DEFAULT 1,
            access_mode TEXT NOT NULL DEFAULT 'all',
            verification_version INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL,
            FOREIGN KEY (university_id) REFERENCES universities(id) ON DELETE CASCADE,
            FOREIGN KEY (teacher_id) REFERENCES teachers(id) ON DELETE CASCADE,
            FOREIGN KEY (student_creator_id) REFERENCES students(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS questions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            target_type TEXT NOT NULL CHECK (target_type IN ('exam', 'quiz')),
            target_id INTEGER NOT NULL,
            question_text TEXT NOT NULL,
            option_a TEXT NOT NULL,
            option_b TEXT NOT NULL,
            option_c TEXT NOT NULL,
            option_d TEXT NOT NULL,
            correct_option TEXT NOT NULL CHECK (correct_option IN ('A', 'B', 'C', 'D')),
            marks INTEGER NOT NULL DEFAULT 1,
            question_order INTEGER NOT NULL DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS exam_assignments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            exam_id INTEGER NOT NULL,
            student_id INTEGER NOT NULL,
            assigned_at TEXT NOT NULL,
            UNIQUE (exam_id, student_id),
            FOREIGN KEY (exam_id) REFERENCES exams(id) ON DELETE CASCADE,
            FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS quiz_assignments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            quiz_id INTEGER NOT NULL,
            student_id INTEGER NOT NULL,
            assigned_at TEXT NOT NULL,
            UNIQUE (quiz_id, student_id),
            FOREIGN KEY (quiz_id) REFERENCES quizzes(id) ON DELETE CASCADE,
            FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS exam_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            exam_id INTEGER NOT NULL,
            student_id INTEGER NOT NULL,
            verification_method TEXT NOT NULL,
            started_at TEXT NOT NULL,
            submitted_at TEXT,
            status TEXT NOT NULL DEFAULT 'in_progress',
            answers_json TEXT,
            FOREIGN KEY (exam_id) REFERENCES exams(id) ON DELETE CASCADE,
            FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS quiz_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            quiz_id INTEGER NOT NULL,
            student_id INTEGER NOT NULL,
            verification_method TEXT NOT NULL,
            started_at TEXT NOT NULL,
            submitted_at TEXT,
            status TEXT NOT NULL DEFAULT 'in_progress',
            answers_json TEXT,
            FOREIGN KEY (quiz_id) REFERENCES quizzes(id) ON DELETE CASCADE,
            FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            target_type TEXT NOT NULL CHECK (target_type IN ('exam', 'quiz')),
            target_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            subject TEXT NOT NULL,
            marks_obtained INTEGER NOT NULL,
            total_marks INTEGER NOT NULL,
            percentage REAL NOT NULL,
            correct_answers INTEGER NOT NULL,
            wrong_answers INTEGER NOT NULL,
            completion_status TEXT NOT NULL DEFAULT 'Completed',
            completed_at TEXT NOT NULL,
            FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            university_id INTEGER NOT NULL,
            teacher_id INTEGER,
            student_id INTEGER NOT NULL,
            target_type TEXT NOT NULL CHECK (target_type IN ('exam', 'quiz')),
            target_id INTEGER NOT NULL,
            target_name TEXT NOT NULL,
            notification_type TEXT NOT NULL,
            message TEXT NOT NULL,
            reason TEXT NOT NULL,
            attempt_count INTEGER NOT NULL DEFAULT 1,
            portal_status TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'New',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (university_id) REFERENCES universities(id) ON DELETE CASCADE,
            FOREIGN KEY (teacher_id) REFERENCES teachers(id) ON DELETE SET NULL,
            FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS permission_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            university_id INTEGER NOT NULL,
            student_id INTEGER NOT NULL,
            target_type TEXT NOT NULL CHECK (target_type IN ('exam', 'quiz')),
            target_id INTEGER NOT NULL,
            target_name TEXT NOT NULL,
            camera_problem TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Pending',
            requested_at TEXT NOT NULL,
            decided_at TEXT,
            decided_by_teacher_id INTEGER,
            FOREIGN KEY (university_id) REFERENCES universities(id) ON DELETE CASCADE,
            FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
            FOREIGN KEY (decided_by_teacher_id) REFERENCES teachers(id) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS teacher_permission_decisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            permission_request_id INTEGER NOT NULL,
            university_id INTEGER NOT NULL,
            teacher_id INTEGER NOT NULL,
            student_id INTEGER NOT NULL,
            target_type TEXT NOT NULL CHECK (target_type IN ('exam', 'quiz')),
            target_id INTEGER NOT NULL,
            decision TEXT NOT NULL,
            permission_token TEXT,
            expires_at TEXT,
            consumed INTEGER NOT NULL DEFAULT 0,
            consumed_at TEXT,
            decided_at TEXT NOT NULL,
            FOREIGN KEY (permission_request_id) REFERENCES permission_requests(id) ON DELETE CASCADE,
            FOREIGN KEY (university_id) REFERENCES universities(id) ON DELETE CASCADE,
            FOREIGN KEY (teacher_id) REFERENCES teachers(id) ON DELETE CASCADE,
            FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS books_notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            subject TEXT NOT NULL,
            listing_type TEXT NOT NULL,
            price REAL NOT NULL DEFAULT 0,
            uploader_id INTEGER,
            uploader_role TEXT,
            description TEXT,
            created_at TEXT NOT NULL
        );
        """
    )

    # Safe migrations if older DB already exists
    exam_cols = [r["name"] for r in conn.execute("PRAGMA table_info(exams)").fetchall()]
    if "open_to_all" not in exam_cols:
        conn.execute("ALTER TABLE exams ADD COLUMN open_to_all INTEGER NOT NULL DEFAULT 1")
    if "access_mode" not in exam_cols:
        conn.execute("ALTER TABLE exams ADD COLUMN access_mode TEXT NOT NULL DEFAULT 'all'")
        conn.execute("UPDATE exams SET access_mode = CASE WHEN open_to_all = 0 THEN 'assigned' ELSE 'all' END")
    if "verification_version" not in exam_cols:
        conn.execute("ALTER TABLE exams ADD COLUMN verification_version INTEGER NOT NULL DEFAULT 1")

    quiz_cols = [r["name"] for r in conn.execute("PRAGMA table_info(quizzes)").fetchall()]
    if "open_to_all" not in quiz_cols:
        conn.execute("ALTER TABLE quizzes ADD COLUMN open_to_all INTEGER NOT NULL DEFAULT 1")
    if "access_mode" not in quiz_cols:
        conn.execute("ALTER TABLE quizzes ADD COLUMN access_mode TEXT NOT NULL DEFAULT 'all'")
        conn.execute("UPDATE quizzes SET access_mode = CASE WHEN open_to_all = 0 THEN 'assigned' ELSE 'all' END")
    if "verification_version" not in quiz_cols:
        conn.execute("ALTER TABLE quizzes ADD COLUMN verification_version INTEGER NOT NULL DEFAULT 1")

    face_cols_info = conn.execute("PRAGMA table_info(face_references)").fetchall()
    face_cols = [r["name"] for r in face_cols_info]
    if "university_id" not in face_cols:
        conn.execute("ALTER TABLE face_references ADD COLUMN university_id INTEGER")
    if "photo_label" not in face_cols:
        conn.execute("ALTER TABLE face_references ADD COLUMN photo_label TEXT")
    if "target_type" not in face_cols:
        conn.execute("ALTER TABLE face_references ADD COLUMN target_type TEXT")
    if "target_id" not in face_cols:
        conn.execute("ALTER TABLE face_references ADD COLUMN target_id INTEGER")

    student_id_notnull = any(r["name"] == "student_id" and r["notnull"] == 1 for r in face_cols_info)
    if student_id_notnull:
        conn.executescript(
            """
            PRAGMA foreign_keys = OFF;
            CREATE TABLE face_references_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER,
                university_id INTEGER,
                face_label INTEGER NOT NULL,
                image_path TEXT NOT NULL,
                photo_label TEXT,
                uploaded_by_teacher_id INTEGER,
                source TEXT NOT NULL DEFAULT 'teacher_upload',
                created_at TEXT NOT NULL,
                FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
                FOREIGN KEY (university_id) REFERENCES universities(id) ON DELETE CASCADE,
                FOREIGN KEY (uploaded_by_teacher_id) REFERENCES teachers(id) ON DELETE SET NULL
            );
            INSERT INTO face_references_new (
                id, student_id, university_id, face_label, image_path,
                photo_label, uploaded_by_teacher_id, source, created_at
            )
            SELECT id, student_id, university_id, face_label, image_path,
                   photo_label, uploaded_by_teacher_id, source, created_at
            FROM face_references;
            DROP TABLE face_references;
            ALTER TABLE face_references_new RENAME TO face_references;
            PRAGMA foreign_keys = ON;
            """
        )

    conn.commit()
    conn.close()


def next_face_label(conn):
    """Allocate the next integer face_label across students and face_references for OpenCV LBPH."""
    row1 = conn.execute("SELECT COALESCE(MAX(face_label), 0) AS m FROM students").fetchone()
    row2 = conn.execute("SELECT COALESCE(MAX(face_label), 0) AS m FROM face_references").fetchone()
    return max(int(row1["m"]), int(row2["m"])) + 1


def mask_identity_reference(proof_type, raw_value):
    """
    Never store full Aadhaar numbers or sensitive IDs in plain text.
    Masks input so only the last 4 characters are retained for demo verification.
    """
    cleaned = (raw_value or "").strip()
    if not cleaned:
        return f"DEMO-{proof_type.upper().replace(' ', '-')}"
    if len(cleaned) <= 4:
        return f"XXXX-{cleaned}"
    return "XXXX-XXXX-" + cleaned[-4:]
