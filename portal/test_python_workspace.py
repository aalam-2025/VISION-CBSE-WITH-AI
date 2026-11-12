from django.test import TestCase, Client
from django.urls import reverse

from .models import Notification, ProgrammingAnswer, ProgrammingAssignment, ProgrammingSubmission, User


class PythonWorkspacePhaseOneTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            username="aman-owner-test", password="TestPass123!",
            display_name="Aman", role="OWNER",
        )
        self.fatima = User.objects.create_user(
            username="fatima-test", password="TestPass123!",
            display_name="Fatima", role="STUDENT",
        )
        self.sabreen = User.objects.create_user(
            username="sabreen-test", password="TestPass123!",
            display_name="Sabreen", role="STUDENT",
        )
        self.owner_client = Client()
        self.owner_client.force_login(self.owner)
        self.owner_session = self.owner_client.session
        self.owner_session["site_gate_ok"] = True
        self.owner_session.save()

    def _create_assignment(self):
        payload = {
            "title": "Python Fundamentals Test",
            "description": "A short programming assessment.",
            "instructions": "Write a separate Python solution for each question.",
            "due_at": "",
            "allow_late_submissions": "",
            "assigned_students": [str(self.fatima.pk), str(self.sabreen.pk)],
            "questions-TOTAL_FORMS": "2",
            "questions-INITIAL_FORMS": "0",
            "questions-MIN_NUM_FORMS": "0",
            "questions-MAX_NUM_FORMS": "50",
            "questions-0-title": "Add two numbers",
            "questions-0-prompt": "Read two integers and print their sum.",
            "questions-0-instructions": "Use input() and print().",
            "questions-0-topic": "Input and output",
            "questions-0-difficulty": "EASY",
            "questions-0-marks": "5",
            "questions-0-starter_code": "",
            "questions-0-DELETE": "",
            "questions-1-title": "Even or odd",
            "questions-1-prompt": "Determine whether an integer is even or odd.",
            "questions-1-instructions": "Use the remainder operator.",
            "questions-1-topic": "Conditions",
            "questions-1-difficulty": "EASY",
            "questions-1-marks": "5",
            "questions-1-starter_code": "",
            "questions-1-DELETE": "",
        }
        response = self.owner_client.post(reverse("python_assignment_create"), payload)
        self.assertEqual(response.status_code, 302)
        return ProgrammingAssignment.objects.get(title="Python Fundamentals Test")

    def test_owner_can_create_and_publish_multi_question_assignment(self):
        assignment = self._create_assignment()
        self.assertEqual(assignment.questions.count(), 2)
        self.assertEqual(assignment.assigned_students.count(), 2)

        response = self.owner_client.post(reverse("python_assignment_publish", args=[assignment.pk]))
        self.assertEqual(response.status_code, 302)
        assignment.refresh_from_db()
        self.assertEqual(assignment.status, "PUBLISHED")
        self.assertEqual(Notification.objects.filter(title="New Python Programming assignment").count(), 2)

    def test_student_can_autosave_and_submit_separate_question_answers(self):
        assignment = self._create_assignment()
        self.owner_client.post(reverse("python_assignment_publish", args=[assignment.pk]))

        student_client = Client()
        student_client.force_login(self.fatima)
        student_session = student_client.session
        student_session["site_gate_ok"] = True
        student_session.save()

        response = student_client.get(reverse("python_assignment_student", args=[assignment.pk]))
        self.assertEqual(response.status_code, 200)
        submission = ProgrammingSubmission.objects.get(assignment=assignment, student=self.fatima, status="DRAFT")
        questions = list(assignment.questions.all())

        save_response = student_client.post(
            reverse("python_answer_save", args=[submission.pk, questions[0].pk]),
            {"source_code": "a = int(input())\nprint(a + 1)", "uploaded_filename": ""},
        )
        self.assertEqual(save_response.status_code, 200)
        self.assertTrue(save_response.json()["saved"])

        submit_response = student_client.post(
            reverse("python_submission_submit", args=[submission.pk]),
            {
                f"source_code_{questions[0].pk}": "a = int(input())\nprint(a + 1)",
                f"uploaded_filename_{questions[0].pk}": "solution.py",
                f"source_code_{questions[1].pk}": "n = int(input())\nprint('Even' if n % 2 == 0 else 'Odd')",
                f"uploaded_filename_{questions[1].pk}": "",
            },
        )
        self.assertEqual(submit_response.status_code, 302)
        submission.refresh_from_db()
        self.assertEqual(submission.status, "SUBMITTED")
        self.assertEqual(submission.answers.count(), 2)
        self.assertEqual(submission.answers.get(question=questions[0]).uploaded_filename, "solution.py")

    def test_students_cannot_open_each_others_assignments(self):
        assignment = self._create_assignment()
        self.owner_client.post(reverse("python_assignment_publish", args=[assignment.pk]))

        student_client = Client()
        student_client.force_login(self.fatima)
        session = student_client.session
        session["site_gate_ok"] = True
        session.save()
        self.assertEqual(student_client.get(reverse("python_assignment_student", args=[assignment.pk])).status_code, 200)

        other_assignment = ProgrammingAssignment.objects.create(
            title="Private test", created_by=self.owner, status="DRAFT"
        )
        other_assignment.questions.create(title="Private question", prompt="Do not expose this.", marks=1)
        other_assignment.assigned_students.add(self.sabreen)
        other_assignment.status = "PUBLISHED"
        other_assignment.save()
        self.assertEqual(student_client.get(reverse("python_assignment_student", args=[other_assignment.pk])).status_code, 404)
