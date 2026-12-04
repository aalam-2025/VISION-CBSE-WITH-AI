import secrets
import os
import uuid
from decimal import Decimal
from django.contrib.auth.models import AbstractUser
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

ROLE_CHOICES = [("OWNER", "Owner"), ("ADMIN", "Creator/Admin"), ("STUDENT", "Student")]
QUESTION_TYPES = [
    # Objective response formats
    ("SINGLE_MCQ", "Single-correct MCQ"),
    ("MULTI_MCQ", "Multiple-correct MCQ"),
    ("ASSERTION_REASON", "Assertion and Reason"),
    ("TRUE_FALSE", "True / False"),
    ("MATCH_COLUMNS", "Match the Columns"),
    ("FILL_BLANK", "Fill in the Blanks"),
    # Written response formats
    ("ONE_WORD", "One-word Answer"),
    ("VERY_SHORT", "Very Short Answer"),
    ("SHORT", "Short Answer"),
    ("LONG", "Long Answer"),
    # Competency / stimulus based formats
    ("CASE_BASED", "Case-based Question"),
    ("SOURCE_BASED", "Source-based Question"),
    ("DATA_INTERPRETATION", "Data Interpretation"),
    ("DIAGRAM_BASED", "Diagram-based Question"),
    # Mathematical / flexible formats
    ("NUMERICAL", "Numerical Answer"),
    ("MATH_EXPRESSION", "Mathematical Expression"),
    ("STEPWISE", "Stepwise Solution"),
    ("CUSTOM", "Custom / Manually Evaluated"),
]
EVALUATION_CHOICES = [("AUTO", "Automatic"), ("MANUAL", "Manual")]

class User(AbstractUser):
    role = models.CharField(max_length=10, choices=ROLE_CHOICES, default="STUDENT")
    display_name = models.CharField(max_length=120)
    profile_picture = models.ImageField(upload_to="profiles/", blank=True, null=True)
    accent_color = models.CharField(max_length=7, default="#7c5cff")
    theme_mode = models.CharField(max_length=10, choices=[("dark", "Dark"), ("light", "Light")], default="dark")
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(null=True, blank=True, db_index=True)

    def __str__(self):
        return self.display_name or self.username

    @property
    def initials(self):
        parts = [p for p in (self.display_name or self.username).split() if p]
        return "".join(p[0] for p in parts[:2]).upper() or "U"

    @property
    def is_creator(self):
        return self.role in {"OWNER", "ADMIN"}

    def save(self, *args, **kwargs):
        if self.role == "OWNER":
            self.is_staff = True
            self.is_superuser = True
        elif self.role == "ADMIN":
            self.is_staff = True
            self.is_superuser = False
        else:
            self.is_staff = False
            self.is_superuser = False
        # Keep Django's built-in admin flags in sync with role changes that use update_fields.
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"is_staff", "is_superuser"}
        super().save(*args, **kwargs)

class SiteConfiguration(models.Model):
    shared_password_hash = models.CharField(max_length=256, blank=True)
    require_uppercase = models.BooleanField(default=False)
    require_lowercase = models.BooleanField(default=False)
    require_number = models.BooleanField(default=False)
    require_special = models.BooleanField(default=False)
    maintenance_mode = models.BooleanField(default=False)
    # Owner-controlled ordering for the common profile-selection page.
    # Stores active User primary keys in the order they should be displayed.
    profile_card_order = models.JSONField(default=list, blank=True)
    # Peer review sharing is enabled by default and can be disabled only by an Owner.
    peer_sharing_enabled = models.BooleanField(default=True)
    maintenance_message = models.CharField(max_length=500, default="VISION CBSE WITH AI is undergoing maintenance. Please try again later.")
    allow_active_exams_during_maintenance = models.BooleanField(default=True)
    site_logo = models.ImageField(upload_to="branding/", blank=True, null=True)
    background_music = models.FileField(upload_to="audio/", blank=True, null=True)
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def current(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

class LoginThrottle(models.Model):
    key = models.CharField(max_length=180, unique=True)
    failed_attempts = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def is_locked(self):
        return bool(self.locked_until and self.locked_until > timezone.now())

class TechnicalError(models.Model):
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    path = models.CharField(max_length=500, blank=True)
    method = models.CharField(max_length=10, blank=True)
    error_type = models.CharField(max_length=160)
    message = models.TextField()
    trace = models.TextField(blank=True)
    resolved = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at"]

class Announcement(models.Model):
    AUDIENCE = [("ALL", "All users"), ("STUDENTS", "Students only"), ("ADMINS", "Creator/Admins only"), ("SELECTED", "Selected users")]
    title = models.CharField(max_length=180)
    body = models.TextField()
    audience = models.CharField(max_length=12, choices=AUDIENCE, default="ALL")
    recipients = models.ManyToManyField(User, blank=True, related_name="targeted_announcements")
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name="announcements_created")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    is_active = models.BooleanField(default=True)

    def visible_to(self, user):
        if self.audience == "ALL": return True
        if self.audience == "STUDENTS": return user.role == "STUDENT"
        if self.audience == "ADMINS": return user.role in {"OWNER", "ADMIN"}
        return self.recipients.filter(pk=user.pk).exists()

