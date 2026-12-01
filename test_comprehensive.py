"""
Comprehensive end-to-end test for ExamShield India.
Tests the full flow: register → login → create exam → entry → result.
"""
import os, sys, json, sqlite3
from werkzeug.security import generate_password_hash
sys.path.insert(0, r'c:\Users\vansh\OneDrive\Desktop\BiometricProject')
from app import create_app

PASS_COUNT = 0
FAIL_COUNT = 0

def check(label, cond, detail=""):
    global PASS_COUNT, FAIL_COUNT
    if cond:
        PASS_COUNT += 1
        print(f"  ✅ PASS  {label}")
    else:
        FAIL_COUNT += 1
        print(f"  ❌ FAIL  {label}" + (f" — {detail}" if detail else ""))

print("=" * 65)
print("ExamShield India – Comprehensive End-to-End Test")
print("=" * 65)

# ---- Setup: use the real DB (read-only tests where possible) ----
app = create_app()
app.config['TESTING'] = True
c = app.test_client()

# ---- 1. Public pages ----
print("\n[1] Public pages")
for path in ['/', '/student/register', '/student/login',
             '/university/register', '/university/login']:
    r = c.get(path)
    check(path, r.status_code == 200, f"got {r.status_code}")

# ---- 2. University registration ----
print("\n[2] University registration")
r = c.post('/university/register', data={
    'university_name': 'Test University',
    'state': 'Maharashtra',
    'email': 'uni@test.com',
    'phone': '+919876543210',
    'department': 'Computer Science',
    'teacher_name': 'Prof. Smith',
    'designation': 'Head of Department',
    'password': 'SecurePass123',
    'confirm_password': 'SecurePass123',
}, follow_redirects=False)
check("University registration", r.status_code in (200, 302), f"got {r.status_code}")

# ---- 3. University login ----
print("\n[3] University login")
r = c.post('/university/login', data={
    'email': 'uni@test.com',
    'password': 'SecurePass123',
}, follow_redirects=True)
check("University login", r.status_code == 200, f"got {r.status_code}")
check("Redirected to profile/dashboard", b'ExamShield' in r.data)

# Check protected pages with university session
for path in ['/university/manage', '/university/alerts',
             '/university/permissions', '/university/create-exam',
             '/university/create-quiz', '/university/photos']:
    r = c.get(path)
    check(f"Auth access {path}", r.status_code == 200, f"got {r.status_code}")

# ---- 4. Create an exam ----
print("\n[4] Create Exam")
r = c.post('/university/create-exam', data={
    'exam_name': 'Mathematics Final',
    'subject': 'Mathematics',
    'description': 'Final semester exam',
    'exam_date': '2027-01-15',
    'duration_minutes': '60',
    'total_marks': '10',
    'exam_password': 'math123',
    'assignment_mode': 'all',
    'question_text[]': ['What is 2+2?', 'What is 3×3?'],
    'option_a[]': ['3', '6'],
    'option_b[]': ['4', '7'],
    'option_c[]': ['5', '8'],
    'option_d[]': ['6', '9'],
    'correct_option[]': ['B', 'D'],
    'question_marks[]': ['5', '5'],
}, follow_redirects=False)
check("Create exam redirects to manage", r.status_code == 302, f"got {r.status_code}")
check("Redirects to /university/manage", '/university/manage' in r.headers.get('Location',''), f"Location: {r.headers.get('Location','')}")

r = c.get('/university/manage')
check("Manage page shows exam", b'Mathematics Final' in r.data, "Exam not in manage page")

# ---- 5. Create a quiz ----
print("\n[5] Create Quiz")
r = c.post('/university/create-quiz', data={
    'quiz_name': 'Science Quiz',
    'subject': 'Science',
    'quiz_password': 'sci123',
    'marks_per_question': '2',
    'assignment_mode': 'all',
    'question_text[]': ['What is H2O?'],
    'option_a[]': ['Fire'],
    'option_b[]': ['Water'],
    'option_c[]': ['Air'],
    'option_d[]': ['Earth'],
    'correct_option[]': ['B'],
}, follow_redirects=False)
check("Create quiz redirects", r.status_code == 302, f"got {r.status_code}")

