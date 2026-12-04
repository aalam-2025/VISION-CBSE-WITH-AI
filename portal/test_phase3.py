import tempfile
from pathlib import Path
from django.core.files import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from .models import (
    User, Conversation, ConversationMember, ChatMessage, ChatDelivery,
    ChatReaction, ChatTyping,
)


class Phase3PresenceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="presence-user", password="test-password-123", role="STUDENT", display_name="Presence User")

    def test_presence_ping_updates_last_seen(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse("presence_ping"))
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertIsNotNone(self.user.last_seen_at)
        self.assertLessEqual((timezone.now() - self.user.last_seen_at).total_seconds(), 5)

    def test_presence_directory_includes_active_profiles(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("presence_directory"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Presence User")


class Phase3MessengerTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="owner", password="test-password-123", role="OWNER", display_name="Aman")
        self.student = User.objects.create_user(username="student", password="test-password-123", role="STUDENT", display_name="Fatima")
        self.peer = User.objects.create_user(username="peer", password="test-password-123", role="STUDENT", display_name="Sabreen")
        self.direct = Conversation.objects.create(kind="DIRECT", direct_key=f"{min(self.owner.pk, self.student.pk)}:{max(self.owner.pk, self.student.pk)}", created_by=self.owner)
        self.owner_member = ConversationMember.objects.create(conversation=self.direct, user=self.owner, role="ADMIN")
        self.student_member = ConversationMember.objects.create(conversation=self.direct, user=self.student, role="ADMIN")

    def test_non_member_cannot_open_or_poll_conversation(self):
        self.client.force_login(self.peer)
        self.assertEqual(self.client.get(reverse("messenger_chat", args=[self.direct.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("chat_poll", args=[self.direct.pk])).status_code, 404)

    def test_personal_message_creates_delivery_and_notification(self):
        self.client.force_login(self.owner)
        response = self.client.post(reverse("send_chat_message", args=[self.direct.pk]), {"content": "Hello Fatima"})
        self.assertEqual(response.status_code, 302)
        message = ChatMessage.objects.get(conversation=self.direct)
        self.assertEqual(message.content, "Hello Fatima")
        self.assertTrue(ChatDelivery.objects.filter(message=message, user=self.student).exists())

    def test_clear_for_me_does_not_delete_shared_messages(self):
        message = ChatMessage.objects.create(conversation=self.direct, sender=self.owner, content="Keep this for the other person")
        self.client.force_login(self.student)
        response = self.client.post(reverse("clear_chat_for_me", args=[self.direct.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(ChatMessage.objects.filter(pk=message.pk).exists())
        self.student_member.refresh_from_db()
        self.assertIsNotNone(self.student_member.cleared_at)

    def test_reset_for_everyone_deletes_messages_and_attachments(self):
        with tempfile.TemporaryDirectory() as media_dir:
            with override_settings(MEDIA_ROOT=media_dir):
                message = ChatMessage.objects.create(
                    conversation=self.direct, sender=self.owner, content="Attachment test",
                    attachment=SimpleUploadedFile("notes.txt", b"test chat attachment", content_type="text/plain"),
                    attachment_name="notes.txt",
                )
                reply = ChatMessage.objects.create(conversation=self.direct, sender=self.student, content="A reply", reply_to=message)
                ChatDelivery.objects.create(message=message, user=self.student)
                ChatReaction.objects.create(message=message, user=self.student, emoji="👍")
                ChatTyping.objects.create(conversation=self.direct, user=self.student)
                stored_name = message.attachment.name
                self.assertTrue(default_storage.exists(stored_name))
                self.client.force_login(self.owner)
                response = self.client.post(reverse("reset_chat_for_everyone", args=[self.direct.pk]), {"confirm_reset": "RESET"})
                self.assertEqual(response.status_code, 302)
                self.assertFalse(ChatMessage.objects.filter(conversation=self.direct).exists())
                self.assertFalse(ChatDelivery.objects.filter(message__conversation=self.direct).exists())
                self.assertFalse(ChatReaction.objects.filter(message__conversation=self.direct).exists())
                self.assertFalse(ChatTyping.objects.filter(conversation=self.direct).exists())
                self.assertFalse(default_storage.exists(stored_name))
                self.direct.refresh_from_db()
                self.assertEqual(self.direct.history_version, 1)

    def test_reaction_can_be_toggled(self):
        message = ChatMessage.objects.create(conversation=self.direct, sender=self.owner, content="React to this")
        self.client.force_login(self.student)
        url = reverse("react_chat_message", args=[self.direct.pk, message.pk])
        self.assertEqual(self.client.post(url, {"emoji": "👍"}).status_code, 302)
        self.assertTrue(ChatReaction.objects.filter(message=message, user=self.student, emoji="👍").exists())
        self.client.post(url, {"emoji": "👍"})
        self.assertFalse(ChatReaction.objects.filter(message=message, user=self.student, emoji="👍").exists())

    def test_owner_can_reset_group_without_being_a_member(self):
        group = Conversation.objects.create(kind="GROUP", name="Owner Storage Reset", created_by=self.student)
        ConversationMember.objects.create(conversation=group, user=self.student, role="ADMIN")
        ChatMessage.objects.create(conversation=group, sender=self.student, content="Remove this")
        self.client.force_login(self.owner)
        response = self.client.post(reverse("reset_chat_for_everyone", args=[group.pk]), {"confirm_reset": "RESET"})
        self.assertRedirects(response, reverse("chat_storage"))
        self.assertFalse(ChatMessage.objects.filter(conversation=group).exists())

    def test_group_member_cannot_reset_for_everyone(self):
        group = Conversation.objects.create(kind="GROUP", name="Study Group", created_by=self.owner)
        ConversationMember.objects.create(conversation=group, user=self.owner, role="ADMIN")
        ConversationMember.objects.create(conversation=group, user=self.student, role="MEMBER")
        ChatMessage.objects.create(conversation=group, sender=self.owner, content="Group message")
        self.client.force_login(self.student)
        response = self.client.post(reverse("reset_chat_for_everyone", args=[group.pk]), {"confirm_reset": "RESET"})
        self.assertEqual(response.status_code, 403)
        self.assertTrue(ChatMessage.objects.filter(conversation=group).exists())

    def test_group_admin_can_add_members(self):
        group = Conversation.objects.create(kind="GROUP", name="Study Group", created_by=self.owner)
        ConversationMember.objects.create(conversation=group, user=self.owner, role="ADMIN")
        self.client.force_login(self.owner)
        response = self.client.post(reverse("add_group_members", args=[group.pk]), {"members": [self.student.pk, self.peer.pk]})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ConversationMember.objects.filter(conversation=group, is_active=True).count(), 3)

    def test_sender_can_edit_own_message_within_window(self):
        message = ChatMessage.objects.create(conversation=self.direct, sender=self.owner, content="Original")
        self.client.force_login(self.owner)
        response = self.client.post(reverse("edit_chat_message", args=[self.direct.pk, message.pk]), {"content": "Edited"})
        self.assertEqual(response.status_code, 302)
        message.refresh_from_db()
        self.assertEqual(message.content, "Edited")
        self.assertTrue(message.is_edited)


class Phase3QuestionBatchRouteTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(username="creator", password="test-password-123", role="ADMIN", display_name="Creator")

    def test_add_question_view_is_available_to_creator(self):
        from .models import Exam
        exam = Exam.objects.create(title="Batch Test", subject="Mathematics", created_by=self.admin)
        self.client.force_login(self.admin)
        response = self.client.get(reverse("exam_add_question", args=[exam.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Add Next Question")

    def test_exam_question_batch_requires_explicit_save(self):
        from .models import Exam, ExamQuestion
        import json
        exam = Exam.objects.create(title="Batch Test", subject="Mathematics", created_by=self.admin)
        self.client.force_login(self.admin)
        payload = {
            "action": "custom", "section": "Section A", "question_type": "SINGLE_MCQ",
            "text": "Which number is even?", "marks": "2", "negative_marks": "0",
            "positive_per_correct_option": "0", "deduction_per_wrong_option": "0",
            "evaluation_mode": "AUTO", "numerical_tolerance": "0",
            "options_json": json.dumps([{"key": "A", "text": "3"}, {"key": "B", "text": "4"}]),
            "correct_answer_json": json.dumps({"value": "B"}),
            "question_data_json": json.dumps({"schema_version": 2}),
        }
        response = self.client.post(reverse("exam_add_question", args=[exam.pk]), payload)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ExamQuestion.objects.filter(exam=exam).count(), 0)
        key = f"exam_question_batch_v1_{self.admin.pk}_{exam.pk}"
        self.assertEqual(len(self.client.session.get(key, [])), 1)
        response = self.client.post(reverse("exam_add_question", args=[exam.pk]), {"action": "save_exam_batch"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ExamQuestion.objects.filter(exam=exam).count(), 1)
