"""
face_recognition.py - OpenCV Haar Cascade + LBPH Face Recognition for ExamShield India.

Supports both:
1. Student-specific reference photos (captured at registration or linked to a student).
2. University-uploaded authorized exam photos (multiple photos uploaded by the teacher
   representing faces authorized to take exams for that university).
"""

import base64
import os
import uuid
import cv2
import numpy as np

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FACE_DATA_DIR = os.path.join(BASE_DIR, "face_data")
REF_DIR = os.path.join(FACE_DATA_DIR, "references")
DOCS_DIR = os.path.join(FACE_DATA_DIR, "docs")
PROFILES_DIR = os.path.join(FACE_DATA_DIR, "profiles")
MODEL_PATH = os.path.join(FACE_DATA_DIR, "lbph_model.yml")

FACE_SIZE = (200, 200)
LBPH_DISTANCE_THRESHOLD = 55.0  # Lower LBPH distance = closer match
INNER_COSINE_THRESHOLD = 0.40   # Minimum normalized inner-face similarity
MIN_BRIGHTNESS = 20.0
MAX_BRIGHTNESS = 250.0
MIN_BLUR_VARIANCE = 8.0

CASCADE_PATH = os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml")


def ensure_face_dirs():
    """Ensure private directories for face data, profiles, and demo docs exist."""
    for folder in (FACE_DATA_DIR, REF_DIR, DOCS_DIR, PROFILES_DIR):
        os.makedirs(folder, exist_ok=True)


def get_face_cascade():
    """Load OpenCV's built-in frontal face Haar cascade."""
    cascade = cv2.CascadeClassifier(CASCADE_PATH)
    if cascade.empty():
        raise RuntimeError(f"Could not load Haar cascade from {CASCADE_PATH}")
    return cascade


def decode_base64_image(data_url):
    """Decode a base64 data URL (from browser canvas) into an OpenCV BGR image."""
    if not data_url or "," not in data_url:
        return None
    try:
        _, encoded = data_url.split(",", 1)
        raw_bytes = base64.b64decode(encoded)
        arr = np.frombuffer(raw_bytes, dtype=np.uint8)
        return cv2.imdecode(arr, cv2.IMREAD_COLOR)
    except Exception:
        return None


def decode_bytes_image(file_bytes):
    """Decode raw uploaded image bytes into an OpenCV BGR image."""
    if not file_bytes:
        return None
    try:
        arr = np.frombuffer(file_bytes, dtype=np.uint8)
        return cv2.imdecode(arr, cv2.IMREAD_COLOR)
    except Exception:
        return None


def preprocess_face(gray_img, box):
    """Crop, resize consistently, and equalize histogram of a detected face."""
    x, y, w, h = box
    roi = gray_img[y : y + h, x : x + w]
    resized = cv2.resize(roi, FACE_SIZE, interpolation=cv2.INTER_AREA)
    return cv2.equalizeHist(resized)


