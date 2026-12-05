# ExamShield India – Biometric Student Examination Portal

**ExamShield India** is a beginner-friendly, college-level demonstration web application built with **Python, Flask, OpenCV (LBPH), SQLite, HTML, CSS, and JavaScript**. It provides a biometric examination portal designed specifically for Indian universities, colleges, and students.

> **Disclaimer:** This is a college demonstration project. Basic OpenCV LBPH face recognition is used to demonstrate identity matching and does not replace enterprise liveness detection or production proctoring systems.

---

## Project Structure

- `app.ipynb` – Main Flask web application notebook, routes, session checks, and exam logic (loads modules via `%run`)
- `database.ipynb` – SQLite schema creation, Indian states list, and parameterized DB helpers
- `face_recognition.ipynb` – OpenCV Haar Cascade face detection, camera quality checks, and LBPH training/verification
- `notifications.ipynb` – Wrong-face alert notifications and teacher camera-permission workflow
- `check_db.ipynb` – Quick SQLite inspection notebook
- `test_routes.ipynb`, `test_targeted.ipynb`, `test_comprehensive.ipynb` – Automated notebook test suites
- `templates/` – Jinja2 HTML pages with full-width sidebar dashboards, analytics, student directory, verification, exam, and results
- `static/css/style.css` – Responsive enterprise academic stylesheet
- `static/js/main.js` – Frontend question-builder, sidebar toggle, and student search helpers
- `face_data/` – Private storage for face samples, LBPH model (`lbph_model.yml`), profile photos, study files, and demo ID documents
- `requirements.txt` – Python dependencies

---

## 1. How to Install Python on Windows

1. Visit the official Python website: https://www.python.org/downloads/windows/
2. Download the latest **Python 3.11 or 3.12** installer for Windows (64-bit).
3. Run the installer and **check the box "Add python.exe to PATH"** at the bottom before clicking **Install Now**.
4. Open **Command Prompt** or **PowerShell** and verify installation:
   ```powershell
   python --version
   pip --version
   ```

---

## 2. How to Install Project Dependencies

1. Open PowerShell or Command Prompt inside the project folder (`BiometricProject`).
2. (Optional) Create and activate a virtual environment:
   ```powershell
   python -m venv venv
   venv\Scripts\activate
   ```
3. Install required packages:
   ```powershell
   pip install -r requirements.txt
   ```

---

## 3. How to Run the Flask Application

1. Open `app.ipynb` in VS Code or Jupyter Notebook and run all cells, or start it from PowerShell using IPython:
   ```powershell
   ipython -c "%run app.ipynb"
   ```
2. Open your web browser (Chrome or Edge recommended for webcam access) and go to:
   ```
   http://127.0.0.1:5000
   ```

---

## 4. How to Register a University

1. On the Home page, click **Join as University (Register)**.
2. Fill in the University/College Name, select the **State / Union Territory of India**, University Email, Indian Phone Number (`+91`), Department, Teacher/Administrator Name, Designation, and Password.
3. Submit the form and log in via **University Login**.

---

## 5. How to Register Students

Students can register in two ways:
- **Self-Registration:** Click **Join as Student (Register)** on the Home page. Select an Indian State/UT, enter your college details, `+91` phone number, roll number, demo ID type/document, accept the consent notice, and capture + preview/retake a live webcam photograph.
- **Teacher Registration:** Inside the University Dashboard under **Student Management**, a teacher can enter a student's name, roll number, email, and upload one or more reference photographs directly.

---

## 6. How to Upload Student Reference Photographs

1. Log in as a University/Teacher.
2. Go to **Student Management**.
3. Either upload one or more `.jpg` / `.png` photographs when adding a student, or use **Add More Photos** next to an existing student row.
4. Each uploaded photograph is checked for a clear face, converted to `200x200` grayscale, saved privately in `face_data/references/`, and used to retrain `face_data/lbph_model.yml`.

---

## 7. How to Create Exams and Quizzes

