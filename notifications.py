"""
notifications.py - Notification and teacher permission helpers for ExamShield India.
Handles wrong-face verification alerts and camera-problem permission workflows.
"""

import secrets
from datetime import datetime, timedelta
from database import now_str


def record_wrong_face_notification(
    conn,
    university_id,
    teacher_id,
    student,
    target_type,
    target_id,
    target_name,
    reason,
    attempt_count,
    portal_status,
):
    """
    Create or update a wrong-face notification for the teacher dashboard.
    Avoids flooding the dashboard with duplicate cards for consecutive retries
    in the same unresolved failed-attempt sequence, while updating attempt_count.
    """
    ts = now_str()
    label_type = "Exam" if target_type == "exam" else "Quiz"
    message = (
        f"Identity verification failed for {student['full_name']}, "
        f"Roll Number {student['roll_number']}, during the {target_name} ({label_type}). "
        f"{reason}"
    )

    existing = conn.execute(
        """
        SELECT id, attempt_count FROM notifications
        WHERE university_id = ?
          AND student_id = ?
          AND target_type = ?
          AND target_id = ?
          AND notification_type = 'wrong_face'
          AND status IN ('New', 'Viewed')
        ORDER BY id DESC
        LIMIT 1
        """,
        (university_id, student["id"], target_type, target_id),
    ).fetchone()

    if existing:
        conn.execute(
            """
            UPDATE notifications
            SET message = ?,
                reason = ?,
                attempt_count = ?,
                portal_status = ?,
                status = 'New',
                updated_at = ?
            WHERE id = ?
            """,
            (message, reason, attempt_count, portal_status, ts, existing["id"]),
        )
        conn.commit()
        return existing["id"]

    cur = conn.execute(
        """
        INSERT INTO notifications (
            university_id, teacher_id, student_id, target_type, target_id,
            target_name, notification_type, message, reason, attempt_count,
            portal_status, status, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, 'wrong_face', ?, ?, ?, ?, 'New', ?, ?)
        """,
        (
            university_id,
            teacher_id,
            student["id"],
            target_type,
            target_id,
            target_name,
            message,
            reason,
            attempt_count,
            portal_status,
            ts,
            ts,
        ),
    )
    conn.commit()
    return cur.lastrowid


def create_permission_request(
    conn,
    university_id,
    teacher_id,
    student,
    target_type,
    target_id,
    target_name,
    camera_problem,
):
    """
    Create a teacher permission request for a genuine camera problem
    and send a corresponding notification to the university dashboard.
    Avoids duplicate pending requests for the same student and exam/quiz.
    """
    ts = now_str()
    existing_req = conn.execute(
        """
        SELECT id FROM permission_requests
        WHERE student_id = ? AND target_type = ? AND target_id = ? AND status = 'Pending'
        ORDER BY id DESC LIMIT 1
        """,
        (student["id"], target_type, target_id),
    ).fetchone()

    if existing_req:
        conn.execute(
            "UPDATE permission_requests SET camera_problem = ?, requested_at = ? WHERE id = ?",
            (camera_problem, ts, existing_req["id"]),
        )
        conn.commit()
        return existing_req["id"], False

    cur = conn.execute(
        """
        INSERT INTO permission_requests (
            university_id, student_id, target_type, target_id, target_name,
            camera_problem, status, requested_at
        )
        VALUES (?, ?, ?, ?, ?, ?, 'Pending', ?)
        """,
        (university_id, student["id"], target_type, target_id, target_name, camera_problem, ts),
    )
    req_id = cur.lastrowid

    label_type = "Exam" if target_type == "exam" else "Quiz"
    message = (
        f"Permission requested by {student['full_name']} (Roll Number {student['roll_number']}) "
        f"for {target_name} ({label_type}) due to camera issue: {camera_problem}."
    )
    conn.execute(
        """
        INSERT INTO notifications (
            university_id, teacher_id, student_id, target_type, target_id,
            target_name, notification_type, message, reason, attempt_count,
            portal_status, status, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, 'permission_request', ?, ?, 1, 'Locked - Awaiting Teacher Permission', 'New', ?, ?)
        """,
        (
            university_id,
            teacher_id,
            student["id"],
            target_type,
            target_id,
            target_name,
            message,
            f"Camera Problem: {camera_problem}",
            ts,
            ts,
        ),
    )
    conn.commit()
    return req_id, True


def decide_permission_request(
    conn,
    permission_request_id,
    university_id,
    teacher_id,
    decision,
    expiry_minutes=90,
):
    """
    Record a teacher's Grant Permission or Deny Permission decision.
    Generates a single-attempt, exam-specific, student-specific token when granted.
    """
    req = conn.execute(
        "SELECT * FROM permission_requests WHERE id = ? AND university_id = ?",
        (permission_request_id, university_id),
    ).fetchone()
    if not req:
        return None

    ts = now_str()
    if decision == "grant":
        status_label = "Permission Granted"
        token = secrets.token_urlsafe(24)
        expires_at = (datetime.now() + timedelta(minutes=expiry_minutes)).strftime("%Y-%m-%d %H:%M:%S")
        portal_status = "Permission Granted - Single Attempt Unlocked"
    else:
        status_label = "Permission Denied"
        token = None
        expires_at = None
        portal_status = "Locked - Permission Denied"

    conn.execute(
        """
        UPDATE permission_requests
        SET status = ?, decided_at = ?, decided_by_teacher_id = ?
        WHERE id = ?
        """,
        (status_label, ts, teacher_id, req["id"]),
    )

    conn.execute(
        """
        INSERT INTO teacher_permission_decisions (
            permission_request_id, university_id, teacher_id, student_id,
            target_type, target_id, decision, permission_token, expires_at,
            consumed, decided_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
        """,
        (
            req["id"],
            university_id,
            teacher_id,
            req["student_id"],
            req["target_type"],
            req["target_id"],
            status_label,
            token,
            expires_at,
            ts,
        ),
    )

    conn.execute(
        """
        UPDATE notifications
        SET status = ?, portal_status = ?, updated_at = ?
        WHERE university_id = ?
          AND student_id = ?
          AND target_type = ?
          AND target_id = ?
          AND notification_type = 'permission_request'
          AND status IN ('New', 'Viewed')
        """,
        (
            status_label,
            portal_status,
            ts,
            university_id,
            req["student_id"],
            req["target_type"],
            req["target_id"],
        ),
    )
    conn.commit()
    return status_label


def get_valid_teacher_permission(conn, student_id, target_type, target_id):
    """
    Check server-side if the student has an active, unconsumed, unexpired
    teacher permission for this specific exam or quiz.
    """
    row = conn.execute(
        """
        SELECT * FROM teacher_permission_decisions
        WHERE student_id = ?
          AND target_type = ?
          AND target_id = ?
          AND decision = 'Permission Granted'
          AND consumed = 0
        ORDER BY id DESC
        LIMIT 1
        """,
        (student_id, target_type, target_id),
    ).fetchone()

    if not row or not row["expires_at"]:
        return None

    if now_str() > row["expires_at"]:
        return None

    return row


def consume_teacher_permission(conn, decision_id):
    """Mark a temporary teacher permission as consumed after the exam attempt."""
    conn.execute(
        "UPDATE teacher_permission_decisions SET consumed = 1, consumed_at = ? WHERE id = ?",
        (now_str(), decision_id),
    )
    conn.commit()