class Notification(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="notifications")
    title = models.CharField(max_length=180)
    body = models.TextField(blank=True)
    url = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def is_read(self): return self.read_at is not None

class Question(models.Model):
    subject = models.CharField(max_length=100)
    class_name = models.CharField(max_length=40, blank=True)
    chapter = models.CharField(max_length=120, blank=True)
    topic = models.CharField(max_length=120, blank=True)
    question_type = models.CharField(max_length=20, choices=QUESTION_TYPES, default="SINGLE_MCQ")
    text = models.TextField()
    passage = models.TextField(blank=True)
    image = models.ImageField(upload_to="question-images/", blank=True, null=True)
    options = models.JSONField(default=list, blank=True)
    correct_answer = models.JSONField(default=dict, blank=True)
    question_data = models.JSONField(default=dict, blank=True)
    case_group = models.CharField(max_length=80, blank=True)
    marks = models.DecimalField(max_digits=7, decimal_places=2, default=1)
    negative_marks = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    positive_per_correct_option = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    deduction_per_wrong_option = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    evaluation_mode = models.CharField(max_length=8, choices=EVALUATION_CHOICES, default="AUTO")
    numerical_tolerance = models.DecimalField(max_digits=12, decimal_places=5, default=0)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name="questions_created")
    updated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["subject", "chapter", "topic", "id"]

    @property
    def answer_type(self):
        if self.question_type in {"CASE_BASED", "SOURCE_BASED", "DATA_INTERPRETATION", "DIAGRAM_BASED"}:
            return (self.question_data or {}).get("response_type", "SHORT")
        return self.question_type

    def __str__(self): return self.text[:90]

class QuestionImport(models.Model):
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True)
    source_file = models.FileField(upload_to="imports/")
    original_name = models.CharField(max_length=255)
    preview_items = models.JSONField(default=list)
    status = models.CharField(max_length=12, choices=[("PREVIEW", "Preview"), ("IMPORTED", "Imported"), ("FAILED", "Failed")], default="PREVIEW")
    extraction_notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

class Exam(models.Model):
    AVAILABILITY = [("MANUAL", "Stay available until manually closed"), ("AUTO_ALL", "Close new starts after all selected students submit")]
    STATUS = [("DRAFT", "Draft"), ("PUBLISHED", "Published"), ("ARCHIVED", "Archived")]
    title = models.CharField(max_length=180)
    subject = models.CharField(max_length=100)
    class_name = models.CharField(max_length=40, blank=True)
    description = models.TextField(blank=True)
    instructions = models.TextField(blank=True)
    duration_minutes = models.PositiveIntegerField(default=60, validators=[MinValueValidator(1), MaxValueValidator(600)])
    start_at = models.DateTimeField(default=timezone.now)
    availability_mode = models.CharField(max_length=12, choices=AVAILABILITY, default="MANUAL")
    is_closed = models.BooleanField(default=False)
    status = models.CharField(max_length=12, choices=STATUS, default="DRAFT")
    shuffle_questions = models.BooleanField(default=False)
    shuffle_options = models.BooleanField(default=False)
    results_published = models.BooleanField(default=False)
    passing_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=33)
    grade_ranges = models.JSONField(default=dict, blank=True)
    version = models.PositiveIntegerField(default=1)
    previous_version = models.ForeignKey("self", on_delete=models.SET_NULL, null=True, blank=True, related_name="revised_versions")
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name="exams_created")
    assigned_students = models.ManyToManyField(User, blank=True, related_name="assigned_exams", limit_choices_to={"role": "STUDENT"})
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta: ordering = ["-created_at"]

    @property
    def total_marks(self):
        from django.db.models import Sum
        return self.questions.aggregate(v=Sum("marks"))["v"] or 0

    @property
    def question_count(self): return self.questions.count()

    @property
    def has_started(self): return self.attempts.exists()