r = c.get('/university/manage')
check("Manage page shows quiz", b'Science Quiz' in r.data, "Quiz not in manage page")

# ---- 6. University logout ----
print("\n[6] University logout")
r = c.get('/university/logout', follow_redirects=True)
check("Logout", r.status_code == 200)

# After logout, university pages should redirect to login
r = c.get('/university/manage')
check("Manage requires login after logout", r.status_code == 302)

# ---- 7. Student registration ----
print("\n[7] Student registration")
r = c.post('/student/register', data={
    'full_name': 'Rahul Sharma',
    'email': 'rahul@student.com',
    'phone': '+919812345678',
    'password': 'StudentPass123',
    'confirm_password': 'StudentPass123',
    'state': 'Maharashtra',
    'university_name': 'Test University',
    'course': 'B.Tech',
    'branch': 'Computer Science',
    'semester': '4',
    'roll_number': 'CS2024001',
    'identity_proof_type': 'Aadhaar Card',
    'identity_proof_ref': 'XXXX-XXXX-1234',
    'live_photo_data': '',  # No webcam in test
    'consent': 'on',
}, follow_redirects=False)
check("Student registration (no photo)", r.status_code in (200, 302), f"got {r.status_code}")

# ---- 8. Student login ----
print("\n[8] Student login")
r = c.post('/student/login', data={
    'login_id': 'rahul@student.com',
    'password': 'StudentPass123',
}, follow_redirects=True)
check("Student login", r.status_code == 200, f"got {r.status_code}")

# Student pages
for path in ['/student/dashboard', '/student/exams', '/student/quizzes',
             '/student/make-quiz', '/student/results', '/student/books-notes']:
    r = c.get(path)
    check(f"Student page {path}", r.status_code == 200, f"got {r.status_code}")

# ---- 9. Exam entry page ----
print("\n[9] Exam Entry")
r = c.get('/exam-entry')
check("Exam entry page", r.status_code == 200, f"got {r.status_code}")

# ---- 10. Notifications API (requires university session) ----
print("\n[10] Notifications API")
r = c.get('/student/logout', follow_redirects=True)
# Re-login as university
r = c.post('/university/login', data={'email':'uni@test.com','password':'SecurePass123'}, follow_redirects=True)
r = c.get('/api/university/notifications')
check("Notifications API returns JSON", r.status_code == 200, f"got {r.status_code}")
try:
    data = json.loads(r.data)
    check("JSON has notifications key", 'notifications' in data)
    check("JSON has permission_requests key", 'permission_requests' in data)
except Exception as e:
    check("JSON parse", False, str(e))

# ---- 11. Student practice quiz creation ----
print("\n[11] Student Practice Quiz")
c.get('/university/logout')
r = c.post('/student/login', data={'login_id':'rahul@student.com','password':'StudentPass123'}, follow_redirects=True)
r = c.post('/student/make-quiz', data={
    'quiz_name': 'My Practice Quiz',
    'subject': 'English',
    'marks_per_question': '1',
    'question_text[]': ['What is grammar?'],
    'option_a[]': ['Rules of language'],
    'option_b[]': ['Type of food'],
    'option_c[]': ['A sport'],
    'option_d[]': ['A building'],
    'correct_option[]': ['A'],
}, follow_redirects=False)
check("Practice quiz created", r.status_code == 302, f"got {r.status_code}")

r = c.get('/student/make-quiz')
check("Practice quiz appears in list", b'My Practice Quiz' in r.data, "Quiz not found")

# ---- 12. Books & Notes ----
print("\n[12] Books & Notes")
r = c.get('/student/books-notes')
check("Books & Notes page loads", r.status_code == 200)
check("Shows empty message", b'No books' in r.data or b'available' in r.data,
      "Empty state message not found")

# ---- Results summary ----
print()
print("=" * 65)
total = PASS_COUNT + FAIL_COUNT
print(f"Results: {PASS_COUNT}/{total} passed")
if FAIL_COUNT == 0:
    print("🎉 ALL TESTS PASSED!")
else:
    print(f"⚠️  {FAIL_COUNT} test(s) failed — see ❌ above.")
print("=" * 65)
sys.exit(0 if FAIL_COUNT == 0 else 1)
