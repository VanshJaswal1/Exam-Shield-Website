"""Quick route test for ExamShield India."""
import sqlite3
from app import create_app

app = create_app()
app.config['TESTING'] = True

conn = sqlite3.connect('examshield.db')
conn.row_factory = sqlite3.Row
uni = conn.execute('SELECT * FROM universities LIMIT 1').fetchone()
teacher = None
student = None
if uni:
    teacher = conn.execute('SELECT * FROM teachers WHERE university_id = ? LIMIT 1', (uni['id'],)).fetchone()
    student = conn.execute('SELECT * FROM students LIMIT 1').fetchone()
conn.close()

print("=" * 60)
print("ExamShield India - Route Test")
print("=" * 60)

# Public pages
public_pages = ['/', '/student/login', '/university/login', '/student/register', '/university/register']
with app.test_client() as c:
    print("\n--- Public Pages ---")
    for path in public_pages:
        r = c.get(path)
        status = "OK" if r.status_code == 200 else "FAIL"
        print(f"  {status}  {path}  [{r.status_code}]")

    print("\n--- University Pages (unauthenticated, should be 302) ---")
    uni_pages = ['/university/manage', '/university/alerts', '/university/permissions',
                 '/university/create-exam', '/university/create-quiz', '/university/photos']
    for path in uni_pages:
        r = c.get(path)
        status = "OK" if r.status_code == 302 else "FAIL"
        print(f"  {status}  {path}  [{r.status_code}]")

# Authenticated university test
if uni and teacher:
    print(f"\n--- University Pages (authenticated as: {teacher['full_name']}) ---")
    with app.test_client() as c:
        with c.session_transaction() as sess:
            sess['university_id'] = uni['id']
            sess['teacher_id'] = teacher['id']
            sess['teacher_name'] = teacher['full_name']
            sess['university_name'] = uni['name']

        for path in uni_pages:
            r = c.get(path, follow_redirects=False)
            status = "OK" if r.status_code == 200 else "FAIL"
            print(f"  {status}  {path}  [{r.status_code}]")
else:
    print("\n  [SKIP] No university/teacher in DB for authenticated test")

# Authenticated student test
if student:
    print(f"\n--- Student Pages (authenticated as: {student['full_name']}) ---")
    student_pages = ['/student/dashboard', '/student/exams', '/student/quizzes',
                     '/student/make-quiz', '/student/results', '/student/books-notes']
    with app.test_client() as c:
        with c.session_transaction() as sess:
            sess['student_id'] = student['id']
            sess['student_name'] = student['full_name']
            sess['student_identity_number'] = student['identity_number']

        for path in student_pages:
            r = c.get(path, follow_redirects=False)
            status = "OK" if r.status_code == 200 else "FAIL"
            print(f"  {status}  {path}  [{r.status_code}]")
else:
    print("\n  [SKIP] No student in DB for authenticated test")

print("\n" + "=" * 60)
print("Test complete.")