class ExamQuestion(models.Model):
    exam = models.ForeignKey(Exam, on_delete=models.CASCADE, related_name="questions")
    source_question = models.ForeignKey(Question, on_delete=models.SET_NULL, null=True, blank=True, related_name="exam_copies")
    section = models.CharField(max_length=120, blank=True)
    order = models.PositiveIntegerField(default=0)
    question_type = models.CharField(max_length=20, choices=QUESTION_TYPES)
    text = models.TextField()
    passage = models.TextField(blank=True)
    image = models.ImageField(upload_to="exam-images/", blank=True, null=True)
    options = models.JSONField(default=list, blank=True)
    correct_answer = models.JSONField(default=dict, blank=True)
    question_data = models.JSONField(default=dict, blank=True)
    marks = models.DecimalField(max_digits=7, decimal_places=2, default=1)
    negative_marks = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    positive_per_correct_option = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    deduction_per_wrong_option = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    evaluation_mode = models.CharField(max_length=8, choices=EVALUATION_CHOICES, default="AUTO")
    numerical_tolerance = models.DecimalField(max_digits=12, decimal_places=5, default=0)
    case_group = models.CharField(max_length=80, blank=True)

    @property
    def answer_type(self):
        if self.question_type in {"CASE_BASED", "SOURCE_BASED", "DATA_INTERPRETATION", "DIAGRAM_BASED"}:
            return (self.question_data or {}).get("response_type", "SHORT")
        return self.question_type

    class Meta: ordering = ["order", "id"]

class ExamGrant(models.Model):
    exam = models.ForeignKey(Exam, on_delete=models.CASCADE, related_name="grants")
    student = models.ForeignKey(User, on_delete=models.CASCADE, related_name="exam_grants")
    extra_attempts = models.PositiveSmallIntegerField(default=0)
    special_access_until = models.DateTimeField(null=True, blank=True)
    granted_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta: unique_together = [("exam", "student")]

class ExamAttempt(models.Model):
    STATUS = [("IN_PROGRESS", "In progress"), ("SUBMITTED", "Submitted"), ("GRADED", "Graded")]
    exam = models.ForeignKey(Exam, on_delete=models.PROTECT, related_name="attempts")
    student = models.ForeignKey(User, on_delete=models.CASCADE, related_name="exam_attempts")
    attempt_number = models.PositiveSmallIntegerField(default=1)
    started_at = models.DateTimeField(default=timezone.now)
    deadline_at = models.DateTimeField()
    submitted_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=STATUS, default="IN_PROGRESS")
    total_awarded = models.DecimalField(max_digits=9, decimal_places=2, default=0)
    evaluated = models.BooleanField(default=False)
    published_override = models.BooleanField(default=False)
    time_spent_seconds = models.PositiveIntegerField(default=0)
    class Meta:
        ordering = ["-started_at"]
        unique_together = [("exam", "student", "attempt_number")]

    @property
    def remaining_seconds(self):
        if self.status != "IN_PROGRESS": return 0
        return max(0, int((self.deadline_at - timezone.now()).total_seconds()))

class ExamAnswer(models.Model):
    attempt = models.ForeignKey(ExamAttempt, on_delete=models.CASCADE, related_name="answers")
    question = models.ForeignKey(ExamQuestion, on_delete=models.PROTECT, related_name="answers")
    answer = models.JSONField(default=dict, blank=True)
    option_order = models.JSONField(default=list, blank=True)
    display_order = models.PositiveIntegerField(default=0)
    is_review = models.BooleanField(default=False)
    visited = models.BooleanField(default=False)
    marks_awarded = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    evaluated = models.BooleanField(default=False)
    feedback = models.TextField(blank=True)
    time_spent_seconds = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        unique_together = [("attempt", "question")]
        ordering = ["display_order", "id"]

class RecheckRequest(models.Model):
    STATUS = [("SUBMITTED", "Submitted"), ("UNDER_REVIEW", "Under Review"), ("MARKS_CHANGED", "Marks Changed"), ("NO_CHANGE", "No Change"), ("REJECTED", "Rejected")]
    attempt = models.ForeignKey(ExamAttempt, on_delete=models.CASCADE, related_name="recheck_requests")
    student = models.ForeignKey(User, on_delete=models.CASCADE)
    status = models.CharField(max_length=16, choices=STATUS, default="SUBMITTED")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    reviewed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="rechecks_reviewed")
    class Meta: ordering = ["-created_at"]

