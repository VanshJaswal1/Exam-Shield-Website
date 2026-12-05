# Technologies Used in ExamShield India

A quick reference summarizing every technology in **ExamShield India** and exactly how it is used in the codebase.

| Technology | Version / Component | How It Is Used in This Project |
| :--- | :--- | :--- |
| **Python** | 3.11 / 3.12 | Core backend language running the Flask server, OpenCV image processing, and SQLite database helpers inside structured `.ipynb` notebooks. |
| **Jupyter / IPython** | `ipython`, `nbformat`, `nbclient` | Executes the modular `.ipynb` notebooks (`app.ipynb`, `database.ipynb`, `face_recognition.ipynb`, `notifications.ipynb`, `check_db.ipynb`, and `test_*.ipynb`) with process headings and `%run` composition. |
| **Flask** | `3.1.3` | Web framework (`app.ipynb`) handling all HTTP routes, Jinja2 HTML rendering, JSON APIs (`/api/verify-face`, `/api/request-permission`, `/api/university/notifications`), cookie-based sessions, and file uploads. |
| **Werkzeug** | `3.1.9` | Password hashing (`generate_password_hash`, `check_password_hash`) for student, teacher, exam, and quiz passwords, plus `secure_filename` for safe document uploads. |
| **OpenCV (`opencv-contrib-python`)** | `5.1.0.95` | Computer vision & biometrics (`face_recognition.ipynb`):<br>• **Haar Cascade** (`haarcascade_frontalface_default.xml`) for single-face detection.<br>• **Laplacian Variance** & pixel mean checks for blur/lighting validation.<br>• **Histogram Equalization** (`cv2.equalizeHist`) on `200×200` grayscale face crops.<br>• **LBPH Face Recognizer** (`cv2.face.LBPHFaceRecognizer_create`) for face matching. |
| **NumPy** | `2.1.3` | Array operations for decoding base64 webcam frames, computing pixel brightness/blur, and calculating normalized **Inner-Face Cosine Similarity** inside `verify_student_face` to reject different people. |
| **Pillow** | `12.3.0` | Image handling support alongside OpenCV for uploaded reference photographs. |
| **SQLite (`sqlite3`)** | Built-in (`examshield.db`) | Relational database (`database.ipynb`) storing 17 tables (`universities`, `teachers`, `students`, `student_profiles`, `face_references`, `exams`, `quizzes`, `questions`, `exam_assignments`, `quiz_assignments`, `exam_attempts`, `quiz_attempts`, `results`, `notifications`, `permission_requests`, `teacher_permission_decisions`, `books_notes`) using parameterized queries. |
| **HTML5 & Jinja2** | `templates/` | Server-rendered UI pages with template inheritance (`base.html`), responsive sidebar workspace dashboards, student cohort directory, bulk CSV import, verification, exam, and results. |
| **CSS3** | `static/css/style.css` | Responsive enterprise academic styling for sidebar layout, analytics bars, tables, webcam boxes, status badges, and alerts. |
| **JavaScript (ES6) & WebRTC** | `static/js/main.js` & inline scripts | Browser `navigator.mediaDevices.getUserMedia` + `<canvas>` for live webcam capture during registration and exam verification, `fetch()` API calls for async face verification & notification polling, student search/bulk selection, and dynamic MCQ builder helpers. |
