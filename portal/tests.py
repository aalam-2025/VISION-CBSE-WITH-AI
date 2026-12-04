from decimal import Decimal
from types import SimpleNamespace

from django.test import TestCase

from .models import LoginThrottle, Question, User
from .services import auto_grade, clear_login_failures, is_throttled, register_failed_login, throttle_key


def question(**overrides):
    values = {
        "marks": Decimal("2"),
        "negative_marks": Decimal("0"),
        "positive_per_correct_option": Decimal("0"),
        "deduction_per_wrong_option": Decimal("0"),
        "numerical_tolerance": Decimal("0"),
        "evaluation_mode": "AUTO",
        "question_type": "SINGLE_MCQ",
        "correct_answer": {"value": "A"},
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class AutomaticMarkingTests(TestCase):
    def test_single_mcq_wrong_answer_has_no_negative_marks(self):
        marks, manual = auto_grade(question(), {"value": "B"})
        self.assertEqual(marks, Decimal("0"))
        self.assertFalse(manual)

    def test_single_mcq_correct_answer_gets_full_marks(self):
        marks, manual = auto_grade(question(), {"value": "A"})
        self.assertEqual(marks, Decimal("2"))
        self.assertFalse(manual)

    def test_single_mcq_wrong_answer_uses_configured_negative_marks(self):
        marks, manual = auto_grade(question(negative_marks=Decimal("0.5")), {"value": "B"})
        self.assertEqual(marks, Decimal("-0.5"))
        self.assertFalse(manual)

    def test_unanswered_mcq_does_not_receive_negative_marks(self):
        marks, manual = auto_grade(question(negative_marks=Decimal("0.5")), {"value": ""})
        self.assertEqual(marks, Decimal("0"))
        self.assertFalse(manual)

    def test_multi_mcq_partial_marks_and_deduction_are_clamped(self):
        q = question(
            question_type="MULTI_MCQ",
            correct_answer={"values": ["A", "B"]},
            positive_per_correct_option=Decimal("1"),
            deduction_per_wrong_option=Decimal("0.5"),
        )
        marks, manual = auto_grade(q, {"values": ["A", "C"]})
        self.assertEqual(marks, Decimal("0.5"))
        self.assertFalse(manual)

    def test_multi_mcq_never_scores_below_zero(self):
        q = question(
            question_type="MULTI_MCQ",
            correct_answer={"values": ["A"]},
            positive_per_correct_option=Decimal("1"),
            deduction_per_wrong_option=Decimal("2"),
        )
        marks, _ = auto_grade(q, {"values": ["B", "C"]})
        self.assertEqual(marks, Decimal("0"))

    def test_fill_blank_ignores_case_and_extra_spaces(self):
        q = question(question_type="FILL_BLANK", correct_answer={"value": "New Delhi"})
        marks, manual = auto_grade(q, {"value": "  new   delhi "})
        self.assertEqual(marks, Decimal("2"))
        self.assertFalse(manual)

    def test_fill_blank_mismatch_requires_manual_review(self):
        q = question(question_type="FILL_BLANK", correct_answer={"value": "New Delhi"})
        marks, manual = auto_grade(q, {"value": "Delhi"})
        self.assertEqual(marks, Decimal("0"))
        self.assertTrue(manual)

    def test_numerical_tolerance(self):
        q = question(question_type="NUMERICAL", correct_answer={"value": "3.14"}, numerical_tolerance=Decimal("0.01"))
        marks, manual = auto_grade(q, {"value": "3.145"})
        self.assertEqual(marks, Decimal("2"))
        self.assertFalse(manual)

    def test_descriptive_answers_always_require_manual_review(self):
        for qtype in ("VERY_SHORT", "SHORT", "LONG", "CUSTOM"):
            marks, manual = auto_grade(question(question_type=qtype), {"value": "Student response"})
            self.assertEqual(marks, Decimal("0"))
            self.assertTrue(manual)


    def test_true_false_wrong_auto_answer_gets_zero_without_manual_review(self):
        q = question(question_type="TRUE_FALSE", correct_answer={"value": "True"})
        marks, manual = auto_grade(q, {"value": "False"})
        self.assertEqual(marks, Decimal("0"))
        self.assertFalse(manual)

    def test_one_word_wrong_auto_answer_gets_zero_without_manual_review(self):
        q = question(question_type="ONE_WORD", correct_answer={"value": "Oxygen"})
        marks, manual = auto_grade(q, {"value": "Hydrogen"})
        self.assertEqual(marks, Decimal("0"))
        self.assertFalse(manual)

    def test_one_word_can_be_marked_manually(self):
        q = question(question_type="ONE_WORD", evaluation_mode="MANUAL", correct_answer={"value": "Oxygen"})
        _marks, manual = auto_grade(q, {"value": "Oxygen"})
        self.assertTrue(manual)

    def test_match_columns_awards_proportional_marks(self):
        q = question(question_type="MATCH_COLUMNS", correct_answer={"pairs": {"A": "2", "B": "1", "C": "3"}})
        marks, manual = auto_grade(q, {"matches": {"A": "2", "B": "3", "C": "3"}})
        self.assertEqual(marks, Decimal("1.333333333333333333333333333"))
        self.assertFalse(manual)

    def test_multiple_fill_blanks_awards_per_blank(self):
        q = question(question_type="FILL_BLANK", correct_answer={"blanks": ["Delhi", "Yamuna"]})
        marks, manual = auto_grade(q, {"values": ["Delhi", "Ganga"]})
        self.assertEqual(marks, Decimal("1"))
        self.assertFalse(manual)

    def test_math_expression_requires_manual_evaluation(self):
        q = question(question_type="MATH_EXPRESSION", correct_answer={"expression": "2x + 1"})
        marks, manual = auto_grade(q, {"value": "2x+1"})
        self.assertEqual(marks, Decimal("0"))
        self.assertTrue(manual)

    def test_case_based_mcq_uses_its_declared_response_type(self):
        q = question(question_type="CASE_BASED", correct_answer={"value": "B"})
        q.answer_type = "SINGLE_MCQ"
        marks, manual = auto_grade(q, {"value": "B"})
        self.assertEqual(marks, Decimal("2"))
        self.assertFalse(manual)

    def test_case_based_stepwise_response_requires_manual_marking(self):
        q = question(question_type="CASE_BASED", correct_answer={})
        q.answer_type = "STEPWISE"
        marks, manual = auto_grade(q, {"steps": [{"step": 0, "value": "working"}]})
        self.assertEqual(marks, Decimal("0"))
        self.assertTrue(manual)


class AuthenticationPolicyTests(TestCase):
    def test_ten_failures_create_fifteen_minute_lock(self):
        key = throttle_key("profile", "fatima", "127.0.0.1")
        for _ in range(10):
            register_failed_login(key)
        locked, until = is_throttled(key)
        self.assertTrue(locked)
        self.assertIsNotNone(until)
        clear_login_failures(key)
        self.assertFalse(is_throttled(key)[0])

    def test_role_change_updates_django_staff_flags(self):
        user = User.objects.create_user(username="role-test", password="A-long-test-password-123", display_name="Role Test", role="STUDENT")
        self.assertFalse(user.is_staff)
        user.role = "ADMIN"
        user.save(update_fields=["role"])
        user.refresh_from_db()
        self.assertTrue(user.is_staff)
        self.assertFalse(user.is_superuser)


class ProfileCardArrangementTests(TestCase):
    def setUp(self):
        from .models import SiteConfiguration
        self.owner = User.objects.create_user(
            username="aman", password="Test-owner-password-123",
            display_name="Aman Alam", role="OWNER"
        )
        self.fatima = User.objects.create_user(
            username="fatima", password="Test-student-password-123",
            display_name="Fatima Ambreen", role="STUDENT"
        )
        self.sabreen = User.objects.create_user(
            username="sabreen", password="Test-student-password-123",
            display_name="Sabreen Jabeen", role="STUDENT"
        )
        self.config = SiteConfiguration.current()
        session = self.client.session
        session["site_gate_ok"] = True
        session.save()

    def test_saved_order_is_used_on_common_profile_page(self):
        from django.urls import reverse
        self.config.profile_card_order = [self.sabreen.pk, self.owner.pk, self.fatima.pk]
        self.config.save(update_fields=["profile_card_order", "updated_at"])
        response = self.client.get(reverse("profile_select"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertLess(content.index("Sabreen Jabeen"), content.index("Aman Alam"))
        self.assertLess(content.index("Aman Alam"), content.index("Fatima Ambreen"))

    def test_owner_can_save_profile_order(self):
        import json
        from django.urls import reverse
        self.client.force_login(self.owner)
        session = self.client.session
        session["site_gate_ok"] = True
        session.save()
        order = [self.sabreen.pk, self.fatima.pk, self.owner.pk]
        response = self.client.post(reverse("profile_arrangement"), {"profile_order": json.dumps(order)})
        self.assertEqual(response.status_code, 302)
        self.config.refresh_from_db()
        self.assertEqual(self.config.profile_card_order, order)

    def test_student_cannot_change_profile_order(self):
        import json
        from django.urls import reverse
        self.client.force_login(self.fatima)
        session = self.client.session
        session["site_gate_ok"] = True
        session.save()
        order = [self.sabreen.pk, self.fatima.pk, self.owner.pk]
        response = self.client.post(reverse("profile_arrangement"), {"profile_order": json.dumps(order)})
        self.assertEqual(response.status_code, 302)
        self.config.refresh_from_db()
        self.assertEqual(self.config.profile_card_order, [])

    def test_invalid_or_incomplete_order_is_rejected(self):
        import json
        from django.urls import reverse
        self.client.force_login(self.owner)
        session = self.client.session
        session["site_gate_ok"] = True
        session.save()
        response = self.client.post(reverse("profile_arrangement"), {"profile_order": json.dumps([self.owner.pk])})
        self.assertEqual(response.status_code, 302)
        self.config.refresh_from_db()
        self.assertEqual(self.config.profile_card_order, [])


class QuestionBatchCreationTests(TestCase):
    def setUp(self):
        from django.urls import reverse
        self.url = reverse("question_create")
        self.owner = User.objects.create_user(
            username="batch_owner", password="test-password", display_name="Batch Owner", role="OWNER"
        )
        self.client.force_login(self.owner)
        session = self.client.session
        session["site_gate_ok"] = True
        session.save()

    def _question_payload(self, prompt):
        return {
            "action": "add_to_batch",
            "subject": "Science",
            "class_name": "10",
            "chapter": "Chemical Reactions",
            "topic": "Reactions",
            "question_type": "SHORT",
            "text": prompt,
            "passage": "",
            "case_group": "",
            "marks": "2",
            "negative_marks": "0",
            "positive_per_correct_option": "0",
            "deduction_per_wrong_option": "0",
            "evaluation_mode": "MANUAL",
            "numerical_tolerance": "0",
            "options_json": "[]",
            "correct_answer_json": "{}",
            "question_data_json": "{}",
        }

    def test_can_queue_multiple_questions_then_save_them_together(self):
        from django.urls import reverse
        response_one = self.client.post(self.url, self._question_payload("Explain oxidation."))
        self.assertEqual(response_one.status_code, 302)
        response_two = self.client.post(self.url, self._question_payload("Explain reduction."))
        self.assertEqual(response_two.status_code, 302)
        self.assertEqual(Question.objects.count(), 0)

        response_save = self.client.post(self.url, {"action": "save_batch"})
        self.assertEqual(response_save.status_code, 302)
        self.assertEqual(Question.objects.count(), 2)
        self.assertEqual(set(Question.objects.values_list("text", flat=True)), {"Explain oxidation.", "Explain reduction."})
        self.assertNotIn("question_create_batch_v1", self.client.session)