class RecheckItem(models.Model):
    request = models.ForeignKey(RecheckRequest, on_delete=models.CASCADE, related_name="items")
    answer = models.ForeignKey(ExamAnswer, on_delete=models.CASCADE)
    explanation = models.TextField()
    class Meta: unique_together = [("request", "answer")]


class ProgrammingAssignment(models.Model):
    """A multi-question Python assignment, separate from ordinary CBSE exams."""
    STATUS = [
        ("DRAFT", "Draft"),
        ("PUBLISHED", "Published"),
        ("CLOSED", "Closed"),
    ]

    title = models.CharField(max_length=180)
    description = models.TextField(blank=True)
    instructions = models.TextField(blank=True)
    status = models.CharField(max_length=12, choices=STATUS, default="DRAFT", db_index=True)
    start_at = models.DateTimeField(default=timezone.now)
    due_at = models.DateTimeField(null=True, blank=True)
    allow_late_submissions = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="programming_assignments_created",
    )
    assigned_students = models.ManyToManyField(
        User, blank=True, related_name="programming_assignments",
        limit_choices_to={"role": "STUDENT"},
    )
    published_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return self.title

    @property
    def question_count(self):
        return self.questions.count()

    @property
    def total_marks(self):
        return sum((question.marks for question in self.questions.all()), Decimal("0"))

    @property
    def is_available_now(self):
        now = timezone.now()
        return (
            self.status == "PUBLISHED"
            and self.start_at <= now
            and (self.allow_late_submissions or self.due_at is None or self.due_at >= now)
        )


class ProgrammingQuestion(models.Model):
    DIFFICULTY = [
        ("EASY", "Easy"),
        ("MEDIUM", "Medium"),
        ("HARD", "Hard"),
    ]

    assignment = models.ForeignKey(ProgrammingAssignment, on_delete=models.CASCADE, related_name="questions")
    order = models.PositiveIntegerField(default=0)
    title = models.CharField(max_length=180)
    prompt = models.TextField()
    instructions = models.TextField(blank=True)
    topic = models.CharField(max_length=120, blank=True)
    difficulty = models.CharField(max_length=10, choices=DIFFICULTY, default="EASY")
    marks = models.DecimalField(max_digits=7, decimal_places=2, default=1)
    starter_code = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["order", "pk"]

    def __str__(self):
        return f"{self.assignment.title} — {self.title}"


class ProgrammingSubmission(models.Model):
    STATUS = [
        ("DRAFT", "Draft"),
        ("SUBMITTED", "Submitted"),
        ("SUPERSEDED", "Superseded by a newer version"),
    ]

    assignment = models.ForeignKey(ProgrammingAssignment, on_delete=models.CASCADE, related_name="submissions")
    student = models.ForeignKey(User, on_delete=models.CASCADE, related_name="programming_submissions")
    version = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=12, choices=STATUS, default="DRAFT", db_index=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-version", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["assignment", "student", "version"],
                name="uniq_python_submission_version",
            ),
            models.UniqueConstraint(
                fields=["assignment", "student"],
                condition=models.Q(status="DRAFT"),
                name="uniq_active_python_draft",
            ),
        ]

    def __str__(self):
        return f"{self.assignment.title} — {self.student.display_name} — v{self.version}"


class ProgrammingAnswer(models.Model):
    """One student's source-code answer for one programming question/version."""
    submission = models.ForeignKey(ProgrammingSubmission, on_delete=models.CASCADE, related_name="answers")
    question = models.ForeignKey(ProgrammingQuestion, on_delete=models.CASCADE, related_name="student_answers")
    source_code = models.TextField(blank=True)
    uploaded_filename = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["question__order", "question_id"]
        constraints = [
            models.UniqueConstraint(
                fields=["submission", "question"],
                name="uniq_python_answer_per_question",
            ),
        ]

    def __str__(self):
        return f"{self.submission} — {self.question.title}"