1. In the University Dashboard, scroll to **Create Exam** or **Create Quiz**.
2. Enter the exam/quiz name, subject, date/duration/marks (for exams), and an **entry password**.
3. Select the assigned students using checkboxes.
4. Add one or more multiple-choice questions (`+ Add Exam Question` / `+ Add Quiz Question`), select the correct answer (`A`, `B`, `C`, or `D`), and submit.
5. Before any student attempts an exam or quiz, you can **Edit** or **Delete** it under **Exam and Quiz Management**.

---

## 8. How Students Enter Exams Using Passwords

1. Log in as a Student and click **Enter Exam / Quiz Portal** (or click **Enter Exam** / **Enter Quiz** next to an assigned item).
2. Enter the exact **Exam/Quiz Name** and **Password**.
3. The server checks that:
   - The exam/quiz exists
   - The password is correct
   - The student is assigned to it
   - The exam/quiz is active and open
   - The student has not already completed it
4. Only after all checks pass is the **Biometric Identity Verification** page opened.

---

## 9. How Face Recognition Works

1. The verification page activates the browser webcam via `navigator.mediaDevices.getUserMedia()`.
2. When the student clicks **Capture & Verify Identity**, the frame is sent to Flask.
3. OpenCV checks brightness, blurriness, and detects faces using `haarcascade_frontalface_default.xml`.
4. If lighting is poor, the frame is blurry, or no face is visible, it is classified as a **camera-quality problem** (not cheating).
5. If a single clear face is found, OpenCV's **LBPH Face Recognizer** predicts a `face_label` and distance score.
6. Verification succeeds **only if** the predicted label matches the logged-in student's `face_label` **and** the LBPH distance is within the configured threshold (`78.0`).

---

## 10. How Wrong-Face Notifications Work

1. If the captured face does not match the registered student, verification fails (`Identity Verification Failed`).
2. The student gets a limited number of retries (up to 3 attempts) before the exam locks.
3. A notification containing the student's name, roll number, exam name, university/department, alert reason, attempt count, portal status, and time is saved in SQLite.
4. The University Dashboard polls `/api/university/notifications` every 4 seconds and displays alert cards automatically under **Exam Alerts / Student Verification Notifications**.

---

## 11. How Students Request Teacher Permission

1. If the student's webcam is unavailable, permission is denied, lighting is poor, or the camera is blurry, the **Camera Status** badge updates and displays the **Request Teacher Permission** button.
2. The student selects the camera problem reason and clicks **Request Teacher Permission**.
3. The portal displays **Permission Request Sent** and keeps the exam locked while polling for the teacher's decision.

---

## 12. How Teachers Grant or Deny Permission

1. Pending requests appear in the University Dashboard under **Student Permission Requests**.
2. Clicking **Grant Permission** records the teacher's ID and timestamp and creates a temporary, single-attempt permission token bound strictly to that student and that specific exam or quiz. The student's screen automatically updates with a **Start Exam** button.
3. Clicking **Deny Permission** records the denial and keeps the exam locked unless normal biometric verification succeeds.
4. Note: Teacher permission is reserved for genuine camera issues and cannot be used to bypass a confirmed wrong-face lockout.

---

## 13. How to Test the Complete Project

1. Start the app with `python app.py`.
2. Register a University and log in.
3. Register a Student (with a clear webcam face photo or teacher-uploaded photo).
4. Create an Exam (e.g., `Mathematics Exam`) with a password and assign the student.
5. In a separate browser window or private tab, log in as the Student, open **My Exams**, and enter the exam name and password.
6. Test **Normal Flow**: Capture your own face -> Identity Verified -> Complete & Submit Exam -> Check Results.
7. Test **Wrong Face Flow**: Create a second exam/quiz, capture a different person's face -> Identity Verification Failed -> Check **Exam Alerts** on the Teacher Dashboard.
8. Test **Camera Problem Flow**: Deny webcam permission or cover camera -> Request Teacher Permission -> Click **Grant Permission** (or **Deny Permission**) in Teacher Dashboard and observe the student's portal update.
9. Verify **Books & Notes** on the Student Dashboard shows `No books or notes available yet.`.
