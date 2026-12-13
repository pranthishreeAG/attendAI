import unittest
from pathlib import Path


SCRIPT_PATH = Path(__file__).resolve().parent.parent / "static" / "js" / "script.js"
ATTENDANCE_TEMPLATE_PATH = (
    Path(__file__).resolve().parent.parent / "templates" / "attendance.html"
)


class FrontendSourceContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.script = SCRIPT_PATH.read_text(encoding="utf-8")

    def test_assignment_reload_does_not_register_event_handlers(self):
        bind_start = self.script.index("function bindAdminAssignmentEvents()")
        load_start = self.script.index("async function loadAdminAssignments()", bind_start)
        assignments_end = self.script.index("let adminAssignments = []", load_start)
        bind_function = self.script[bind_start:load_start]
        load_function = self.script[load_start:assignments_end]

        self.assertIn('form.addEventListener("submit"', bind_function)
        self.assertIn('document.getElementById("adminAssignmentTable").addEventListener("click"', bind_function)
        self.assertNotIn(".addEventListener(", load_function)
        self.assertEqual(self.script.count("bindAdminAssignmentEvents();"), 1)
        self.assertNotIn("prepareAdminAssignments", self.script)
        self.assertGreaterEqual(self.script.count("await loadAdminAssignments();"), 3)

    def test_registration_success_stays_on_page_and_displays_approval_message(self):
        register_start = self.script.index('const registerForm = document.getElementById("registerForm")')
        register_end = self.script.index("/* ADMINISTRATOR */", register_start)
        register_handler = self.script[register_start:register_end]

        self.assertIn('showMessage("registerMessage", result.message, true)', register_handler)
        self.assertIn("registerForm.reset()", register_handler)
        self.assertNotIn('window.location.href = "/dashboard"', register_handler)

    def test_api_request_adds_csrf_token_to_state_changing_requests(self):
        api_start = self.script.index("async function apiRequest(")
        api_end = self.script.index("function showMessage(", api_start)
        api_request = self.script[api_start:api_end]

        self.assertIn('meta[name="csrf-token"]', api_request)
        self.assertIn('headers.set("X-CSRF-Token"', api_request)
        self.assertIn('["GET", "HEAD", "OPTIONS"]', api_request)

    def test_confirmed_attendance_editor_has_clear_status_save_labels(self):
        template = ATTENDANCE_TEMPLATE_PATH.read_text(encoding="utf-8")

        self.assertIn("Choose Present or Absent", template)
        self.assertIn("<th>Edit status</th>", self.script)
        self.assertIn(">Save status</button>", self.script)
        self.assertIn('id="recordsMessage"', template)


if __name__ == "__main__":
    unittest.main()