def analyze_image_and_extract_face(img_bgr, check_blur=True):
    """
    Validate camera image quality and detect a single clear face.
    Distinguishes camera/lighting/blur problems from identity mismatch.
    Returns (processed_face_gray, error_dict_or_None).
    """
    if img_bgr is None or img_bgr.size == 0:
        return None, {
            "status": "camera_problem",
            "camera_status": "Camera Unavailable",
            "message": "Could not read camera frame. Please check your webcam connection and try again.",
        }

    height, width = img_bgr.shape[:2]
    if width < 120 or height < 120:
        return None, {
            "status": "camera_problem",
            "camera_status": "Camera Unavailable",
            "message": "Camera resolution is too low. Please check your webcam settings.",
        }

    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    mean_brightness = float(np.mean(gray))

    if mean_brightness < MIN_BRIGHTNESS:
        return None, {
            "status": "camera_problem",
            "camera_status": "Poor Lighting",
            "message": "Lighting is too dark for reliable face detection. Please move to a well-lit area and retry.",
        }

    if mean_brightness > MAX_BRIGHTNESS:
        return None, {
            "status": "camera_problem",
            "camera_status": "Poor Lighting",
            "message": "The image is too bright or washed out. Please avoid direct glare behind or in front of you.",
        }

    cascade = get_face_cascade()
    faces = cascade.detectMultiScale(
        gray,
        scaleFactor=1.1,
        minNeighbors=4,
        minSize=(40, 40),
    )
    if len(faces) == 0:
        faces = cascade.detectMultiScale(
            gray,
            scaleFactor=1.1,
            minNeighbors=3,
            minSize=(40, 40),
        )

    if len(faces) == 0:
        overall_blur = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        if check_blur and overall_blur < MIN_BLUR_VARIANCE:
            return None, {
                "status": "camera_problem",
                "camera_status": "Face Not Clear",
                "message": "The camera image looks blurry or out of focus. Clean your webcam lens, improve lighting, and retry.",
            }
        return None, {
            "status": "camera_problem",
            "camera_status": "Face Not Clear",
            "message": "No face was clearly detected. Keep your face centered, well-lit, and facing the camera directly.",
        }

    if len(faces) > 1:
        return None, {
            "status": "camera_problem",
            "camera_status": "Face Not Clear",
            "message": "Multiple faces detected in the camera frame. Please ensure only you are visible during verification.",
        }

    x, y, w, h = faces[0]
    face_roi = gray[y : y + h, x : x + w]
    face_brightness = float(np.mean(face_roi))
    if face_brightness < MIN_BRIGHTNESS:
        return None, {
            "status": "camera_problem",
            "camera_status": "Poor Lighting",
            "message": "Your face is in shadow. Please face a light source and try again.",
        }

    if check_blur:
        blur_var = float(cv2.Laplacian(face_roi, cv2.CV_64F).var())
        if blur_var < MIN_BLUR_VARIANCE:
            return None, {
                "status": "camera_problem",
                "camera_status": "Face Not Clear",
                "message": "Captured face is too blurry for reliable matching. Hold still and ensure good focus.",
            }

    processed = preprocess_face(gray, (x, y, w, h))
    return processed, None


