import unittest

from app import report_rows


class ReportCursor:
    def __init__(self, total_classes, student_rows):
        self.total_classes = total_classes
        self.student_rows = student_rows
        self.queries = []

    def execute(self, sql, params=None):
        self.queries.append((" ".join(sql.split()), params))

    def fetchone(self):
        return {"total_classes": self.total_classes}

    def fetchall(self):
        return self.student_rows


class ReportRowsTests(unittest.TestCase):
    def test_zero_attendance_student_is_kept(self):
        cursor = ReportCursor(
            total_classes=3,
            student_rows=[{
                "student_id": 1,
                "name": "Zero Attendance",
                "usn": "USN1",
                "classes_attended": 0,
            }],
        )
        total, rows = report_rows(cursor, 7, 2, 3, "2026-12-01", "2026-12-07")

        self.assertEqual(total, 3)
        self.assertEqual(rows[0]["classes_attended"], 0)
        self.assertEqual(rows[0]["classes_absent"], 3)
        self.assertEqual(rows[0]["attendance_percent"], 0.0)

    def test_teacher_report_sql_excludes_other_teachers_and_unconfirmed_sessions(self):
        cursor = ReportCursor(total_classes=2, student_rows=[])
        report_rows(cursor, 7, 2, 3, "2026-12-01", "2026-12-07")

        total_query = cursor.queries[0][0]
        student_query = cursor.queries[1][0]
        student_params = cursor.queries[1][1]
        self.assertIn("teacher_id = %s", total_query)
        self.assertIn("session_status = 'confirmed'", total_query)
        self.assertIn("sess.teacher_id = %s", student_query)
        self.assertIn("sess.classroom_id = %s", student_query)
        self.assertIn("sess.subject_id = %s", student_query)
        self.assertIn("sess.session_status = 'confirmed'", student_query)
        self.assertIn("r.attendance_date BETWEEN %s AND %s", student_query)
        self.assertIn("sess.attendance_date BETWEEN %s AND %s", student_query)
        self.assertIn("WHERE s.classroom_id = %s", student_query)
        self.assertIn("JOIN attendance_sessions sess", student_query)
        self.assertIn(7, student_params)
        self.assertIn(2, student_params)
        self.assertIn(3, student_params)

    def test_administrator_report_across_all_teachers(self):
        cursor = ReportCursor(total_classes=4, student_rows=[])
        report_rows(cursor, None, 2, 3, "2026-12-01", "2026-12-07")

        total_query = cursor.queries[0][0]
        student_query = cursor.queries[1][0]
        self.assertNotIn("teacher_id = %s", total_query)
        self.assertIn("session_status = 'confirmed'", total_query)
        self.assertNotIn("sess.teacher_id = %s", student_query)
        self.assertIn("sess.classroom_id = %s", student_query)
        self.assertIn("sess.subject_id = %s", student_query)
        self.assertIn("sess.session_status = 'confirmed'", student_query)

    def test_attendance_percentage_is_capped_at_one_hundred(self):
        cursor = ReportCursor(
            total_classes=2,
            student_rows=[{
                "student_id": 1,
                "name": "Capped",
                "usn": "USN1",
                "classes_attended": 5,
            }],
        )
        total, rows = report_rows(cursor, None, 2, 3, "2026-12-01", "2026-12-07")

        self.assertEqual(total, 2)
        self.assertEqual(rows[0]["classes_attended"], 2)
        self.assertEqual(rows[0]["classes_absent"], 0)
        self.assertEqual(rows[0]["attendance_percent"], 100.0)

    def test_unconfirmed_sessions_are_excluded_by_sql(self):
        cursor = ReportCursor(total_classes=1, student_rows=[])
        report_rows(cursor, None, 2, 3, "2026-12-01", "2026-12-07")

        for sql, _ in cursor.queries:
            if "FROM attendance_sessions" in sql or "LEFT JOIN attendance_sessions" in sql:
                self.assertIn("session_status = 'confirmed'", sql)


if __name__ == "__main__":
    unittest.main()
