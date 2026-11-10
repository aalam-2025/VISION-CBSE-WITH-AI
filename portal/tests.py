from decimal import Decimal
from types import SimpleNamespace

from django.test import TestCase

from .models import LoginThrottle, User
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
