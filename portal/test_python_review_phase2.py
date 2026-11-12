from django.test import TestCase, Client
from django.urls import reverse

from .models import (
    Notification, ProgrammingAnswer, ProgrammingAssignment, ProgrammingQuestion,
    ProgrammingReview, ProgrammingSubmission, SiteConfiguration, User,
)


class PythonWorkspacePhaseTwoTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            username="phase2-owner", password="TestPass123!", display_name="Aman", role="OWNER"
        )
        self.fatima = User.objects.create_user(
            username="phase2-fatima", password="TestPass123!", display_name="Fatima", role="STUDENT"
        )
        self.sabreen = User.objects.create_user(
            username="phase2-sabreen", password="TestPass123!", display_name="Sabreen", role="STUDENT"
        )
        self.assignment = ProgrammingAssignment.objects.create(
            title="Python Fundamentals Test", created_by=self.owner, status="PUBLISHED"
        )
        self.q1 = ProgrammingQuestion.objects.create(
            assignment=self.assignment, order=1, title="Add two numbers",
            prompt="Read two integers and print their sum.", topic="Input and output", marks=5,
        )
        self.q2 = ProgrammingQuestion.objects.create(
            assignment=self.assignment, order=2, title="Even or odd",
            prompt="Determine whether a number is even.", topic="Conditions", marks=5,
        )
        self.assignment.assigned_students.add(self.fatima, self.sabreen)
        self.submission = ProgrammingSubmission.objects.create(
            assignment=self.assignment, student=self.fatima, version=1, status="SUBMITTED"
        )
        self.a1 = ProgrammingAnswer.objects.create(
            submission=self.submission, question=self.q1, source_code="a = int(input())\nb = int(input())\nprint(a + b)"
        )
        self.a2 = ProgrammingAnswer.objects.create(
            submission=self.submission, question=self.q2, source_code="n = int(input())\nprint(n % 2 == 0)"
        )
        self.owner_client = self._client(self.owner)
        self.fatima_client = self._client(self.fatima)
        self.sabreen_client = self._client(self.sabreen)

    def _client(self, user):
        client = Client()
        client.force_login(user)
        session = client.session
        session["site_gate_ok"] = True
        session.save()
        return client

    def _review_payload(self, action="publish"):
        return {
            f"marks_awarded_{self.a1.pk}": "4.5",
            f"feedback_{self.a1.pk}": "Good use of input and output.",
            f"corrected_code_{self.a1.pk}": "a = int(input())\nb = int(input())\nprint(a + b)",
            f"annotations_{self.a1.pk}": "1 | Variable names could be clearer.\n3 | This output line is correct.",
            f"marks_awarded_{self.a2.pk}": "4",
            f"feedback_{self.a2.pk}": "Correct remainder logic; consider a clearer message.",
            f"corrected_code_{self.a2.pk}": "number = int(input())\nif number % 2 == 0:\n    print('Even')\nelse:\n    print('Odd')",
            f"annotations_{self.a2.pk}": "2 | Consider printing a readable label.",
            "overall_adjustment": "0.5",
            "adjustment_reason": "Consistent effort and clear presentation.",
            "overall_feedback": "A strong first submission. Keep practising clear variable names.",
            "private_notes": "Private teacher note: discuss input validation next lesson.",
            "action": action,
        }

    def test_default_peer_sharing_is_enabled(self):
        self.assertTrue(SiteConfiguration.current().peer_sharing_enabled)

    def test_owner_can_publish_complete_review_and_notify_student(self):
        response = self.owner_client.post(
            reverse("python_submission_review", args=[self.submission.pk]),
            self._review_payload(),
        )
        self.assertEqual(response.status_code, 302)
        review = ProgrammingReview.objects.get(submission=self.submission)
        self.assertTrue(review.is_published)
        self.assertEqual(str(review.total_awarded), "9.00")
        self.assertEqual(review.answer_reviews.count(), 2)
        self.assertEqual(review.answer_reviews.get(answer=self.a1).annotations.count(), 2)
        self.assertTrue(Notification.objects.filter(user=self.fatima, title="Your Python code review is published").exists())

    def test_student_can_see_own_published_review_but_not_private_notes(self):
        self.owner_client.post(reverse("python_submission_review", args=[self.submission.pk]), self._review_payload())
        response = self.fatima_client.get(reverse("python_review_view", args=[self.submission.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "A strong first submission")
        self.assertContains(response, "Variable names could be clearer")
        self.assertContains(response, "Suggested corrected code")
        self.assertNotContains(response, "Private teacher note")

    def test_peer_can_see_published_review_while_sharing_is_enabled(self):
        self.owner_client.post(reverse("python_submission_review", args=[self.submission.pk]), self._review_payload())
        response = self.sabreen_client.get(reverse("python_review_view", args=[self.submission.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Fatima")
        self.assertNotContains(response, "Private teacher note")

    def test_private_review_is_not_accessible_to_students(self):
        self.owner_client.post(reverse("python_submission_review", args=[self.submission.pk]), self._review_payload("save_draft"))
        response = self.fatima_client.get(reverse("python_review_view", args=[self.submission.pk]))
        self.assertEqual(response.status_code, 404)
        self.assertFalse(ProgrammingReview.objects.get(submission=self.submission).is_published)

    def test_owner_can_disable_peer_sharing_but_student_cannot(self):
        owner_response = self.owner_client.post(reverse("python_peer_sharing_toggle"), {"enabled": "0"})
        self.assertEqual(owner_response.status_code, 302)
        self.assertFalse(SiteConfiguration.current().peer_sharing_enabled)
        student_response = self.sabreen_client.post(reverse("python_peer_sharing_toggle"), {"enabled": "1"})
        self.assertEqual(student_response.status_code, 302)
        self.assertFalse(SiteConfiguration.current().peer_sharing_enabled)

    def test_peer_access_is_revoked_when_owner_disables_sharing(self):
        self.owner_client.post(reverse("python_submission_review", args=[self.submission.pk]), self._review_payload())
        self.owner_client.post(reverse("python_peer_sharing_toggle"), {"enabled": "0"})
        self.assertEqual(self.sabreen_client.get(reverse("python_review_view", args=[self.submission.pk])).status_code, 404)
        self.assertEqual(self.fatima_client.get(reverse("python_review_view", args=[self.submission.pk])).status_code, 200)

    def test_review_rejects_marks_over_question_maximum(self):
        payload = self._review_payload()
        payload[f"marks_awarded_{self.a1.pk}"] = "5.5"
        response = self.owner_client.post(reverse("python_submission_review", args=[self.submission.pk]), payload)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(ProgrammingReview.objects.filter(submission=self.submission, is_published=True).exists())

    def test_student_analytics_only_uses_published_own_reviews(self):
        self.owner_client.post(reverse("python_submission_review", args=[self.submission.pk]), self._review_payload())
        response = self.fatima_client.get(reverse("python_analytics"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Python Fundamentals Test")
        self.assertEqual(len(response.context["result_rows"]), 1)
        peer_response = self.sabreen_client.get(reverse("python_analytics"))
        self.assertEqual(peer_response.status_code, 200)
        self.assertEqual(len(peer_response.context["result_rows"]), 0)
