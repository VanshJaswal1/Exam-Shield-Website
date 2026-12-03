"""
app.py - Main Flask application for ExamShield India (Biometric Student Examination Portal).
"""

import json
import os
import re
import shutil
import uuid
from datetime import date
from functools import wraps

from flask import (
    Flask,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from database import (
    BASE_DIR,
    INDIAN_STATES_AND_UTS,
    get_db_connection,
    init_db,
    mask_identity_reference,
    next_face_label,
    now_str,
)
from face_recognition import (
    DOCS_DIR,
    PROFILES_DIR,
    REF_DIR,
    decode_base64_image,
    decode_bytes_image,
    ensure_face_dirs,
    save_private_profile_photo,
    save_student_face_sample,
    train_lbph_model,
    verify_student_face,
)
from notifications import (
    consume_teacher_permission,
    create_permission_request,
    decide_permission_request,
    get_valid_teacher_permission,
    record_wrong_face_notification,
)

MAX_WRONG_FACE_ATTEMPTS = 3
ALLOWED_DOC_EXTENSIONS = {"png", "jpg", "jpeg", "pdf"}
ALLOWED_IMG_EXTENSIONS = {"png", "jpg", "jpeg"}


def create_app(db_path=None):
    app = Flask(__name__)
    app.secret_key = os.environ.get("EXAMSHIELD_SECRET_KEY", "examshield-india-college-demo-secret-key")
    app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16 MB upload limit
    app.config["DB_PATH"] = db_path

    ensure_face_dirs()
    init_db(db_path)

    def db():
        return get_db_connection(app.config.get("DB_PATH"))

    # -------------------- Validation & Auth Helpers --------------------

    def validate_indian_phone(raw_phone):
        """Validate an Indian mobile number (+91 followed by 10 digits starting with 6-9)."""
        cleaned = re.sub(r"[\s\-()]", "", (raw_phone or "").strip())
        if cleaned.startswith("+91"):
            digits = cleaned[3:]
        elif cleaned.startswith("91") and len(cleaned[2:]) == 10:
            digits = cleaned[2:]
        elif cleaned.startswith("0") and len(cleaned) == 11:
            digits = cleaned[1:]
        else:
            digits = cleaned
        if re.fullmatch(r"[6-9]\d{9}", digits):
            return f"+91{digits}"
        return None

    def allowed_file(filename, allowed_set):
        return "." in filename and filename.rsplit(".", 1)[1].lower() in allowed_set

    def clear_student_session():
        for key in ("student_id", "student_name", "student_identity_number", "authorized_entry", "verified_access"):
            session.pop(key, None)

    def clear_university_session():
        for key in ("teacher_id", "university_id", "teacher_name", "university_name"):
            session.pop(key, None)

    def student_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not session.get("student_id"):
                flash("Please log in with a student account to access that page.", "warning")
                return redirect(url_for("student_login"))
            return view(*args, **kwargs)

        return wrapped

    def university_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not session.get("university_id") or not session.get("teacher_id"):
                flash("Access denied. Please log in with a university/teacher account.", "danger")
                return redirect(url_for("university_login"))
            return view(*args, **kwargs)

        return wrapped

    def get_target_item(conn, target_type, target_id):
        if target_type == "exam":
            return conn.execute("SELECT * FROM exams WHERE id = ?", (target_id,)).fetchone()
        if target_type == "quiz":
            return conn.execute(
                "SELECT * FROM quizzes WHERE id = ? AND is_practice = 0", (target_id,)
            ).fetchone()
        return None

    def is_student_assigned(conn, student_id, target_type, target_id):
        """
        Check if a student can access the exam/quiz:
        - Explicitly assigned via exam_assignments / quiz_assignments, OR
        - Assessment has open_to_all = 1 and student belongs to that university.
        """
        if target_type == "exam":
            explicit = conn.execute(
                "SELECT id FROM exam_assignments WHERE exam_id = ? AND student_id = ?",
                (target_id, student_id),
            ).fetchone()
            if explicit:
                return True
            row = conn.execute(
                """
                SELECT e.open_to_all, e.university_id, u.name AS uni_name
                FROM exams e
                JOIN universities u ON u.id = e.university_id
                WHERE e.id = ?
                """,
                (target_id,),
            ).fetchone()
        elif target_type == "quiz":
            explicit = conn.execute(
                "SELECT id FROM quiz_assignments WHERE quiz_id = ? AND student_id = ?",
                (target_id, student_id),
            ).fetchone()
            if explicit:
                return True
            row = conn.execute(
                """
                SELECT q.open_to_all, q.university_id, u.name AS uni_name
                FROM quizzes q
                JOIN universities u ON u.id = q.university_id
                WHERE q.id = ? AND q.is_practice = 0
                """,
                (target_id,),
            ).fetchone()
        else:
            return False

        if not row or not row["open_to_all"]:
            return False

        stu = conn.execute(
            "SELECT university_id, university_name FROM students WHERE id = ?",
            (student_id,),
        ).fetchone()
        if not stu:
            return False

        if stu["university_id"] is not None:
            return stu["university_id"] == row["university_id"]
        return (stu["university_name"] or "").strip().lower() == (row["uni_name"] or "").strip().lower()

    def has_completed_target(conn, student_id, target_type, target_id):
        if target_type == "exam":
            row = conn.execute(
                "SELECT id FROM exam_attempts WHERE exam_id = ? AND student_id = ? AND status = 'completed'",
                (target_id, student_id),
            ).fetchone()
            return row is not None
        if target_type == "quiz":
            row = conn.execute(
                "SELECT id FROM quiz_attempts WHERE quiz_id = ? AND student_id = ? AND status = 'completed'",
                (target_id, student_id),
            ).fetchone()
            return row is not None
        return False

    def link_university_students(conn, university_id, university_name, state):
        conn.execute(
            """
            UPDATE students
            SET university_id = ?
            WHERE university_id IS NULL
              AND LOWER(TRIM(university_name)) = LOWER(TRIM(?))
              AND state = ?
            """,
            (university_id, university_name, state),
        )
        conn.commit()

    def get_current_student(conn):
        student_id = session.get("student_id")
        if not student_id:
            return None
        return conn.execute(
            """
            SELECT s.*, sp.identity_proof_type, sp.identity_proof_ref, sp.profile_photo_path
            FROM students s
            LEFT JOIN student_profiles sp ON sp.student_id = s.id
            WHERE s.id = ?
            """,
            (student_id,),
        ).fetchone()

    def get_current_teacher(conn):
        return conn.execute(
            """
            SELECT t.*, u.name AS university_name, u.state AS university_state, u.email AS university_email
            FROM teachers t
            JOIN universities u ON u.id = t.university_id
            WHERE t.id = ? AND t.university_id = ?
            """,
            (session["teacher_id"], session["university_id"]),
        ).fetchone()

    def save_assessment_uploaded_photos(conn, files, university_id, teacher_id, target_type, target_id):
        """Save any authorized student photos uploaded while creating an exam or quiz."""
        saved = 0
        for photo in files:
            if not photo or not photo.filename:
                continue
            if not allowed_file(photo.filename, ALLOWED_IMG_EXTENSIONS):
                continue
            img_bgr = decode_bytes_image(photo.read())
            if img_bgr is None:
                continue
            face_label = next_face_label(conn)
            ok, _, _ = save_student_face_sample(
                student_id=None,
                face_label=face_label,
                img_bgr=img_bgr,
                conn=conn,
                uploaded_by_teacher_id=teacher_id,
                source="teacher_upload",
                university_id=university_id,
                photo_label=photo.filename,
                target_type=target_type,
                target_id=target_id,
            )
            if ok:
                saved += 1
        return saved

    def normalize_access_mode(raw_mode):
        if raw_mode in ("assigned", "specific"):
            return "assigned"
        if raw_mode == "photos_only":
            return "photos_only"
        return "all"

    def bump_verification_version(conn, target_type, target_id):
        if target_type == "exam" and target_id is not None:
            conn.execute(
                "UPDATE exams SET verification_version = COALESCE(verification_version, 1) + 1 WHERE id = ?",
                (target_id,),
            )
        elif target_type == "quiz" and target_id is not None:
            conn.execute(
                "UPDATE quizzes SET verification_version = COALESCE(verification_version, 1) + 1 WHERE id = ?",
                (target_id,),
            )

    def get_university_badge_counts(conn, university_id):
        alert_count = conn.execute(
            "SELECT COUNT(*) AS cnt FROM notifications WHERE university_id = ? AND status = 'New'",
            (university_id,),
        ).fetchone()["cnt"]
        perm_count = conn.execute(
            "SELECT COUNT(*) AS cnt FROM permission_requests WHERE university_id = ? AND status = 'Pending'",
            (university_id,),
        ).fetchone()["cnt"]
        return alert_count, perm_count

    # -------------------- Public Home & Authentication --------------------

    @app.route("/")
    def index():
        return render_template("index.html")

    @app.route("/logout")
    def logout():
        session.clear()
        flash("You have been logged out safely.", "info")
        return redirect(url_for("index"))

    @app.route("/student/logout")
    def student_logout():
        clear_student_session()
        flash("Student logged out safely.", "info")
        return redirect(url_for("index"))

    @app.route("/university/logout")
    def university_logout():
        clear_university_session()
        flash("University account logged out safely.", "info")
        return redirect(url_for("index"))

    @app.route("/student/register", methods=["GET", "POST"])
    def student_register():
        conn = db()
        universities = conn.execute(
            "SELECT id, name, state FROM universities ORDER BY name ASC"
        ).fetchall()

        if request.method == "POST":
            full_name = request.form.get("full_name", "").strip()
            email = request.form.get("email", "").strip().lower()
            raw_phone = request.form.get("phone", "").strip()
            password = request.form.get("password", "")
            confirm_password = request.form.get("confirm_password", "")
            state = request.form.get("state", "").strip()
            university_name = request.form.get("university_name", "").strip()
            course = request.form.get("course", "").strip()
            branch = request.form.get("branch", "").strip()
            semester = request.form.get("semester", "").strip()
            roll_number = request.form.get("roll_number", "").strip()
            identity_proof_type = request.form.get("identity_proof_type", "").strip()
            identity_proof_ref_raw = request.form.get("identity_proof_ref", "").strip()
            live_photo_data = request.form.get("live_photo_data", "").strip()
            consent = request.form.get("consent")

            errors = [] 
            if not all([full_name, email, raw_phone, password, state, university_name, course, branch, semester, roll_number, identity_proof_type]):
                errors.append("All required fields must be filled.")
            if state not in INDIAN_STATES_AND_UTS:
                errors.append("ExamShield India supports students studying in India only. Please select a valid Indian State or Union Territory.")
            phone = validate_indian_phone(raw_phone)
            if not phone:
                errors.append("Please enter a valid 10-digit Indian mobile number with +91.")
            if len(password) < 6:
                errors.append("Password must be at least 6 characters long.")
            if password != confirm_password:
                errors.append("Password and Confirm Password do not match.")
            if not consent:
                errors.append("You must agree to the biometric & document consent notice before submitting.")
            if not live_photo_data:
                errors.append("Please capture a live photograph using your webcam before submitting.")

            demo_doc_file = request.files.get("demo_doc")
            if not demo_doc_file or not demo_doc_file.filename:
                errors.append("Please upload a demo identity proof document.")
            elif not allowed_file(demo_doc_file.filename, ALLOWED_DOC_EXTENSIONS):
                errors.append("Identity proof document must be a PNG, JPG, JPEG, or PDF file.")

            existing_email = conn.execute("SELECT id FROM students WHERE email = ?", (email,)).fetchone()
            if existing_email:
                errors.append("A student account with this email already exists.")

            identity_number = f"ESI-{roll_number.upper()}"
            existing_id_num = conn.execute(
                "SELECT id FROM students WHERE identity_number = ?", (identity_number,)
            ).fetchone()
            if existing_id_num:
                identity_number = f"ESI-{roll_number.upper()}-{uuid.uuid4().hex[:4].upper()}"

            img_bgr = decode_base64_image(live_photo_data) if live_photo_data else None
            if live_photo_data and img_bgr is None:
                errors.append("Could not decode the captured webcam photograph. Please retake it.")

            if errors:
                for err in errors:
                    flash(err, "danger")
                conn.close()
                return render_template(
                    "student_register.html",
                    states=INDIAN_STATES_AND_UTS,
                    universities=universities,
                    form_data=request.form,
                )

            matched_uni = conn.execute(
                "SELECT id, name FROM universities WHERE LOWER(TRIM(name)) = LOWER(TRIM(?)) AND state = ?",
                (university_name, state),
            ).fetchone()
            if not matched_uni:
                matched_uni = conn.execute(
                    "SELECT id, name FROM universities WHERE LOWER(TRIM(name)) = LOWER(TRIM(?))",
                    (university_name,),
                ).fetchone()
            university_id = matched_uni["id"] if matched_uni else None

            face_label = next_face_label(conn)
            ts = now_str()
            cur = conn.execute(
                """
                INSERT INTO students (
                    university_id, full_name, email, phone, password_hash, state,
                    university_name, course, branch, semester, roll_number,
                    identity_number, face_label, consent_given, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    university_id,
                    full_name,
                    email,
                    phone,
                    generate_password_hash(password),
                    state,
                    university_name,
                    course,
                    branch,
                    semester,
                    roll_number,
                    identity_number,
                    face_label,
                    ts,
                ),
            )
            student_id = cur.lastrowid

            doc_dir = os.path.join(DOCS_DIR, str(student_id))
            os.makedirs(doc_dir, exist_ok=True)
            safe_name = secure_filename(demo_doc_file.filename)
            doc_abs_path = os.path.join(doc_dir, f"{uuid.uuid4().hex[:8]}_{safe_name}")
            demo_doc_file.save(doc_abs_path)
            doc_rel_path = os.path.relpath(doc_abs_path, BASE_DIR)

            profile_rel_path = save_private_profile_photo(student_id, img_bgr)

            masked_ref = mask_identity_reference(identity_proof_type, identity_proof_ref_raw)
            conn.execute(
                """
                INSERT INTO student_profiles (
                    student_id, identity_proof_type, identity_proof_ref,
                    demo_doc_path, profile_photo_path, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (student_id, identity_proof_type, masked_ref, doc_rel_path, profile_rel_path, ts),
            )
            conn.commit()

            ok_face, face_msg, _ = save_student_face_sample(
                student_id,
                face_label,
                img_bgr,
                conn,
                source="registration",
                university_id=university_id,
                photo_label=f"{full_name} (Registration)",
            )
            conn.close()

            if ok_face:
                flash(
                    f"Registration successful! Your Student Identity Number is {identity_number}. Live face sample registered.",
                    "success",
                )
            else:
                flash(
                    f"Account created! Your Student Identity Number is {identity_number}. Note: {face_msg}",
                    "warning",
                )
            return redirect(url_for("student_login"))

        conn.close()
        return render_template(
            "student_register.html",
            states=INDIAN_STATES_AND_UTS,
            universities=universities,
            form_data={},
        )

    @app.route("/student/login", methods=["GET", "POST"])
    def student_login():
        if request.method == "POST":
            identifier = request.form.get("identifier", "").strip()
            password = request.form.get("password", "")

            conn = db()
            student = conn.execute(
                """
                SELECT * FROM students
                WHERE LOWER(email) = LOWER(?)
                   OR UPPER(identity_number) = UPPER(?)
                   OR UPPER(roll_number) = UPPER(?)
                """,
                (identifier, identifier, identifier),
            ).fetchone()
            conn.close()

            if not student or not check_password_hash(student["password_hash"], password):
                flash("Invalid email/identity number or password.", "danger")
                return render_template("student_login.html")

            clear_student_session()
            session.permanent = True
            session["student_id"] = student["id"]
            session["student_name"] = student["full_name"]
            session["student_identity_number"] = student["identity_number"]
            flash(f"Welcome back, {student['full_name']}!", "success")
            return redirect(url_for("student_dashboard"))

        return render_template("student_login.html")

    @app.route("/university/register", methods=["GET", "POST"])
    def university_register():
        if request.method == "POST":
            university_name = request.form.get("university_name", "").strip()
            state = request.form.get("state", "").strip()
            email = request.form.get("email", "").strip().lower()
            raw_phone = request.form.get("phone", "").strip()
            department = request.form.get("department", "").strip()
            teacher_name = request.form.get("teacher_name", "").strip()
            designation = request.form.get("designation", "").strip()
            password = request.form.get("password", "")
            confirm_password = request.form.get("confirm_password", "")

            errors = []
            if not all([university_name, state, email, raw_phone, department, teacher_name, designation, password]):
                errors.append("All fields are required.")
            if state not in INDIAN_STATES_AND_UTS:
                errors.append("Please select a valid Indian State or Union Territory.")
            phone = validate_indian_phone(raw_phone)
            if not phone:
                errors.append("Please enter a valid 10-digit Indian phone number with +91.")
            if len(password) < 6:
                errors.append("Password must be at least 6 characters long.")
            if password != confirm_password:
                errors.append("Password and Confirm Password do not match.")

            conn = db()
            if conn.execute("SELECT id FROM teachers WHERE email = ?", (email,)).fetchone():
                errors.append("A university/teacher account with this email already exists.")
            if conn.execute("SELECT id FROM universities WHERE email = ?", (email,)).fetchone():
                errors.append("A university with this email already exists.")

            if errors:
                conn.close()
                for err in errors:
                    flash(err, "danger")
                return render_template(
                    "university_register.html",
                    states=INDIAN_STATES_AND_UTS,
                    form_data=request.form,
                )

            ts = now_str()
            cur = conn.execute(
                """
                INSERT INTO universities (name, state, email, phone, department, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (university_name, state, email, phone, department, ts),
            )
            university_id = cur.lastrowid

            conn.execute(
                """
                INSERT INTO teachers (
                    university_id, full_name, email, phone, department,
                    designation, password_hash, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    university_id,
                    teacher_name,
                    email,
                    phone,
                    department,
                    designation,
                    generate_password_hash(password),
                    ts,
                ),
            )
            conn.commit()
            link_university_students(conn, university_id, university_name, state)
            conn.close()

            flash("University account registered successfully! Please log in.", "success")
            return redirect(url_for("university_login"))

        return render_template(
            "university_register.html",
            states=INDIAN_STATES_AND_UTS,
            form_data={},
        )

    @app.route("/university/login", methods=["GET", "POST"])
    def university_login():
        if request.method == "POST":
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")

            conn = db()
            teacher = conn.execute(
                """
                SELECT t.*, u.name AS university_name, u.state AS university_state
                FROM teachers t
                JOIN universities u ON u.id = t.university_id
                WHERE LOWER(t.email) = LOWER(?)
                """,
                (email,),
            ).fetchone()
            conn.close()

            if not teacher or not check_password_hash(teacher["password_hash"], password):
                flash("Invalid university email or password.", "danger")
                return render_template("university_login.html")

            clear_university_session()
            session.permanent = True
            session["teacher_id"] = teacher["id"]
            session["university_id"] = teacher["university_id"]
            session["teacher_name"] = teacher["full_name"]
            session["university_name"] = teacher["university_name"]
            flash(f"Welcome, {teacher['full_name']} ({teacher['university_name']})!", "success")
            return redirect(url_for("university_dashboard"))

        return render_template("university_login.html")

    # -------------------- Protected Private Media --------------------

    @app.route("/media/student-photo/<int:student_id>")
    def student_profile_photo(student_id):
        """Serve student profile photos strictly to that student or their university's teacher."""
        conn = db()
        student = conn.execute(
            """
            SELECT s.id, s.university_id, sp.profile_photo_path
            FROM students s
            LEFT JOIN student_profiles sp ON sp.student_id = s.id
            WHERE s.id = ?
            """,
            (student_id,),
        ).fetchone()
        conn.close()

        if not student or not student["profile_photo_path"]:
            abort(404)

        authorized = (
            session.get("student_id") == student_id
            or (
                session.get("university_id") is not None
                and student["university_id"] == session.get("university_id")
            )
        )
        if not authorized:
            abort(403)

        abs_path = os.path.join(BASE_DIR, student["profile_photo_path"])
        if not os.path.exists(abs_path):
            abort(404)
        return send_file(abs_path)

    @app.route("/media/face-ref/<int:ref_id>")
    @university_required
    def face_reference_photo(ref_id):
        """Serve authorized face reference thumbnails strictly to the owning university."""
        university_id = session["university_id"]
        conn = db()
        ref = conn.execute(
            """
            SELECT fr.image_path, fr.university_id, s.university_id AS stu_uni_id
            FROM face_references fr
            LEFT JOIN students s ON s.id = fr.student_id
            WHERE fr.id = ?
            """,
            (ref_id,),
        ).fetchone()
        conn.close()

        if not ref:
            abort(404)
        owner_uni = ref["university_id"] if ref["university_id"] is not None else ref["stu_uni_id"]
        if owner_uni != university_id:
            abort(403)

        abs_path = os.path.join(BASE_DIR, ref["image_path"])
        if not os.path.exists(abs_path):
            abort(404)
        return send_file(abs_path)

    # -------------------- Student Separate Pages (Tabs) --------------------

    @app.route("/student/dashboard")
    @student_required
    def student_dashboard():
        conn = db()
        student = get_current_student(conn)
        if not student:
            conn.close()
            clear_student_session()
            return redirect(url_for("student_login"))

        face_count = conn.execute(
            "SELECT COUNT(*) AS cnt FROM face_references WHERE student_id = ?",
            (student["id"],),
        ).fetchone()["cnt"]
        conn.close()
        return render_template(
            "student_profile.html",
            student=student,
            states=INDIAN_STATES_AND_UTS,
            face_count=face_count,
            active_tab="profile",
        )

    @app.route("/student/exams")
    @student_required
    def student_exams():
        student_id = session["student_id"]
        conn = db()
        student = get_current_student(conn)
        if not student:
            conn.close()
            clear_student_session()
            return redirect(url_for("student_login"))

        assigned_exams = conn.execute(
            """
            SELECT DISTINCT e.id, e.exam_name, e.subject, e.description, e.exam_date,
                   e.duration_minutes, e.total_marks, e.status AS exam_status,
                   ea_att.status AS attempt_status,
                   r.id AS result_id, r.marks_obtained, r.total_marks AS res_total, r.percentage
            FROM exams e
            JOIN universities u ON u.id = e.university_id
            LEFT JOIN exam_assignments ea ON ea.exam_id = e.id AND ea.student_id = ?
            LEFT JOIN exam_attempts ea_att
              ON ea_att.exam_id = e.id AND ea_att.student_id = ? AND ea_att.status = 'completed'
            LEFT JOIN results r
              ON r.target_type = 'exam' AND r.target_id = e.id AND r.student_id = ?
            WHERE ea.student_id IS NOT NULL
               OR (
                   e.open_to_all = 1
                   AND (
                       e.university_id = ?
                       OR (? IS NULL AND LOWER(TRIM(u.name)) = LOWER(TRIM(?)))
                   )
               )
            ORDER BY e.id DESC
            """,
            (
                student_id,
                student_id,
                student_id,
                student["university_id"],
                student["university_id"],
                student["university_name"],
            ),
        ).fetchall()
        conn.close()
        return render_template(
            "student_exams.html",
            student=student,
            assigned_exams=assigned_exams,
            active_tab="exams",
        )

    @app.route("/student/quizzes")
    @student_required
    def student_quizzes():
        student_id = session["student_id"]
        conn = db()
        student = get_current_student(conn)
        if not student:
            conn.close()
            clear_student_session()
            return redirect(url_for("student_login"))

        assigned_quizzes = conn.execute(
            """
            SELECT DISTINCT q.id, q.quiz_name, q.subject, q.status AS quiz_status,
                   qa_att.status AS attempt_status,
                   r.id AS result_id, r.marks_obtained, r.total_marks AS res_total, r.percentage
            FROM quizzes q
            JOIN universities u ON u.id = q.university_id
            LEFT JOIN quiz_assignments qa ON qa.quiz_id = q.id AND qa.student_id = ?
            LEFT JOIN quiz_attempts qa_att
              ON qa_att.quiz_id = q.id AND qa_att.student_id = ? AND qa_att.status = 'completed'
            LEFT JOIN results r
              ON r.target_type = 'quiz' AND r.target_id = q.id AND r.student_id = ?
            WHERE q.is_practice = 0
              AND (
                  qa.student_id IS NOT NULL
                  OR (
                      q.open_to_all = 1
                      AND (
                          q.university_id = ?
                          OR (? IS NULL AND LOWER(TRIM(u.name)) = LOWER(TRIM(?)))
                      )
                  )
              )
            ORDER BY q.id DESC
            """,
            (
                student_id,
                student_id,
                student_id,
                student["university_id"],
                student["university_id"],
                student["university_name"],
            ),
        ).fetchall()
        conn.close()
        return render_template(
            "student_quizzes.html",
            student=student,
            assigned_quizzes=assigned_quizzes,
            active_tab="quizzes",
        )

    @app.route("/student/make-quiz")
    @student_required
    def student_make_quiz():
        student_id = session["student_id"]
        conn = db()
        student = get_current_student(conn)
        practice_quizzes = conn.execute(
            """
            SELECT q.*, (SELECT COUNT(*) FROM questions WHERE target_type='quiz' AND target_id=q.id) AS question_count
            FROM quizzes q
            WHERE q.student_creator_id = ? AND q.is_practice = 1
            ORDER BY q.id DESC
            """,
            (student_id,),
        ).fetchall()
        conn.close()
        return render_template(
            "student_make_quiz.html",
            student=student,
            practice_quizzes=practice_quizzes,
            active_tab="make_quiz",
        )

    @app.route("/student/results")
    @student_required
    def student_results():
        student_id = session["student_id"]
        conn = db()
        student = get_current_student(conn)
        results = conn.execute(
            "SELECT * FROM results WHERE student_id = ? ORDER BY id DESC",
            (student_id,),
        ).fetchall()
        conn.close()
        return render_template(
            "student_results.html",
            student=student,
            results=results,
            active_tab="results",
        )

    @app.route("/student/books-notes")
    @student_required
    def student_books_notes():
        conn = db()
        student = get_current_student(conn)
        books_notes = conn.execute("SELECT * FROM books_notes ORDER BY id DESC").fetchall()
        conn.close()
        return render_template(
            "student_books_notes.html",
            student=student,
            books_notes=books_notes,
            active_tab="books_notes",
        )

    @app.route("/student/profile/update", methods=["POST"])
    @student_required
    def student_profile_update():
        student_id = session["student_id"]
        full_name = request.form.get("full_name", "").strip()
        state = request.form.get("state", "").strip()
        university_name = request.form.get("university_name", "").strip()
        course = request.form.get("course", "").strip()
        branch = request.form.get("branch", "").strip()
        semester = request.form.get("semester", "").strip()

        if not all([full_name, state, university_name, course, branch, semester]):
            flash("Please complete all profile fields.", "danger")
            return redirect(url_for("student_dashboard"))

        if state not in INDIAN_STATES_AND_UTS:
            flash("Please select a valid Indian State or Union Territory.", "danger")
            return redirect(url_for("student_dashboard"))

        conn = db()
        matched_uni = conn.execute(
            "SELECT id FROM universities WHERE LOWER(TRIM(name)) = LOWER(TRIM(?)) AND state = ?",
            (university_name, state),
        ).fetchone()
        if matched_uni:
            conn.execute(
                """
                UPDATE students
                SET full_name = ?, state = ?, university_name = ?, university_id = ?,
                    course = ?, branch = ?, semester = ?
                WHERE id = ?
                """,
                (full_name, state, university_name, matched_uni["id"], course, branch, semester, student_id),
            )
        else:
            conn.execute(
                """
                UPDATE students
                SET full_name = ?, state = ?, university_name = ?,
                    course = ?, branch = ?, semester = ?
                WHERE id = ?
                """,
                (full_name, state, university_name, course, branch, semester, student_id),
            )
        conn.execute(
            "UPDATE student_profiles SET updated_at = ? WHERE student_id = ?",
            (now_str(), student_id),
        )
        conn.commit()
        conn.close()
        session["student_name"] = full_name
        flash("Profile updated successfully.", "success")
        return redirect(url_for("student_dashboard"))

    def remove_student_completely(conn, student_id):
        for folder in (REF_DIR, DOCS_DIR, PROFILES_DIR):
            student_folder = os.path.join(folder, str(student_id))
            if os.path.exists(student_folder):
                shutil.rmtree(student_folder, ignore_errors=True)
        conn.execute("DELETE FROM students WHERE id = ?", (student_id,))
        conn.commit()
        train_lbph_model(conn)

    @app.route("/student/delete-demo-data", methods=["POST"])
    @student_required
    def student_delete_demo_data():
        student_id = session["student_id"]
        conn = db()
        remove_student_completely(conn, student_id)
        conn.close()
        clear_student_session()
        flash("Your demo student account, photos, and identity documents have been deleted.", "info")
        return redirect(url_for("index"))

    @app.route("/student/practice-quiz/create", methods=["POST"])
    @student_required
    def create_practice_quiz():
        student_id = session["student_id"]
        quiz_name = request.form.get("quiz_name", "").strip()
        subject = request.form.get("subject", "").strip() or "Practice"

        q_texts = request.form.getlist("question_text[]")
        opt_as = request.form.getlist("option_a[]")
        opt_bs = request.form.getlist("option_b[]")
        opt_cs = request.form.getlist("option_c[]")
        opt_ds = request.form.getlist("option_d[]")
        corrects = request.form.getlist("correct_option[]")

        if not quiz_name or not q_texts:
            flash("Please provide a quiz name and at least one question.", "danger")
            return redirect(url_for("student_make_quiz"))

        conn = db()
        cur = conn.execute(
            """
            INSERT INTO quizzes (
                university_id, teacher_id, student_creator_id, quiz_name,
                subject, password_hash, marks_per_question, is_practice, open_to_all, status, created_at
            )
            VALUES (NULL, NULL, ?, ?, ?, NULL, 1, 1, 0, 'active', ?)
            """,
            (student_id, quiz_name, subject, now_str()),
        )
        quiz_id = cur.lastrowid

        added = 0
        for idx, q_text in enumerate(q_texts):
            qt = q_text.strip()
            oa = opt_as[idx].strip() if idx < len(opt_as) else ""
            ob = opt_bs[idx].strip() if idx < len(opt_bs) else ""
            oc = opt_cs[idx].strip() if idx < len(opt_cs) else ""
            od = opt_ds[idx].strip() if idx < len(opt_ds) else ""
            corr = corrects[idx].strip().upper() if idx < len(corrects) else "A"
            if corr not in ("A", "B", "C", "D"):
                corr = "A"
            if qt and oa and ob and oc and od:
                added += 1
                conn.execute(
                    """
                    INSERT INTO questions (
                        target_type, target_id, question_text,
                        option_a, option_b, option_c, option_d,
                        correct_option, marks, question_order
                    )
                    VALUES ('quiz', ?, ?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (quiz_id, qt, oa, ob, oc, od, corr, added),
                )

        if added == 0:
            conn.execute("DELETE FROM quizzes WHERE id = ?", (quiz_id,))
            conn.commit()
            conn.close()
            flash("Please complete at least one full multiple-choice question.", "danger")
            return redirect(url_for("student_make_quiz"))

        conn.commit()
        conn.close()
        flash(f"Practice quiz '{quiz_name}' saved with {added} question(s)!", "success")
        return redirect(url_for("student_make_quiz"))

    @app.route("/student/practice-quiz/<int:quiz_id>", methods=["GET", "POST"])
    @student_required
    def attempt_practice_quiz(quiz_id):
        student_id = session["student_id"]
        conn = db()
        quiz = conn.execute(
            "SELECT * FROM quizzes WHERE id = ? AND is_practice = 1 AND student_creator_id = ?",
            (quiz_id, student_id),
        ).fetchone()
        if not quiz:
            conn.close()
            abort(404)

        questions = conn.execute(
            "SELECT * FROM questions WHERE target_type = 'quiz' AND target_id = ? ORDER BY question_order ASC",
            (quiz_id,),
        ).fetchall()

        if request.method == "POST":
            correct_count = 0
            wrong_count = 0
            marks_obtained = 0
            total_marks = sum(q["marks"] for q in questions)
            answers = {}

            for q in questions:
                ans = request.form.get(f"question_{q['id']}", "").strip().upper()
                answers[str(q["id"])] = ans
                if ans == q["correct_option"]:
                    correct_count += 1
                    marks_obtained += q["marks"]
                else:
                    wrong_count += 1

            percentage = round((marks_obtained / total_marks) * 100, 2) if total_marks > 0 else 0.0
            ts = now_str()
            conn.execute(
                """
                INSERT INTO quiz_attempts (quiz_id, student_id, verification_method, started_at, submitted_at, status, answers_json)
                VALUES (?, ?, 'practice', ?, ?, 'completed', ?)
                """,
                (quiz_id, student_id, ts, ts, json.dumps(answers)),
            )
            cur = conn.execute(
                """
                INSERT INTO results (
                    student_id, target_type, target_id, title, subject,
                    marks_obtained, total_marks, percentage,
                    correct_answers, wrong_answers, completion_status, completed_at
                )
                VALUES (?, 'quiz', ?, ?, ?, ?, ?, ?, ?, ?, 'Completed (Practice)', ?)
                """,
                (
                    student_id,
                    quiz_id,
                    quiz["quiz_name"],
                    quiz["subject"],
                    marks_obtained,
                    total_marks,
                    percentage,
                    correct_count,
                    wrong_count,
                    ts,
                ),
            )
            result_id = cur.lastrowid
            conn.commit()
            conn.close()
            return redirect(url_for("view_result", result_id=result_id))

        student = conn.execute("SELECT * FROM students WHERE id = ?", (student_id,)).fetchone()
        conn.close()
        return render_template(
            "exam_page.html",
            target_type="quiz",
            target=quiz,
            title=quiz["quiz_name"],
            duration_minutes=max(5, len(questions) * 2),
            student=student,
            questions=questions,
            is_practice=True,
            submit_url=url_for("attempt_practice_quiz", quiz_id=quiz_id),
        )

    # -------------------- University Separate Pages (Tabs) --------------------

    @app.route("/university/dashboard")
    @university_required
    def university_dashboard():
        university_id = session["university_id"]
        conn = db()
        teacher = get_current_teacher(conn)
        alert_count, perm_count = get_university_badge_counts(conn, university_id)

        stats = {
            "photos": conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM face_references fr
                LEFT JOIN students s ON s.id = fr.student_id
                WHERE fr.university_id = ? OR s.university_id = ?
                """,
                (university_id, university_id),
            ).fetchone()["cnt"],
            "exams": conn.execute(
                "SELECT COUNT(*) AS cnt FROM exams WHERE university_id = ?", (university_id,)
            ).fetchone()["cnt"],
            "quizzes": conn.execute(
                "SELECT COUNT(*) AS cnt FROM quizzes WHERE university_id = ? AND is_practice = 0",
                (university_id,),
            ).fetchone()["cnt"],
            "alerts": alert_count,
            "permissions": perm_count,
        }
        conn.close()
        return render_template(
            "university_profile.html",
            teacher=teacher,
            stats=stats,
            alert_count=alert_count,
            perm_count=perm_count,
            active_tab="profile",
        )

    @app.route("/university/photos", methods=["GET", "POST"])
    @university_required
    def university_photos():
        university_id = session["university_id"]
        teacher_id = session["teacher_id"]
        conn = db()
        teacher = get_current_teacher(conn)

        if request.method == "POST":
            photos = request.files.getlist("photos")
            selected_student_id = request.form.get("student_id", "").strip()
            assessment_target = request.form.get("assessment_target", "").strip()

            target_type = None
            target_id = None
            if ":" in assessment_target:
                parts = assessment_target.split(":", 1)
                if parts[0] in ("exam", "quiz") and parts[1].isdigit():
                    cand_item = get_target_item(conn, parts[0], int(parts[1]))
                    if cand_item and cand_item["university_id"] == university_id:
                        target_type = parts[0]
                        target_id = int(parts[1])

            target_student = None
            if selected_student_id and selected_student_id.isdigit():
                target_student = conn.execute(
                    "SELECT * FROM students WHERE id = ? AND university_id = ?",
                    (int(selected_student_id), university_id),
                ).fetchone()

            saved_count = 0
            errors = []
            for photo in photos:
                if not photo or not photo.filename:
                    continue
                if not allowed_file(photo.filename, ALLOWED_IMG_EXTENSIONS):
                    errors.append(f"{photo.filename}: unsupported format (use JPG or PNG).")
                    continue

                img_bgr = decode_bytes_image(photo.read())
                if target_student:
                    face_label = target_student["face_label"] or next_face_label(conn)
                    if not target_student["face_label"]:
                        conn.execute(
                            "UPDATE students SET face_label = ? WHERE id = ?",
                            (face_label, target_student["id"]),
                        )
                        conn.commit()
                    stu_id = target_student["id"]
                    label_text = f"{target_student['full_name']} ({photo.filename})"
                else:
                    face_label = next_face_label(conn)
                    stu_id = None
                    label_text = photo.filename

                ok, msg, _ = save_student_face_sample(
                    student_id=stu_id,
                    face_label=face_label,
                    img_bgr=img_bgr,
                    conn=conn,
                    uploaded_by_teacher_id=teacher_id,
                    source="teacher_upload",
                    university_id=university_id,
                    photo_label=label_text,
                    target_type=target_type,
                    target_id=target_id,
                )
                if ok:
                    saved_count += 1
                else:
                    errors.append(f"{photo.filename}: {msg}")

            if saved_count > 0:
                if target_type and target_id is not None:
                    bump_verification_version(conn, target_type, target_id)
                    conn.commit()
                flash(
                    f"Uploaded and trained {saved_count} authorized photo(s) for exam verification!",
                    "success",
                )
            elif not errors:
                flash("Please choose at least one PNG or JPG photograph to upload.", "warning")
            for err in errors:
                flash(err, "warning")

            conn.close()
            return redirect(url_for("university_photos"))

        students = conn.execute(
            "SELECT id, full_name, roll_number, identity_number FROM students WHERE university_id = ? ORDER BY full_name ASC",
            (university_id,),
        ).fetchall()

        exams = conn.execute(
            "SELECT id, exam_name, subject FROM exams WHERE university_id = ? ORDER BY id DESC",
            (university_id,),
        ).fetchall()

        quizzes = conn.execute(
            "SELECT id, quiz_name, subject FROM quizzes WHERE university_id = ? AND is_practice = 0 ORDER BY id DESC",
            (university_id,),
        ).fetchall()

        uploaded_photos = conn.execute(
            """
            SELECT fr.*, s.full_name AS student_name, s.roll_number,
                   e.exam_name AS target_exam_name, q.quiz_name AS target_quiz_name
            FROM face_references fr
            LEFT JOIN students s ON s.id = fr.student_id
            LEFT JOIN exams e ON fr.target_type = 'exam' AND e.id = fr.target_id
            LEFT JOIN quizzes q ON fr.target_type = 'quiz' AND q.id = fr.target_id
            WHERE fr.university_id = ? OR s.university_id = ?
            ORDER BY fr.id DESC
            """,
            (university_id, university_id),
        ).fetchall()

        alert_count, perm_count = get_university_badge_counts(conn, university_id)
        conn.close()
        return render_template(
            "university_photos.html",
            teacher=teacher,
            students=students,
            exams=exams,
            quizzes=quizzes,
            uploaded_photos=uploaded_photos,
            alert_count=alert_count,
            perm_count=perm_count,
            active_tab="photos",
        )

    @app.route("/university/photos/<int:ref_id>/delete", methods=["POST"])
    @university_required
    def university_delete_photo(ref_id):
        university_id = session["university_id"]
        conn = db()
        ref = conn.execute(
            """
            SELECT fr.*, s.university_id AS stu_uni_id
            FROM face_references fr
            LEFT JOIN students s ON s.id = fr.student_id
            WHERE fr.id = ?
            """,
            (ref_id,),
        ).fetchone()
        if not ref:
            conn.close()
            abort(404)
        owner_uni = ref["university_id"] if ref["university_id"] is not None else ref["stu_uni_id"]
        if owner_uni != university_id:
            conn.close()
            abort(403)

        abs_path = os.path.join(BASE_DIR, ref["image_path"])
        if os.path.exists(abs_path):
            os.remove(abs_path)
        conn.execute("DELETE FROM face_references WHERE id = ?", (ref_id,))
        bump_verification_version(conn, ref["target_type"], ref["target_id"])
        conn.commit()
        train_lbph_model(conn)
        conn.close()
        flash("Authorized photo removed and face recognizer updated.", "info")
        return redirect(url_for("university_photos"))

    @app.route("/university/create-exam", methods=["GET", "POST"])
    @university_required
    def university_create_exam():
        university_id = session["university_id"]
        teacher_id = session["teacher_id"]
        conn = db()
        teacher = get_current_teacher(conn)
        students = conn.execute(
            "SELECT * FROM students WHERE university_id = ? ORDER BY full_name ASC",
            (university_id,),
        ).fetchall()
        alert_count, perm_count = get_university_badge_counts(conn, university_id)

        if request.method == "POST":
            exam_name = request.form.get("exam_name", "").strip()
            subject = request.form.get("subject", "").strip()
            description = request.form.get("description", "").strip()
            exam_date = request.form.get("exam_date", "").strip() or date.today().isoformat()
            duration_minutes = request.form.get("duration_minutes", type=int) or 30
            total_marks_input = request.form.get("total_marks", type=int) or 0
            exam_password = request.form.get("exam_password", "").strip()
            assignment_mode = request.form.get("assignment_mode", "all")
            assigned_ids = request.form.getlist("assigned_students")

            q_texts = request.form.getlist("question_text[]")
            opt_as = request.form.getlist("option_a[]")
            opt_bs = request.form.getlist("option_b[]")
            opt_cs = request.form.getlist("option_c[]")
            opt_ds = request.form.getlist("option_d[]")
            corrects = request.form.getlist("correct_option[]")
            q_marks_list = request.form.getlist("question_marks[]")

            if not all([exam_name, subject, exam_password]) or not q_texts:
                conn.close()
                flash("Exam name, subject, entry password, and at least one question are required.", "danger")
                return render_template(
                    "university_create_exam.html",
                    teacher=teacher,
                    students=students,
                    today_date=date.today().isoformat(),
                    alert_count=alert_count,
                    perm_count=perm_count,
                    active_tab="create_exam",
                )

            valid_questions = []
            computed_total = 0
            for idx, qt in enumerate(q_texts):
                qt = qt.strip()
                oa = opt_as[idx].strip() if idx < len(opt_as) else ""
                ob = opt_bs[idx].strip() if idx < len(opt_bs) else ""
                oc = opt_cs[idx].strip() if idx < len(opt_cs) else ""
                od = opt_ds[idx].strip() if idx < len(opt_ds) else ""
                corr = corrects[idx].strip().upper() if idx < len(corrects) else "A"
                if corr not in ("A", "B", "C", "D"):
                    corr = "A"
                try:
                    qm = max(1, int(q_marks_list[idx])) if idx < len(q_marks_list) else 1
                except ValueError:
                    qm = 1
                if qt and oa and ob and oc and od:
                    computed_total += qm
                    valid_questions.append((qt, oa, ob, oc, od, corr, qm))

            if not valid_questions:
                conn.close()
                flash("Please fill in at least one complete multiple-choice question with all 4 options.", "danger")
                return render_template(
                    "university_create_exam.html",
                    teacher=teacher,
                    students=students,
                    today_date=date.today().isoformat(),
                    alert_count=alert_count,
                    perm_count=perm_count,
                    active_tab="create_exam",
                )

            access_mode = normalize_access_mode(assignment_mode)
            open_to_all = 0 if access_mode == "assigned" else 1
            final_total_marks = total_marks_input if total_marks_input > 0 else computed_total
            ts = now_str()
            cur = conn.execute(
                """
                INSERT INTO exams (
                    university_id, teacher_id, exam_name, subject, description,
                    exam_date, duration_minutes, total_marks, password_hash, open_to_all, access_mode, status, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)
                """,
                (
                    university_id,
                    teacher_id,
                    exam_name,
                    subject,
                    description,
                    exam_date,
                    duration_minutes,
                    final_total_marks,
                    generate_password_hash(exam_password),
                    open_to_all,
                    access_mode,
                    ts,
                ),
            )
            exam_id = cur.lastrowid

            for order_idx, q in enumerate(valid_questions, start=1):
                conn.execute(
                    """
                    INSERT INTO questions (
                        target_type, target_id, question_text, option_a, option_b,
                        option_c, option_d, correct_option, marks, question_order
                    )
                    VALUES ('exam', ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (exam_id, *q, order_idx),
                )

            if open_to_all == 0:
                for sid_str in assigned_ids:
                    if sid_str.isdigit():
                        sid = int(sid_str)
                        if conn.execute(
                            "SELECT id FROM students WHERE id = ? AND university_id = ?",
                            (sid, university_id),
                        ).fetchone():
                            conn.execute(
                                "INSERT OR IGNORE INTO exam_assignments (exam_id, student_id, assigned_at) VALUES (?, ?, ?)",
                                (exam_id, sid, ts),
                            )

            conn.commit()
            uploaded_count = save_assessment_uploaded_photos(
                conn, request.files.getlist("authorized_photos"), university_id, teacher_id, "exam", exam_id
            )
            conn.close()
            photo_note = f" and {uploaded_count} authorized photo(s)" if uploaded_count else ""
            flash(f"Exam '{exam_name}' created successfully with {len(valid_questions)} question(s){photo_note}!", "success")
            return redirect(url_for("university_manage"))

        conn.close()
        return render_template(
            "university_create_exam.html",
            teacher=teacher,
            students=students,
            today_date=date.today().isoformat(),
            alert_count=alert_count,
            perm_count=perm_count,
            active_tab="create_exam",
        )

    @app.route("/university/create-quiz", methods=["GET", "POST"])
    @university_required
    def university_create_quiz():
        university_id = session["university_id"]
        teacher_id = session["teacher_id"]
        conn = db()
        teacher = get_current_teacher(conn)
        students = conn.execute(
            "SELECT * FROM students WHERE university_id = ? ORDER BY full_name ASC",
            (university_id,),
        ).fetchall()
        alert_count, perm_count = get_university_badge_counts(conn, university_id)

        if request.method == "POST":
            quiz_name = request.form.get("quiz_name", "").strip()
            subject = request.form.get("subject", "").strip()
            quiz_password = request.form.get("quiz_password", "").strip()
            marks_per_question = request.form.get("marks_per_question", type=int) or 1
            assignment_mode = request.form.get("assignment_mode", "all")
            assigned_ids = request.form.getlist("assigned_students")

            q_texts = request.form.getlist("question_text[]")
            opt_as = request.form.getlist("option_a[]")
            opt_bs = request.form.getlist("option_b[]")
            opt_cs = request.form.getlist("option_c[]")
            opt_ds = request.form.getlist("option_d[]")
            corrects = request.form.getlist("correct_option[]")

            if not all([quiz_name, subject, quiz_password]) or not q_texts:
                conn.close()
                flash("Quiz name, subject, password, and at least one question are required.", "danger")
                return render_template(
                    "university_create_quiz.html",
                    teacher=teacher,
                    students=students,
                    alert_count=alert_count,
                    perm_count=perm_count,
                    active_tab="create_quiz",
                )

            valid_questions = []
            for idx, qt in enumerate(q_texts):
                qt = qt.strip()
                oa = opt_as[idx].strip() if idx < len(opt_as) else ""
                ob = opt_bs[idx].strip() if idx < len(opt_bs) else ""
                oc = opt_cs[idx].strip() if idx < len(opt_cs) else ""
                od = opt_ds[idx].strip() if idx < len(opt_ds) else ""
                corr = corrects[idx].strip().upper() if idx < len(corrects) else "A"
                if corr not in ("A", "B", "C", "D"):
                    corr = "A"
                if qt and oa and ob and oc and od:
                    valid_questions.append((qt, oa, ob, oc, od, corr, max(1, marks_per_question)))

            if not valid_questions:
                conn.close()
                flash("Please add at least one complete multiple-choice question with all 4 options.", "danger")
                return render_template(
                    "university_create_quiz.html",
                    teacher=teacher,
                    students=students,
                    alert_count=alert_count,
                    perm_count=perm_count,
                    active_tab="create_quiz",
                )

            access_mode = normalize_access_mode(assignment_mode)
            open_to_all = 0 if access_mode == "assigned" else 1
            ts = now_str()
            cur = conn.execute(
                """
                INSERT INTO quizzes (
                    university_id, teacher_id, student_creator_id, quiz_name,
                    subject, password_hash, marks_per_question, is_practice, open_to_all, access_mode, status, created_at
                )
                VALUES (?, ?, NULL, ?, ?, ?, ?, 0, ?, ?, 'active', ?)
                """,
                (
                    university_id,
                    teacher_id,
                    quiz_name,
                    subject,
                    generate_password_hash(quiz_password),
                    max(1, marks_per_question),
                    open_to_all,
                    access_mode,
                    ts,
                ),
            )
            quiz_id = cur.lastrowid

            for order_idx, q in enumerate(valid_questions, start=1):
                conn.execute(
                    """
                    INSERT INTO questions (
                        target_type, target_id, question_text, option_a, option_b,
                        option_c, option_d, correct_option, marks, question_order
                    )
                    VALUES ('quiz', ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (quiz_id, *q, order_idx),
                )

            if open_to_all == 0:
                for sid_str in assigned_ids:
                    if sid_str.isdigit():
                        sid = int(sid_str)
                        if conn.execute(
                            "SELECT id FROM students WHERE id = ? AND university_id = ?",
                            (sid, university_id),
                        ).fetchone():
                            conn.execute(
                                "INSERT OR IGNORE INTO quiz_assignments (quiz_id, student_id, assigned_at) VALUES (?, ?, ?)",
                                (quiz_id, sid, ts),
                            )

            conn.commit()
            uploaded_count = save_assessment_uploaded_photos(
                conn, request.files.getlist("authorized_photos"), university_id, teacher_id, "quiz", quiz_id
            )
            conn.close()
            photo_note = f" and {uploaded_count} authorized photo(s)" if uploaded_count else ""
            flash(f"Quiz '{quiz_name}' created successfully with {len(valid_questions)} question(s){photo_note}!", "success")
            return redirect(url_for("university_manage"))

        conn.close()
        return render_template(
            "university_create_quiz.html",
            teacher=teacher,
            students=students,
            alert_count=alert_count,
            perm_count=perm_count,
            active_tab="create_quiz",
        )

    @app.route("/university/manage")
    @university_required
    def university_manage():
        university_id = session["university_id"]
        conn = db()
        teacher = get_current_teacher(conn)
        exams = conn.execute(
            """
            SELECT e.*,
                   (SELECT COUNT(*) FROM exam_assignments ea WHERE ea.exam_id = e.id) AS assigned_count,
                   (SELECT COUNT(*) FROM exam_attempts att WHERE att.exam_id = e.id) AS attempt_count
            FROM exams e
            WHERE e.university_id = ?
            ORDER BY e.id DESC
            """,
            (university_id,),
        ).fetchall()

        quizzes = conn.execute(
            """
            SELECT q.*,
                   (SELECT COUNT(*) FROM quiz_assignments qa WHERE qa.quiz_id = q.id) AS assigned_count,
                   (SELECT COUNT(*) FROM quiz_attempts att WHERE att.quiz_id = q.id) AS attempt_count
            FROM quizzes q
            WHERE q.university_id = ? AND q.is_practice = 0
            ORDER BY q.id DESC
            """,
            (university_id,),
        ).fetchall()

        results = conn.execute(
            """
            SELECT r.*, s.full_name AS student_name, s.roll_number, s.identity_number
            FROM results r
            JOIN students s ON s.id = r.student_id
            WHERE (r.target_type = 'exam' AND r.target_id IN (SELECT id FROM exams WHERE university_id = ?))
               OR (r.target_type = 'quiz' AND r.target_id IN (SELECT id FROM quizzes WHERE university_id = ?))
            ORDER BY r.id DESC
            """,
            (university_id, university_id),
        ).fetchall()

        alert_count, perm_count = get_university_badge_counts(conn, university_id)
        conn.close()
        return render_template(
            "university_manage.html",
            teacher=teacher,
            exams=exams,
            quizzes=quizzes,
            results=results,
            alert_count=alert_count,
            perm_count=perm_count,
            active_tab="manage",
        )

    @app.route("/university/results")
    @university_required
    def university_results():
        university_id = session["university_id"]
        selected_filter = request.args.get("assessment", "").strip()
        conn = db()
        teacher = get_current_teacher(conn)
        uni_name = teacher["university_name"] if teacher else ""

        exams = conn.execute(
            "SELECT id, exam_name AS title, subject, total_marks, open_to_all, exam_date FROM exams WHERE university_id = ? ORDER BY id DESC",
            (university_id,),
        ).fetchall()
        quizzes = conn.execute(
            "SELECT id, quiz_name AS title, subject, marks_per_question, open_to_all FROM quizzes WHERE university_id = ? AND is_practice = 0 ORDER BY id DESC",
            (university_id,),
        ).fetchall()

        assessments = []
        for ex in exams:
            assessments.append({"key": f"exam:{ex['id']}", "type": "exam", "id": ex["id"], "title": ex["title"], "subject": ex["subject"], "open_to_all": ex["open_to_all"]})
        for qz in quizzes:
            assessments.append({"key": f"quiz:{qz['id']}", "type": "quiz", "id": qz["id"], "title": qz["title"], "subject": qz["subject"], "open_to_all": qz["open_to_all"]})

        filtered_assessments = [a for a in assessments if not selected_filter or a["key"] == selected_filter]

        given_rows = []
        not_given_rows = []

        for ass in filtered_assessments:
            if ass["open_to_all"]:
                eligible_students = conn.execute(
                    """
                    SELECT s.id, s.full_name, s.roll_number, s.identity_number, sp.profile_photo_path
                    FROM students s
                    LEFT JOIN student_profiles sp ON sp.student_id = s.id
                    WHERE s.university_id = ?
                       OR (s.university_id IS NULL AND LOWER(TRIM(s.university_name)) = LOWER(TRIM(?)))
                    ORDER BY s.full_name ASC
                    """,
                    (university_id, uni_name),
                ).fetchall()
            else:
                if ass["type"] == "exam":
                    eligible_students = conn.execute(
                        """
                        SELECT s.id, s.full_name, s.roll_number, s.identity_number, sp.profile_photo_path
                        FROM exam_assignments ea
                        JOIN students s ON s.id = ea.student_id
                        LEFT JOIN student_profiles sp ON sp.student_id = s.id
                        WHERE ea.exam_id = ?
                        ORDER BY s.full_name ASC
                        """,
                        (ass["id"],),
                    ).fetchall()
                else:
                    eligible_students = conn.execute(
                        """
                        SELECT s.id, s.full_name, s.roll_number, s.identity_number, sp.profile_photo_path
                        FROM quiz_assignments qa
                        JOIN students s ON s.id = qa.student_id
                        LEFT JOIN student_profiles sp ON sp.student_id = s.id
                        WHERE qa.quiz_id = ?
                        ORDER BY s.full_name ASC
                        """,
                        (ass["id"],),
                    ).fetchall()

            results_map = {}
            res_list = conn.execute(
                """
                SELECT * FROM results
                WHERE target_type = ? AND target_id = ?
                ORDER BY id DESC
                """,
                (ass["type"], ass["id"]),
            ).fetchall()
            for r in res_list:
                if r["student_id"] not in results_map:
                    results_map[r["student_id"]] = r

            for stu in eligible_students:
                res = results_map.get(stu["id"])
                entry = {
                    "student_id": stu["id"],
                    "student_name": stu["full_name"],
                    "roll_number": stu["roll_number"],
                    "identity_number": stu["identity_number"],
                    "has_photo": bool(stu["profile_photo_path"]),
                    "assessment_title": ass["title"],
                    "assessment_type": ass["type"],
                    "subject": ass["subject"],
                }
                if res:
                    entry.update({
                        "result_id": res["id"],
                        "marks_obtained": res["marks_obtained"],
                        "total_marks": res["total_marks"],
                        "percentage": res["percentage"],
                        "completed_at": res["completed_at"],
                    })
                    given_rows.append(entry)
                else:
                    not_given_rows.append(entry)

        alert_count, perm_count = get_university_badge_counts(conn, university_id)
        conn.close()
        return render_template(
            "university_results.html",
            teacher=teacher,
            assessments=assessments,
            selected_filter=selected_filter,
            given_rows=given_rows,
            not_given_rows=not_given_rows,
            alert_count=alert_count,
            perm_count=perm_count,
            active_tab="results",
        )

    @app.route("/university/alerts")
    @university_required
    def university_alerts():
        university_id = session["university_id"]
        conn = db()
        teacher = get_current_teacher(conn)
        notifications_list = conn.execute(
            """
            SELECT n.*, s.full_name AS student_name, s.roll_number, s.identity_number,
                   s.branch, s.university_name
            FROM notifications n
            JOIN students s ON s.id = n.student_id
            WHERE n.university_id = ?
            ORDER BY n.updated_at DESC, n.id DESC
            """,
            (university_id,),
        ).fetchall()
        alert_count, perm_count = get_university_badge_counts(conn, university_id)
        conn.close()
        return render_template(
            "university_alerts.html",
            teacher=teacher,
            notifications=notifications_list,
            alert_count=alert_count,
            perm_count=perm_count,
            active_tab="alerts",
        )

    @app.route("/university/permissions")
    @university_required
    def university_permissions():
        university_id = session["university_id"]
        conn = db()
        teacher = get_current_teacher(conn)
        permission_requests = conn.execute(
            """
            SELECT pr.*, s.full_name AS student_name, s.roll_number, s.identity_number,
                   t.full_name AS decided_by_name
            FROM permission_requests pr
            JOIN students s ON s.id = pr.student_id
            LEFT JOIN teachers t ON t.id = pr.decided_by_teacher_id
            WHERE pr.university_id = ?
            ORDER BY pr.id DESC
            """,
            (university_id,),
        ).fetchall()
        alert_count, perm_count = get_university_badge_counts(conn, university_id)
        conn.close()
        return render_template(
            "university_permissions.html",
            teacher=teacher,
            permission_requests=permission_requests,
            alert_count=alert_count,
            perm_count=perm_count,
            active_tab="permissions",
        )

    @app.route("/university/<target_type>/<int:target_id>/edit", methods=["GET", "POST"])
    @university_required
    def university_edit_assessment(target_type, target_id):
        if target_type not in ("exam", "quiz"):
            abort(404)
        university_id = session["university_id"]
        conn = db()
        item = get_target_item(conn, target_type, target_id)
        if not item or item["university_id"] != university_id:
            conn.close()
            abort(403)

        if target_type == "exam":
            att_count = conn.execute(
                "SELECT COUNT(*) AS cnt FROM exam_attempts WHERE exam_id = ?", (target_id,)
            ).fetchone()["cnt"]
        else:
            att_count = conn.execute(
                "SELECT COUNT(*) AS cnt FROM quiz_attempts WHERE quiz_id = ?", (target_id,)
            ).fetchone()["cnt"]

        if att_count > 0:
            conn.close()
            flash("Cannot edit an exam or quiz after students have attempted it.", "warning")
            return redirect(url_for("university_manage"))

        if request.method == "POST":
            status = request.form.get("status", "active").strip()
            if status not in ("active", "closed", "scheduled"):
                status = "active"
            default_mode = item["access_mode"] if "access_mode" in item.keys() and item["access_mode"] else ("all" if item["open_to_all"] else "assigned")
            assignment_mode = request.form.get("assignment_mode", default_mode)
            access_mode = normalize_access_mode(assignment_mode)
            assigned_ids = request.form.getlist("assigned_students")
            open_to_all = 0 if access_mode == "assigned" else 1
            new_password = request.form.get("new_password", "").strip()

            if target_type == "exam":
                exam_name = request.form.get("exam_name", "").strip()
                subject = request.form.get("subject", "").strip()
                description = request.form.get("description", "").strip()
                exam_date = request.form.get("exam_date", "").strip()
                duration_minutes = request.form.get("duration_minutes", type=int) or item["duration_minutes"]
                total_marks = request.form.get("total_marks", type=int) or item["total_marks"]

                if new_password:
                    conn.execute(
                        """
                        UPDATE exams
                        SET exam_name=?, subject=?, description=?, exam_date=?,
                            duration_minutes=?, total_marks=?, open_to_all=?, access_mode=?,
                            verification_version = COALESCE(verification_version, 1) + 1,
                            status=?, password_hash=?
                        WHERE id=?
                        """,
                        (
                            exam_name,
                            subject,
                            description,
                            exam_date,
                            duration_minutes,
                            total_marks,
                            open_to_all,
                            access_mode,
                            status,
                            generate_password_hash(new_password),
                            target_id,
                        ),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE exams
                        SET exam_name=?, subject=?, description=?, exam_date=?,
                            duration_minutes=?, total_marks=?, open_to_all=?, access_mode=?,
                            verification_version = COALESCE(verification_version, 1) + 1,
                            status=?
                        WHERE id=?
                        """,
                        (exam_name, subject, description, exam_date, duration_minutes, total_marks, open_to_all, access_mode, status, target_id),
                    )
                conn.execute("DELETE FROM exam_assignments WHERE exam_id = ?", (target_id,))
                if open_to_all == 0:
                    for sid_str in assigned_ids:
                        if sid_str.isdigit():
                            sid = int(sid_str)
                            if conn.execute(
                                "SELECT id FROM students WHERE id = ? AND university_id = ?",
                                (sid, university_id),
                            ).fetchone():
                                conn.execute(
                                    "INSERT OR IGNORE INTO exam_assignments (exam_id, student_id, assigned_at) VALUES (?, ?, ?)",
                                    (target_id, sid, now_str()),
                                )
            else:
                quiz_name = request.form.get("quiz_name", "").strip()
                subject = request.form.get("subject", "").strip()
                marks_per_q = request.form.get("marks_per_question", type=int) or item["marks_per_question"]
                if new_password:
                    conn.execute(
                        """
                        UPDATE quizzes
                        SET quiz_name=?, subject=?, marks_per_question=?, open_to_all=?, access_mode=?,
                            verification_version = COALESCE(verification_version, 1) + 1,
                            status=?, password_hash=?
                        WHERE id=?
                        """,
                        (quiz_name, subject, marks_per_q, open_to_all, access_mode, status, generate_password_hash(new_password), target_id),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE quizzes
                        SET quiz_name=?, subject=?, marks_per_question=?, open_to_all=?, access_mode=?,
                            verification_version = COALESCE(verification_version, 1) + 1,
                            status=?
                        WHERE id=?
                        """,
                        (quiz_name, subject, marks_per_q, open_to_all, access_mode, status, target_id),
                    )
                conn.execute("DELETE FROM quiz_assignments WHERE quiz_id = ?", (target_id,))
                if open_to_all == 0:
                    for sid_str in assigned_ids:
                        if sid_str.isdigit():
                            sid = int(sid_str)
                            if conn.execute(
                                "SELECT id FROM students WHERE id = ? AND university_id = ?",
                                (sid, university_id),
                            ).fetchone():
                                conn.execute(
                                    "INSERT OR IGNORE INTO quiz_assignments (quiz_id, student_id, assigned_at) VALUES (?, ?, ?)",
                                    (target_id, sid, now_str()),
                                )

            # Delete any existing assessment-specific authorized photos unchecked/marked for removal
            delete_photo_ids = [int(pid) for pid in request.form.getlist("delete_photo_ids") if pid.isdigit()]
            if delete_photo_ids:
                for pid in delete_photo_ids:
                    ref = conn.execute(
                        "SELECT id, image_path FROM face_references WHERE id = ? AND university_id = ? AND target_type = ? AND target_id = ?",
                        (pid, university_id, target_type, target_id),
                    ).fetchone()
                    if ref:
                        abs_path = os.path.join(BASE_DIR, ref["image_path"])
                        if os.path.exists(abs_path):
                            os.remove(abs_path)
                        conn.execute("DELETE FROM face_references WHERE id = ?", (pid,))
                train_lbph_model(conn)

            conn.commit()
            uploaded_count = save_assessment_uploaded_photos(
                conn, request.files.getlist("authorized_photos"), university_id, session["teacher_id"], target_type, target_id
            )
            conn.close()
            photo_note = f" Added {uploaded_count} authorized photo(s)." if uploaded_count else ""
            flash(f"{target_type.capitalize()} updated successfully.{photo_note}", "success")
            return redirect(url_for("university_manage"))

        students = conn.execute(
            "SELECT * FROM students WHERE university_id = ? ORDER BY full_name ASC",
            (university_id,),
        ).fetchall()
        if target_type == "exam":
            assigned_rows = conn.execute(
                "SELECT student_id FROM exam_assignments WHERE exam_id = ?", (target_id,)
            ).fetchall()
        else:
            assigned_rows = conn.execute(
                "SELECT student_id FROM quiz_assignments WHERE quiz_id = ?", (target_id,)
            ).fetchall()
        assigned_set = {r["student_id"] for r in assigned_rows}
        exam_photos = conn.execute(
            """
            SELECT id, photo_label, created_at
            FROM face_references
            WHERE university_id = ? AND source = 'teacher_upload' AND target_type = ? AND target_id = ?
            ORDER BY id DESC
            """,
            (university_id, target_type, target_id),
        ).fetchall()
        current_mode = item["access_mode"] if "access_mode" in item.keys() and item["access_mode"] else ("all" if item["open_to_all"] else "assigned")
        alert_count, perm_count = get_university_badge_counts(conn, university_id)
        conn.close()

        return render_template(
            "edit_assessment.html",
            target_type=target_type,
            item=item,
            students=students,
            assigned_set=assigned_set,
            exam_photos=exam_photos,
            current_mode=current_mode,
            alert_count=alert_count,
            perm_count=perm_count,
            active_tab="manage",
        )

    @app.route("/university/<target_type>/<int:target_id>/delete", methods=["POST"])
    @university_required
    def university_delete_assessment(target_type, target_id):
        if target_type not in ("exam", "quiz"):
            abort(404)
        university_id = session["university_id"]
        conn = db()
        item = get_target_item(conn, target_type, target_id)
        if not item or item["university_id"] != university_id:
            conn.close()
            abort(403)

        if target_type == "exam":
            att_count = conn.execute(
                "SELECT COUNT(*) AS cnt FROM exam_attempts WHERE exam_id = ?", (target_id,)
            ).fetchone()["cnt"]
        else:
            att_count = conn.execute(
                "SELECT COUNT(*) AS cnt FROM quiz_attempts WHERE quiz_id = ?", (target_id,)
            ).fetchone()["cnt"]

        if att_count > 0:
            conn.close()
            flash("Cannot delete an exam or quiz after students have already attempted it.", "warning")
            return redirect(url_for("university_manage"))

        conn.execute(
            "DELETE FROM questions WHERE target_type = ? AND target_id = ?",
            (target_type, target_id),
        )
        if target_type == "exam":
            conn.execute("DELETE FROM exams WHERE id = ?", (target_id,))
        else:
            conn.execute("DELETE FROM quizzes WHERE id = ?", (target_id,))
        conn.commit()
        conn.close()
        flash(f"{target_type.capitalize()} deleted successfully.", "info")
        return redirect(url_for("university_manage"))

    # -------------------- Teacher Notifications & Permissions --------------------

    @app.route("/api/university/notifications")
    @university_required
    def api_university_notifications():
        university_id = session["university_id"]
        conn = db()
        notifs = conn.execute(
            """
            SELECT n.*, s.full_name AS student_name, s.roll_number, s.identity_number,
                   s.branch, s.university_name
            FROM notifications n
            JOIN students s ON s.id = n.student_id
            WHERE n.university_id = ?
            ORDER BY n.updated_at DESC, n.id DESC
            """,
            (university_id,),
        ).fetchall()

        perms = conn.execute(
            """
            SELECT pr.*, s.full_name AS student_name, s.roll_number, s.identity_number,
                   t.full_name AS decided_by_name
            FROM permission_requests pr
            JOIN students s ON s.id = pr.student_id
            LEFT JOIN teachers t ON t.id = pr.decided_by_teacher_id
            WHERE pr.university_id = ?
            ORDER BY pr.id DESC
            """,
            (university_id,),
        ).fetchall()
        conn.close()

        return jsonify(
            {
                "notifications": [dict(r) for r in notifs],
                "permission_requests": [dict(r) for r in perms],
            }
        )

    @app.route("/university/notifications/<int:notif_id>/status", methods=["POST"])
    @university_required
    def update_notification_status(notif_id):
        university_id = session["university_id"]
        new_status = request.form.get("status", "Viewed").strip()
        if new_status not in ("Viewed", "Resolved"):
            new_status = "Viewed"

        conn = db()
        notif = conn.execute(
            "SELECT * FROM notifications WHERE id = ? AND university_id = ?",
            (notif_id, university_id),
        ).fetchone()
        if not notif:
            conn.close()
            abort(403)

        conn.execute(
            "UPDATE notifications SET status = ?, updated_at = ? WHERE id = ?",
            (new_status, now_str(), notif_id),
        )
        conn.commit()
        conn.close()
        flash(f"Notification #{notif_id} marked as {new_status}.", "info")
        return redirect(url_for("university_alerts"))

    @app.route("/university/permissions/<int:req_id>/decide", methods=["POST"])
    @university_required
    def teacher_decide_permission(req_id):
        university_id = session["university_id"]
        teacher_id = session["teacher_id"]
        decision = request.form.get("decision", "").strip().lower()
        if decision not in ("grant", "deny"):
            flash("Invalid permission decision.", "danger")
            return redirect(url_for("university_permissions"))

        conn = db()
        result_status = decide_permission_request(
            conn, req_id, university_id, teacher_id, decision
        )
        conn.close()
        if not result_status:
            abort(403)

        flash(f"Permission decision saved: {result_status}.", "success" if decision == "grant" else "warning")
        return redirect(url_for("university_permissions"))

    # -------------------- Exam Entry & Biometric Verification --------------------

    @app.route("/exam-entry", methods=["GET", "POST"])
    @app.route("/exam-entry/<target_type>/<int:target_id>", methods=["GET", "POST"])
    @student_required
    def exam_entry(target_type=None, target_id=None):
        student_id = session["student_id"]
        prefill_name = ""
        prefill_type = target_type if target_type in ("exam", "quiz") else "exam"

        conn = db()
        if target_type in ("exam", "quiz") and target_id:
            item = get_target_item(conn, target_type, target_id)
            if item:
                prefill_name = item["exam_name"] if target_type == "exam" else item["quiz_name"]

        if request.method == "POST":
            chosen_type = request.form.get("target_type", "exam").strip()
            entered_name = request.form.get("target_name", "").strip()
            entered_password = request.form.get("target_password", "")

            if chosen_type not in ("exam", "quiz") or not entered_name or not entered_password:
                conn.close()
                flash("Please select exam/quiz type and enter both the name and password.", "danger")
                return render_template("exam_entry.html", prefill_name=entered_name, prefill_type=chosen_type)

            if chosen_type == "exam":
                candidates = conn.execute(
                    "SELECT * FROM exams WHERE LOWER(TRIM(exam_name)) = LOWER(TRIM(?)) ORDER BY id DESC",
                    (entered_name,),
                ).fetchall()
            else:
                candidates = conn.execute(
                    "SELECT * FROM quizzes WHERE is_practice = 0 AND LOWER(TRIM(quiz_name)) = LOWER(TRIM(?)) ORDER BY id DESC",
                    (entered_name,),
                ).fetchall()

            if not candidates:
                conn.close()
                flash(f"No {chosen_type} found with the name '{entered_name}'.", "danger")
                return render_template("exam_entry.html", prefill_name=entered_name, prefill_type=chosen_type)

            matched_item = None
            for cand in candidates:
                if cand["password_hash"] and check_password_hash(cand["password_hash"], entered_password):
                    if is_student_assigned(conn, student_id, chosen_type, cand["id"]):
                        matched_item = cand
                        break
                    if matched_item is None:
                        matched_item = cand

            if not matched_item:
                conn.close()
                flash("Incorrect exam or quiz password.", "danger")
                return render_template("exam_entry.html", prefill_name=entered_name, prefill_type=chosen_type)

            if not is_student_assigned(conn, student_id, chosen_type, matched_item["id"]):
                conn.close()
                flash("You are not assigned to this exam or quiz.", "danger")
                return render_template("exam_entry.html", prefill_name=entered_name, prefill_type=chosen_type)

            if matched_item["status"] != "active":
                conn.close()
                flash(f"This {chosen_type} is currently '{matched_item['status']}' and not available.", "warning")
                return render_template("exam_entry.html", prefill_name=entered_name, prefill_type=chosen_type)

            if chosen_type == "exam" and matched_item["exam_date"] > date.today().isoformat():
                conn.close()
                flash(
                    f"This exam is scheduled for {matched_item['exam_date']} and is not open yet.",
                    "warning",
                )
                return render_template("exam_entry.html", prefill_name=entered_name, prefill_type=chosen_type)

            if has_completed_target(conn, student_id, chosen_type, matched_item["id"]):
                conn.close()
                flash(f"You have already completed this {chosen_type}. Multiple attempts are not allowed.", "info")
                return redirect(url_for("student_results"))

            conn.close()
            session["authorized_entry"] = {
                "student_id": student_id,
                "target_type": chosen_type,
                "target_id": matched_item["id"],
            }
            return redirect(url_for("verify_identity", target_type=chosen_type, target_id=matched_item["id"]))

        conn.close()
        return render_template("exam_entry.html", prefill_name=prefill_name, prefill_type=prefill_type)

    @app.route("/verify/<target_type>/<int:target_id>")
    @student_required
    def verify_identity(target_type, target_id):
        if target_type not in ("exam", "quiz"):
            abort(404)
        student_id = session["student_id"]
        entry = session.get("authorized_entry")
        if not entry or entry.get("student_id") != student_id or entry.get("target_type") != target_type or entry.get("target_id") != target_id:
            flash("Please enter the exam/quiz name and password before biometric verification.", "warning")
            return redirect(url_for("exam_entry", target_type=target_type, target_id=target_id))

        conn = db()
        item = get_target_item(conn, target_type, target_id)
        if not item or not is_student_assigned(conn, student_id, target_type, target_id):
            conn.close()
            abort(403)
        if has_completed_target(conn, student_id, target_type, target_id):
            conn.close()
            flash("You have already completed this assessment.", "info")
            return redirect(url_for("student_results"))

        student = conn.execute("SELECT * FROM students WHERE id = ?", (student_id,)).fetchone()
        active_perm = get_valid_teacher_permission(conn, student_id, target_type, target_id)
        latest_req = conn.execute(
            """
            SELECT * FROM permission_requests
            WHERE student_id = ? AND target_type = ? AND target_id = ?
            ORDER BY id DESC LIMIT 1
            """,
            (student_id, target_type, target_id),
        ).fetchone()

        if active_perm:
            session["verified_access"] = {
                "student_id": student_id,
                "target_type": target_type,
                "target_id": target_id,
                "method": "teacher_permission",
                "decision_id": active_perm["id"],
            }

        conn.close()

        v_ver = item["verification_version"] if "verification_version" in item.keys() and item["verification_version"] else 1
        lock_key = f"wrong_face_{student_id}_{target_type}_{target_id}_v{v_ver}"
        attempts = session.get(lock_key, 0)
        locked_out = attempts >= MAX_WRONG_FACE_ATTEMPTS

        title = item["exam_name"] if target_type == "exam" else item["quiz_name"]
        return render_template(
            "verify_identity.html",
            target_type=target_type,
            target_id=target_id,
            item=item,
            title=title,
            student=student,
            active_perm=active_perm,
            latest_req=latest_req,
            attempts=attempts,
            max_attempts=MAX_WRONG_FACE_ATTEMPTS,
            locked_out=locked_out,
        )

    @app.route("/api/verify-face/<target_type>/<int:target_id>", methods=["POST"])
    @student_required
    def api_verify_face(target_type, target_id):
        if target_type not in ("exam", "quiz"):
            return jsonify({"verified": False, "message": "Invalid assessment type."}), 400

        student_id = session["student_id"]
        entry = session.get("authorized_entry")
        if not entry or entry.get("student_id") != student_id or entry.get("target_type") != target_type or entry.get("target_id") != target_id:
            return jsonify({"verified": False, "message": "Unauthorized exam entry. Please enter the exam password first."}), 403

        conn = db()
        item = get_target_item(conn, target_type, target_id)
        student = conn.execute("SELECT * FROM students WHERE id = ?", (student_id,)).fetchone()
        if not item or not student or not is_student_assigned(conn, student_id, target_type, target_id):
            conn.close()
            return jsonify({"verified": False, "message": "You are not assigned to this assessment."}), 403

        if has_completed_target(conn, student_id, target_type, target_id):
            conn.close()
            return jsonify({"verified": False, "message": "This assessment is already completed."}), 400

        v_ver = item["verification_version"] if "verification_version" in item.keys() and item["verification_version"] else 1
        lock_key = f"wrong_face_{student_id}_{target_type}_{target_id}_v{v_ver}"
        attempts = session.get(lock_key, 0)
        if attempts >= MAX_WRONG_FACE_ATTEMPTS:
            conn.close()
            return jsonify(
                {
                    "verified": False,
                    "status": "locked",
                    "camera_status": "Verification Failed",
                    "locked": True,
                    "attempts": attempts,
                    "max_attempts": MAX_WRONG_FACE_ATTEMPTS,
                    "message": "Maximum verification retries reached after face mismatch. Exam remains locked and your teacher has been notified.",
                }
            ), 403

        payload = request.get_json(silent=True) or {}
        image_data = payload.get("image_data", "")
        img_bgr = decode_base64_image(image_data)

        access_mode = item["access_mode"] if "access_mode" in item.keys() and item["access_mode"] else ("all" if item["open_to_all"] else "assigned")
        result = verify_student_face(
            student["id"],
            student["face_label"],
            img_bgr,
            conn,
            university_id=item["university_id"],
            target_type=target_type,
            target_id=target_id,
            access_mode=access_mode,
        )

        if result["verified"]:
            session.pop(lock_key, None)
            session["verified_access"] = {
                "student_id": student_id,
                "target_type": target_type,
                "target_id": target_id,
                "method": "face_recognition",
            }
            conn.close()
            return jsonify(
                {
                    "verified": True,
                    "status": "verified",
                    "camera_status": "Camera Working",
                    "message": result["message"],
                    "distance": result["distance"],
                    "redirect_url": url_for("take_assessment", target_type=target_type, target_id=target_id),
                }
            )

        if result["status"] in ("camera_problem", "no_reference"):
            conn.close()
            return jsonify(
                {
                    "verified": False,
                    "status": result["status"],
                    "camera_problem": True,
                    "camera_status": result["camera_status"],
                    "show_permission_button": True,
                    "attempts": attempts,
                    "max_attempts": MAX_WRONG_FACE_ATTEMPTS,
                    "message": result["message"],
                }
            )

        attempts += 1
        session[lock_key] = attempts
        locked = attempts >= MAX_WRONG_FACE_ATTEMPTS
        portal_status = (
            "Locked - Max Verification Attempts Exceeded"
            if locked
            else f"Locked - {MAX_WRONG_FACE_ATTEMPTS - attempts} Retry Remaining"
        )
        title = item["exam_name"] if target_type == "exam" else item["quiz_name"]
        record_wrong_face_notification(
            conn=conn,
            university_id=item["university_id"],
            teacher_id=item["teacher_id"],
            student=student,
            target_type=target_type,
            target_id=target_id,
            target_name=title,
            reason=result.get("reason", "The captured face did not match the registered student."),
            attempt_count=attempts,
            portal_status=portal_status,
        )
        conn.close()

        return jsonify(
            {
                "verified": False,
                "status": "mismatch",
                "camera_problem": False,
                "camera_status": "Verification Failed",
                "locked": locked,
                "attempts": attempts,
                "max_attempts": MAX_WRONG_FACE_ATTEMPTS,
                "distance": result.get("distance"),
                "message": (
                    f"Identity Verification Failed ({attempts}/{MAX_WRONG_FACE_ATTEMPTS}). "
                    + (
                        "Maximum retries reached. Exam locked and teacher notified."
                        if locked
                        else "Captured face did not match the registered student or authorized photos. Please retry."
                    )
                ),
            }
        )

    @app.route("/api/request-permission/<target_type>/<int:target_id>", methods=["POST"])
    @student_required
    def api_request_permission(target_type, target_id):
        if target_type not in ("exam", "quiz"):
            return jsonify({"ok": False, "message": "Invalid assessment type."}), 400

        student_id = session["student_id"]
        entry = session.get("authorized_entry")
        if not entry or entry.get("student_id") != student_id or entry.get("target_type") != target_type or entry.get("target_id") != target_id:
            return jsonify({"ok": False, "message": "Unauthorized exam entry."}), 403

        lock_key = f"wrong_face_{student_id}_{target_type}_{target_id}"
        if session.get(lock_key, 0) >= MAX_WRONG_FACE_ATTEMPTS:
            return jsonify(
                {
                    "ok": False,
                    "message": "Your exam is locked due to repeated face mismatch alerts. Teacher permission is reserved for genuine camera problems.",
                }
            ), 403

        payload = request.get_json(silent=True) or {}
        camera_problem = (payload.get("camera_problem") or "Camera issue preventing verification").strip()

        conn = db()
        item = get_target_item(conn, target_type, target_id)
        student = conn.execute("SELECT * FROM students WHERE id = ?", (student_id,)).fetchone()
        if not item or not student or not is_student_assigned(conn, student_id, target_type, target_id):
            conn.close()
            return jsonify({"ok": False, "message": "Not assigned to this assessment."}), 403

        title = item["exam_name"] if target_type == "exam" else item["quiz_name"]
        req_id, created = create_permission_request(
            conn=conn,
            university_id=item["university_id"],
            teacher_id=item["teacher_id"],
            student=student,
            target_type=target_type,
            target_id=target_id,
            target_name=title,
            camera_problem=camera_problem,
        )
        conn.close()

        return jsonify(
            {
                "ok": True,
                "request_id": req_id,
                "created": created,
                "status": "Pending",
                "message": "Permission Request Sent. Your exam remains locked until your teacher responds.",
            }
        )

    @app.route("/api/student/permission-status/<target_type>/<int:target_id>")
    @student_required
    def api_student_permission_status(target_type, target_id):
        if target_type not in ("exam", "quiz"):
            return jsonify({"status": "Invalid"}), 400
        student_id = session["student_id"]
        entry = session.get("authorized_entry")
        if not entry or entry.get("student_id") != student_id or entry.get("target_type") != target_type or entry.get("target_id") != target_id:
            return jsonify({"status": "Unauthorized"}), 403

        conn = db()
        active_perm = get_valid_teacher_permission(conn, student_id, target_type, target_id)
        latest_req = conn.execute(
            """
            SELECT status, camera_problem, requested_at, decided_at
            FROM permission_requests
            WHERE student_id = ? AND target_type = ? AND target_id = ?
            ORDER BY id DESC LIMIT 1
            """,
            (student_id, target_type, target_id),
        ).fetchone()
        conn.close()

        if active_perm:
            session["verified_access"] = {
                "student_id": student_id,
                "target_type": target_type,
                "target_id": target_id,
                "method": "teacher_permission",
                "decision_id": active_perm["id"],
            }
            return jsonify(
                {
                    "status": "Permission Granted",
                    "can_start": True,
                    "start_url": url_for("take_assessment", target_type=target_type, target_id=target_id),
                    "message": "Teacher granted temporary permission for this attempt. You may start the exam now.",
                }
            )

        if latest_req:
            if latest_req["status"] == "Permission Denied":
                return jsonify(
                    {
                        "status": "Permission Denied",
                        "can_start": False,
                        "message": "Teacher denied the permission request. The exam remains locked unless normal biometric verification succeeds.",
                    }
                )
            if latest_req["status"] == "Pending":
                return jsonify(
                    {
                        "status": "Pending",
                        "can_start": False,
                        "message": "Permission Request Sent. Waiting for teacher approval...",
                    }
                )

        return jsonify({"status": "None", "can_start": False})

    # -------------------- Exam & Quiz Taking + Submission --------------------

    def authorize_assessment_access(conn, student_id, target_type, target_id):
        item = get_target_item(conn, target_type, target_id)
        if not item or item["status"] != "active":
            return None, None, "This assessment is not currently available."
        if not is_student_assigned(conn, student_id, target_type, target_id):
            return None, None, "You are not assigned to this assessment."
        if has_completed_target(conn, student_id, target_type, target_id):
            return None, None, "You have already completed this assessment."

        verified = session.get("verified_access")
        if (
            verified
            and verified.get("student_id") == student_id
            and verified.get("target_type") == target_type
            and verified.get("target_id") == target_id
        ):
            if verified.get("method") == "teacher_permission":
                perm = get_valid_teacher_permission(conn, student_id, target_type, target_id)
                if perm:
                    return item, ("teacher_permission", perm["id"]), None
            else:
                return item, ("face_recognition", None), None

        perm = get_valid_teacher_permission(conn, student_id, target_type, target_id)
        entry = session.get("authorized_entry")
        if (
            perm
            and entry
            and entry.get("student_id") == student_id
            and entry.get("target_type") == target_type
            and entry.get("target_id") == target_id
        ):
            return item, ("teacher_permission", perm["id"]), None

        return None, None, "Identity verification or teacher permission is required before opening this exam."

    @app.route("/take/<target_type>/<int:target_id>")
    @student_required
    def take_assessment(target_type, target_id):
        if target_type not in ("exam", "quiz"):
            abort(404)
        student_id = session["student_id"]
        conn = db()
        item, auth_info, err_msg = authorize_assessment_access(conn, student_id, target_type, target_id)
        if err_msg:
            conn.close()
            flash(err_msg, "danger")
            return redirect(url_for("exam_entry", target_type=target_type, target_id=target_id))

        student = conn.execute("SELECT * FROM students WHERE id = ?", (student_id,)).fetchone()
        questions = conn.execute(
            "SELECT * FROM questions WHERE target_type = ? AND target_id = ? ORDER BY question_order ASC",
            (target_type, target_id),
        ).fetchall()
        conn.close()

        title = item["exam_name"] if target_type == "exam" else item["quiz_name"]
        duration_minutes = item["duration_minutes"] if target_type == "exam" else max(10, len(questions) * 2)

        return render_template(
            "exam_page.html",
            target_type=target_type,
            target=item,
            title=title,
            duration_minutes=duration_minutes,
            student=student,
            questions=questions,
            is_practice=False,
            submit_url=url_for("submit_assessment", target_type=target_type, target_id=target_id),
        )

    @app.route("/take/<target_type>/<int:target_id>/submit", methods=["POST"])
    @student_required
    def submit_assessment(target_type, target_id):
        if target_type not in ("exam", "quiz"):
            abort(404)
        student_id = session["student_id"]
        conn = db()
        item, auth_info, err_msg = authorize_assessment_access(conn, student_id, target_type, target_id)
        if err_msg:
            conn.close()
            flash(err_msg, "danger")
            return redirect(url_for("student_dashboard"))

        verification_method, perm_decision_id = auth_info
        questions = conn.execute(
            "SELECT * FROM questions WHERE target_type = ? AND target_id = ? ORDER BY question_order ASC",
            (target_type, target_id),
        ).fetchall()

        correct_count = 0
        wrong_count = 0
        marks_obtained = 0
        question_total_marks = sum(q["marks"] for q in questions)
        total_marks = item["total_marks"] if target_type == "exam" and item["total_marks"] > 0 else question_total_marks
        answers = {}

        for q in questions:
            ans = request.form.get(f"question_{q['id']}", "").strip().upper()
            answers[str(q["id"])] = ans
            if ans == q["correct_option"]:
                correct_count += 1
                marks_obtained += q["marks"]
            else:
                wrong_count += 1

        if total_marks > 0 and marks_obtained > total_marks:
            marks_obtained = total_marks

        percentage = round((marks_obtained / total_marks) * 100, 2) if total_marks > 0 else 0.0
        ts = now_str()
        title = item["exam_name"] if target_type == "exam" else item["quiz_name"]

        if target_type == "exam":
            conn.execute(
                """
                INSERT INTO exam_attempts (exam_id, student_id, verification_method, started_at, submitted_at, status, answers_json)
                VALUES (?, ?, ?, ?, ?, 'completed', ?)
                """,
                (target_id, student_id, verification_method, ts, ts, json.dumps(answers)),
            )
        else:
            conn.execute(
                """
                INSERT INTO quiz_attempts (quiz_id, student_id, verification_method, started_at, submitted_at, status, answers_json)
                VALUES (?, ?, ?, ?, ?, 'completed', ?)
                """,
                (target_id, student_id, verification_method, ts, ts, json.dumps(answers)),
            )

        cur = conn.execute(
            """
            INSERT INTO results (
                student_id, target_type, target_id, title, subject,
                marks_obtained, total_marks, percentage,
                correct_answers, wrong_answers, completion_status, completed_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Completed', ?)
            """,
            (
                student_id,
                target_type,
                target_id,
                title,
                item["subject"],
                marks_obtained,
                total_marks,
                percentage,
                correct_count,
                wrong_count,
                ts,
            ),
        )
        result_id = cur.lastrowid
        conn.commit()

        if verification_method == "teacher_permission" and perm_decision_id:
            consume_teacher_permission(conn, perm_decision_id)

        conn.close()
        session.pop("verified_access", None)
        session.pop("authorized_entry", None)

        return redirect(url_for("view_result", result_id=result_id))

    @app.route("/result/<int:result_id>")
    def view_result(result_id):
        conn = db()
        result = conn.execute(
            """
            SELECT r.*, s.full_name AS student_name, s.roll_number, s.identity_number, s.university_id
            FROM results r
            JOIN students s ON s.id = r.student_id
            WHERE r.id = ?
            """,
            (result_id,),
        ).fetchone()
        conn.close()

        if not result:
            abort(404)

        is_student_owner = session.get("student_id") == result["student_id"]
        is_uni_owner = (
            session.get("university_id") is not None
            and result["university_id"] == session.get("university_id")
        )
        if not (is_student_owner or is_uni_owner):
            abort(403)

        if request.args.get("from") == "university" and is_uni_owner:
            dashboard_url = url_for("university_manage")
        elif is_student_owner:
            dashboard_url = url_for("student_results")
        else:
            dashboard_url = url_for("university_manage")
        return render_template("result.html", result=result, dashboard_url=dashboard_url)

    return app


app = create_app()

if __name__ == "__main__":
    app.run(debug=True, use_reloader=False, host="127.0.0.1", port=5000)