class ProgrammingReview(models.Model):
    """Owner-authored evaluation for one immutable student submission version."""
    submission = models.OneToOneField(
        ProgrammingSubmission, on_delete=models.CASCADE, related_name="review"
    )
    overall_feedback = models.TextField(blank=True)
    private_notes = models.TextField(blank=True)
    # The overall result is derived from question marks plus this explicit adjustment.
    overall_adjustment = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    adjustment_reason = models.CharField(max_length=500, blank=True)
    is_published = models.BooleanField(default=False, db_index=True)
    reviewed_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="python_reviews_written"
    )
    published_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-pk"]

    @property
    def question_marks_total(self):
        return sum((item.marks_awarded for item in self.answer_reviews.select_related("answer__question").all()), Decimal("0"))

    @property
    def total_awarded(self):
        return self.question_marks_total + self.overall_adjustment

    @property
    def total_possible(self):
        return self.submission.assignment.total_marks


class ProgrammingAnswerReview(models.Model):
    """Question-level score, teacher feedback and corrected code."""
    review = models.ForeignKey(ProgrammingReview, on_delete=models.CASCADE, related_name="answer_reviews")
    answer = models.OneToOneField(ProgrammingAnswer, on_delete=models.CASCADE, related_name="teacher_review")
    marks_awarded = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    feedback = models.TextField(blank=True)
    corrected_code = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["answer__question__order", "answer_id"]

    def __str__(self):
        return f"Review: {self.answer}"


class ProgrammingLineAnnotation(models.Model):
    """A teacher comment anchored to a line in the student's original source code."""
    answer_review = models.ForeignKey(
        ProgrammingAnswerReview, on_delete=models.CASCADE, related_name="annotations"
    )
    line_number = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    comment = models.TextField()
    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="python_line_annotations"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["line_number", "pk"]

    def __str__(self):
        return f"Line {self.line_number}: {self.comment[:60]}"


# Phase 3 — VISION Messenger and Presence
def chat_attachment_path(instance, filename):
    extension = os.path.splitext(filename)[1].lower()[:12]
    return f"chat-attachments/conversation-{instance.conversation_id}/{uuid.uuid4().hex}{extension}"


class Conversation(models.Model):
    KIND = [("DIRECT", "Personal chat"), ("GROUP", "Group chat")]
    kind = models.CharField(max_length=8, choices=KIND, default="DIRECT", db_index=True)
    name = models.CharField(max_length=120, blank=True)
    direct_key = models.CharField(max_length=48, unique=True, null=True, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="conversations_created")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True, db_index=True)
    last_message_at = models.DateTimeField(null=True, blank=True, db_index=True)
    history_version = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-updated_at", "-pk"]

    def __str__(self):
        return self.name or f"Conversation {self.pk}"


class ConversationMember(models.Model):
    ROLE = [("ADMIN", "Group admin"), ("MEMBER", "Member")]
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="chat_memberships")
    role = models.CharField(max_length=8, choices=ROLE, default="MEMBER")
    is_active = models.BooleanField(default=True, db_index=True)
    joined_at = models.DateTimeField(auto_now_add=True)
    last_read_at = models.DateTimeField(null=True, blank=True)
    # Clear-for-me hides earlier messages only for this member; it does not delete shared files.
    cleared_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["conversation", "user"], name="uniq_chat_conversation_member")]
        ordering = ["joined_at", "pk"]

    def __str__(self):
        return f"{self.user} in {self.conversation}"


class ChatMessage(models.Model):
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="messages")
    sender = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="chat_messages_sent")
    content = models.TextField(blank=True)
    attachment = models.FileField(upload_to=chat_attachment_path, blank=True)
    attachment_name = models.CharField(max_length=255, blank=True)
    reply_to = models.ForeignKey("self", on_delete=models.SET_NULL, null=True, blank=True, related_name="replies")
    is_edited = models.BooleanField(default=False)
    edited_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["created_at", "pk"]
        indexes = [models.Index(fields=["conversation", "id"], name="chat_conv_msg_idx")]

    def __str__(self):
        return f"Message {self.pk} in conversation {self.conversation_id}"


class ChatDelivery(models.Model):
    message = models.ForeignKey(ChatMessage, on_delete=models.CASCADE, related_name="deliveries")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="chat_deliveries")
    delivered_at = models.DateTimeField(null=True, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["message", "user"], name="uniq_chat_message_delivery")]


class ChatReaction(models.Model):
    message = models.ForeignKey(ChatMessage, on_delete=models.CASCADE, related_name="reactions")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="chat_reactions")
    emoji = models.CharField(max_length=12)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["message", "user", "emoji"], name="uniq_chat_message_reaction")]


class ChatTyping(models.Model):
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="typing_statuses")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="chat_typing_statuses")
    updated_at = models.DateTimeField(auto_now=True, db_index=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["conversation", "user"], name="uniq_chat_typing_status")]
