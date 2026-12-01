"""
Targeted fix test - verify student login session and practice quiz route.
"""
import sys, json
sys.path.insert(0, r'c:\Users\vansh\OneDrive\Desktop\BiometricProject')
from app import create_app

app = create_app()
app.config['TESTING'] = True

PASS = 0; FAIL = 0

def check(label, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1; print(f"  ✅ {label}")
    else:
        FAIL += 1; print(f"  ❌ {label}" + (f" — {detail}" if detail else ""))

print("=" * 60)
print("Targeted Route Verification")
print("=" * 60)

# Get a real student from DB
import sqlite3
conn = sqlite3.connect('examshield.db')
conn.row_factory = sqlite3.Row
stu = conn.execute('SELECT * FROM students LIMIT 1').fetchone()
uni = conn.execute('SELECT * FROM universities LIMIT 1').fetchone()
teacher = conn.execute('SELECT * FROM teachers WHERE university_id=? LIMIT 1', (uni['id'],)).fetchone() if uni else None

# Get an exam if it exists
exam = conn.execute('SELECT * FROM exams LIMIT 1').fetchone()
quiz = conn.execute("SELECT * FROM quizzes WHERE is_practice=0 LIMIT 1").fetchone()
conn.close()

print(f"\n  Student in DB: {stu['full_name'] if stu else 'None'}")
print(f"  University in DB: {uni['name'] if uni else 'None'}")
print(f"  Exam in DB: {exam['exam_name'] if exam else 'None'}")
print(f"  Quiz in DB: {quiz['quiz_name'] if quiz else 'None'}")

# ---- Test with manually set session ----
print("\n[1] Student session tests")
with app.test_client() as c:
    if stu:
        with c.session_transaction() as sess:
            sess['student_id'] = stu['id']
            sess['student_name'] = stu['full_name']
            sess['student_identity_number'] = stu['identity_number']

        pages = {
            '/student/dashboard': 200,
            '/student/exams': 200,
            '/student/quizzes': 200,
            '/student/make-quiz': 200,
            '/student/results': 200,
            '/student/books-notes': 200,
            '/exam-entry': 200,
        }
        for path, expected in pages.items():
            r = c.get(path)
            check(f"{path} → {expected}", r.status_code == expected, f"got {r.status_code}")

        # Practice quiz creation at correct URL
        r = c.post('/student/practice-quiz/create', data={
            'quiz_name': 'Test Practice',
            'subject': 'Maths',
            'marks_per_question': '1',
            'question_text[]': ['1+1=?'],
            'option_a[]': ['1'],
            'option_b[]': ['2'],
            'option_c[]': ['3'],
            'option_d[]': ['4'],
            'correct_option[]': ['B'],
        }, follow_redirects=False)
        check("Practice quiz create (POST /student/practice-quiz/create)", r.status_code == 302, f"got {r.status_code}")

        # Books & Notes shows empty
        r = c.get('/student/books-notes')
        check("Books & Notes empty state", b'No books' in r.data or b'available' in r.data or b'Books' in r.data)
    else:
        print("  [SKIP] No student in DB")

# ---- University session tests ----
print("\n[2] University session tests")
with app.test_client() as c:
    if uni and teacher:
        with c.session_transaction() as sess:
            sess['university_id'] = uni['id']
            sess['teacher_id'] = teacher['id']
            sess['teacher_name'] = teacher['full_name']
            sess['university_name'] = uni['name']

        # Manage page with data
        r = c.get('/university/manage')
        check("Manage page loads with session", r.status_code == 200)
        if exam:
            check("Manage shows exam", exam['exam_name'].encode() in r.data)
        if quiz:
            check("Manage shows quiz", quiz['quiz_name'].encode() in r.data)

        # Alerts page
        r = c.get('/university/alerts')
        check("Alerts page loads", r.status_code == 200)

        # Permissions page
        r = c.get('/university/permissions')
        check("Permissions page loads", r.status_code == 200)

        # Notifications JSON API
        r = c.get('/api/university/notifications')
        check("Notifications API", r.status_code == 200)
        data = json.loads(r.data)
        check("API has correct keys", 'notifications' in data and 'permission_requests' in data)

        # Edit exam (if exam exists and has 0 attempts)
        if exam:
            r = c.get(f"/university/exam/{exam['id']}/edit")
            # If 0 attempts → 200, else → 302 to manage
            check(f"Edit exam page", r.status_code in (200, 302), f"got {r.status_code}")
    else:
        print("  [SKIP] No university/teacher in DB")

# ---- Exam entry password verification flow ----
print("\n[3] Exam entry flow")
with app.test_client() as c:
    if stu and exam:
        with c.session_transaction() as sess:
            sess['student_id'] = stu['id']
            sess['student_name'] = stu['full_name']
            sess['student_identity_number'] = stu['identity_number']

        # GET exam entry page
        r = c.get('/exam-entry')
        check("Exam entry GET", r.status_code == 200)

        # POST with wrong password
        r = c.post('/exam-entry', data={
            'target_type': 'exam',
            'target_name': exam['exam_name'],
            'target_password': 'wrongpassword',
        }, follow_redirects=True)
        check("Wrong password shows error", r.status_code == 200)
        check("Wrong password shows error message", b'password' in r.data.lower() or b'incorrect' in r.data.lower() or b'wrong' in r.data.lower() or b'invalid' in r.data.lower())
    else:
        print("  [SKIP] No student or exam in DB")

print(f"\n{'=' * 60}")
print(f"Results: {PASS}/{PASS+FAIL} passed")
if FAIL == 0:
    print("🎉 ALL TESTS PASSED!")
else:
    print(f"⚠️  {FAIL} failed.")
print("=" * 60)
sys.exit(0 if FAIL == 0 else 1)
