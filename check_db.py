import sqlite3
conn = sqlite3.connect('examshield.db')
conn.row_factory = sqlite3.Row
exams = conn.execute('SELECT e.id, e.exam_name, e.university_id, u.name as uname FROM exams e LEFT JOIN universities u ON u.id=e.university_id').fetchall()
print("EXAMS:")
for e in exams:
    print(f"  Exam id={e['id']} '{e['exam_name']}' -> university_id={e['university_id']} ({e['uname']})")
quizzes = conn.execute('SELECT id, quiz_name, university_id FROM quizzes WHERE is_practice=0').fetchall()
print("QUIZZES:")
for q in quizzes:
    print(f"  Quiz id={q['id']} '{q['quiz_name']}' -> university_id={q['university_id']}")
unis = conn.execute('SELECT id, name FROM universities').fetchall()
print("UNIVERSITIES:")
for u in unis:
    print(f"  Uni id={u['id']} '{u['name']}'")
conn.close()