def save_student_face_sample(
    student_id,
    face_label,
    img_bgr,
    conn,
    uploaded_by_teacher_id=None,
    source="teacher_upload",
    university_id=None,
    photo_label=None,
    target_type=None,
    target_id=None,
):
    """
    Detect and save a preprocessed face reference sample (for a specific student
    or for a university's/exam's authorized photo pool), then retrain the LBPH model.
    """
    ensure_face_dirs()
    processed_face, err = analyze_image_and_extract_face(img_bgr, check_blur=False)
    if err:
        return False, err["message"], None

    folder_name = str(student_id) if student_id is not None else f"uni_{university_id}"
    target_dir = os.path.join(REF_DIR, folder_name)
    os.makedirs(target_dir, exist_ok=True)
    filename = f"face_{uuid.uuid4().hex[:12]}.png"
    abs_path = os.path.join(target_dir, filename)
    cv2.imwrite(abs_path, processed_face)

    rel_path = os.path.relpath(abs_path, BASE_DIR)
    from database import now_str

    conn.execute(
        """
        INSERT INTO face_references (
            student_id, university_id, target_type, target_id, face_label, image_path, photo_label,
            uploaded_by_teacher_id, source, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            student_id,
            university_id,
            target_type,
            target_id,
            face_label,
            rel_path,
            photo_label,
            uploaded_by_teacher_id,
            source,
            now_str(),
        ),
    )
    conn.commit()
    train_lbph_model(conn)
    return True, "Face reference photograph registered successfully.", rel_path


def save_private_profile_photo(student_id, img_bgr):
    """Save a student's profile photograph inside private face_data/profiles/."""
    ensure_face_dirs()
    if img_bgr is None:
        return None
    profile_dir = os.path.join(PROFILES_DIR, str(student_id))
    os.makedirs(profile_dir, exist_ok=True)
    filename = f"profile_{uuid.uuid4().hex[:10]}.jpg"
    abs_path = os.path.join(profile_dir, filename)
    cv2.imwrite(abs_path, img_bgr)
    return os.path.relpath(abs_path, BASE_DIR)


def train_lbph_model(conn):
    """Train or update the OpenCV LBPH face recognizer from all stored face references."""
    ensure_face_dirs()
    rows = conn.execute(
        "SELECT face_label, image_path FROM face_references ORDER BY id ASC"
    ).fetchall()

    images = []
    labels = []
    for row in rows:
        abs_path = os.path.join(BASE_DIR, row["image_path"])
        if os.path.exists(abs_path):
            img = cv2.imread(abs_path, cv2.IMREAD_GRAYSCALE)
            if img is not None:
                if img.shape != FACE_SIZE:
                    img = cv2.resize(img, FACE_SIZE, interpolation=cv2.INTER_AREA)
                images.append(img)
                labels.append(int(row["face_label"]))

    if not images:
        if os.path.exists(MODEL_PATH):
            os.remove(MODEL_PATH)
        return False

    recognizer = cv2.face.LBPHFaceRecognizer_create(radius=1, neighbors=8, grid_x=8, grid_y=8)
    recognizer.train(images, np.array(labels, dtype=np.int32))
    recognizer.save(MODEL_PATH)
    return True


def compute_max_inner_cosine(ref_img, probe_img):
    """
    Compute normalized cosine similarity on the inner face region (center 64%)
    with small shift tolerance (+-8px) to handle minor Haar box jitter while
    strongly rejecting different people.
    """
    h, w = ref_img.shape[:2]
    y1, y2 = int(h * 0.18), int(h * 0.82)
    x1, x2 = int(w * 0.18), int(w * 0.82)
    ref_crop = cv2.GaussianBlur(ref_img[y1:y2, x1:x2], (5, 5), 0).astype(np.float32).flatten()
    ref_crop -= ref_crop.mean()
    ref_norm = np.linalg.norm(ref_crop)
    if ref_norm == 0:
        return 0.0
    ref_crop /= ref_norm

    best_sim = -1.0
    for dy in (-8, -4, 0, 4, 8):
        for dx in (-8, -4, 0, 4, 8):
            probe_crop = cv2.GaussianBlur(
                probe_img[y1 + dy : y2 + dy, x1 + dx : x2 + dx], (5, 5), 0
            ).astype(np.float32).flatten()
            probe_crop -= probe_crop.mean()
            probe_norm = np.linalg.norm(probe_crop)
            if probe_norm > 0:
                sim = float(np.dot(ref_crop, probe_crop / probe_norm))
                if sim > best_sim:
                    best_sim = sim
    return best_sim


def verify_student_face(
    student_id,
    student_face_label,
    img_bgr,
    conn,
    university_id=None,
    threshold=LBPH_DISTANCE_THRESHOLD,
    target_type=None,
    target_id=None,
    access_mode=None,
):
    """
    Verify that the live captured face matches an authorized photo for this assessment.
    - access_mode == 'photos_only': ONLY exam/quiz-specific teacher_upload photos are accepted.
    - access_mode == 'assigned' / 'all': exam/quiz-specific photos (if any) plus the student's
      own registered reference/profile photos (and university pool when no exam-specific photos exist).
    Evaluates each eligible reference photo independently with LBPH + inner-face cosine similarity
    so one unmatched photo never shadows a valid match.
    """
    processed_face, err = analyze_image_and_extract_face(img_bgr, check_blur=True)
    if err:
        return {
            "verified": False,
            "status": err["status"],
            "camera_status": err["camera_status"],
            "message": err["message"],
            "distance": None,
        }

    if access_mode is None and target_type in ("exam", "quiz") and target_id is not None:
        table = "exams" if target_type == "exam" else "quizzes"
        mode_row = conn.execute(f"SELECT access_mode FROM {table} WHERE id = ?", (target_id,)).fetchone()
        if mode_row and "access_mode" in mode_row.keys():
            access_mode = mode_row["access_mode"]
    access_mode = access_mode or "all"

    exam_specific_rows = []
    if university_id is not None and target_type and target_id is not None:
        exam_specific_rows = conn.execute(
            """
            SELECT id, student_id, face_label, image_path
            FROM face_references
            WHERE university_id = ?
              AND source = 'teacher_upload'
              AND target_type = ?
              AND target_id = ?
            ORDER BY id ASC
            """,
            (university_id, target_type, target_id),
        ).fetchall()

    if access_mode == "photos_only":
        authorized_rows = list(exam_specific_rows)
        if not authorized_rows:
            return {
                "verified": False,
                "status": "no_reference",
                "camera_status": "Verification Failed",
                "message": "No authorized photos have been uploaded for this assessment. Ask your teacher to upload authorized photos or request teacher permission.",
                "distance": None,
            }
    else:
        seen_ids = set()
        authorized_rows = []

        def add_rows(rows):
            for r in rows:
                if r["id"] not in seen_ids:
                    seen_ids.add(r["id"])
                    authorized_rows.append(r)

        add_rows(exam_specific_rows)

        # Always include this student's own stored face references so assigned/university students
        # are not blocked if another person's photo was also uploaded to the assessment.
        own_rows = conn.execute(
            """
            SELECT id, student_id, face_label, image_path
            FROM face_references
            WHERE student_id = ?
            ORDER BY id ASC
            """,
            (student_id,),
        ).fetchall()
        add_rows(own_rows)

        if not exam_specific_rows and university_id is not None:
            pool_rows = conn.execute(
                """
                SELECT id, student_id, face_label, image_path
                FROM face_references
                WHERE university_id = ? AND source = 'teacher_upload' AND target_id IS NULL
                ORDER BY id ASC
                """,
                (university_id,),
            ).fetchall()
            add_rows(pool_rows)

    eligible_refs = []
    other_student_refs_present = False
    for row in authorized_rows:
        if row["student_id"] is not None and int(row["student_id"]) != int(student_id):
            other_student_refs_present = True
            continue
        abs_path = os.path.join(BASE_DIR, row["image_path"])
        if os.path.exists(abs_path):
            img = cv2.imread(abs_path, cv2.IMREAD_GRAYSCALE)
            if img is not None:
                if img.shape != FACE_SIZE:
                    img = cv2.resize(img, FACE_SIZE, interpolation=cv2.INTER_AREA)
                eligible_refs.append((row, img))

    # Fallback to student's profile photo when allowed and no face_references were loaded
    if not eligible_refs and access_mode != "photos_only":
        prof = conn.execute(
            "SELECT profile_photo_path FROM student_profiles WHERE student_id = ?",
            (student_id,),
        ).fetchone()
        if prof and prof["profile_photo_path"]:
            prof_abs = os.path.join(BASE_DIR, prof["profile_photo_path"])
            if os.path.exists(prof_abs):
                prof_bgr = cv2.imread(prof_abs)
                prof_face, _ = analyze_image_and_extract_face(prof_bgr, check_blur=False)
                if prof_face is not None:
                    eligible_refs.append(({"id": None, "student_id": student_id}, prof_face))

    if not eligible_refs:
        if other_student_refs_present:
            reason = "Authorized photos for this assessment belong to other registered students."
            return {
                "verified": False,
                "status": "mismatch",
                "camera_status": "Verification Failed",
                "message": f"Identity Verification Failed. {reason}",
                "reason": reason,
                "distance": None,
            }
        return {
            "verified": False,
            "status": "no_reference",
            "camera_status": "Verification Failed",
            "message": "No stored photograph found for this student or assessment. Ask your teacher to upload authorized photos or request teacher permission.",
            "distance": None,
        }

    best_match = None
    min_distance = None
    for _, ref_img in eligible_refs:
        recognizer = cv2.face.LBPHFaceRecognizer_create(radius=1, neighbors=8, grid_x=8, grid_y=8)
        recognizer.train([ref_img], np.array([0], dtype=np.int32))
        _, dist = recognizer.predict(processed_face)
        dist = round(float(dist), 2)
        sim = compute_max_inner_cosine(ref_img, processed_face)

        if min_distance is None or dist < min_distance:
            min_distance = dist

        if dist <= threshold and sim >= INNER_COSINE_THRESHOLD:
            
            if best_match is None or (sim, -dist) > (best_match[1], -best_match[0]):
                best_match = (dist, sim)

    if best_match is not None:
        dist, sim = best_match
        return {
            "verified": True,
            "status": "verified",
            "camera_status": "Camera Working",
            "message": f"Identity Verified (distance: {dist}, similarity: {sim:.2f}).",
            "distance": dist,
        }

    reason = (
        "The captured face did not match any uploaded authorized photo for this assessment."
        if access_mode == "photos_only"
        else "The captured face did not match your registered photo or authorized photos for this assessment."
    )
    return {
        "verified": False,
        "status": "mismatch",
        "camera_status": "Verification Failed",
        "message": f"Identity Verification Failed. {reason}",
        "reason": reason,
        "distance": min_distance,
    }
