# Generated for the VISION PYTHON WORKSPACE Phase 1.
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


class Migration(migrations.Migration):
    dependencies = [
        ("portal", "0003_question_standard_formats"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="ProgrammingAssignment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(max_length=180)),
                ("description", models.TextField(blank=True)),
                ("instructions", models.TextField(blank=True)),
                ("status", models.CharField(choices=[("DRAFT", "Draft"), ("PUBLISHED", "Published"), ("CLOSED", "Closed")], db_index=True, default="DRAFT", max_length=12)),
                ("start_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("due_at", models.DateTimeField(blank=True, null=True)),
                ("allow_late_submissions", models.BooleanField(default=False)),
                ("published_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("assigned_students", models.ManyToManyField(blank=True, limit_choices_to={"role": "STUDENT"}, related_name="programming_assignments", to=settings.AUTH_USER_MODEL)),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="programming_assignments_created", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["-created_at", "-pk"]},
        ),
        migrations.CreateModel(
            name="ProgrammingQuestion",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("order", models.PositiveIntegerField(default=0)),
                ("title", models.CharField(max_length=180)),
                ("prompt", models.TextField()),
                ("instructions", models.TextField(blank=True)),
                ("topic", models.CharField(blank=True, max_length=120)),
                ("difficulty", models.CharField(choices=[("EASY", "Easy"), ("MEDIUM", "Medium"), ("HARD", "Hard")], default="EASY", max_length=10)),
                ("marks", models.DecimalField(decimal_places=2, default=1, max_digits=7)),
                ("starter_code", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("assignment", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="questions", to="portal.programmingassignment")),
            ],
            options={"ordering": ["order", "pk"]},
        ),
        migrations.CreateModel(
            name="ProgrammingSubmission",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("version", models.PositiveIntegerField(default=1)),
                ("status", models.CharField(choices=[("DRAFT", "Draft"), ("SUBMITTED", "Submitted"), ("SUPERSEDED", "Superseded by a newer version")], db_index=True, default="DRAFT", max_length=12)),
                ("submitted_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("assignment", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="submissions", to="portal.programmingassignment")),
                ("student", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="programming_submissions", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["-version", "-created_at"]},
        ),
        migrations.CreateModel(
            name="ProgrammingAnswer",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("source_code", models.TextField(blank=True)),
                ("uploaded_filename", models.CharField(blank=True, max_length=255)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("question", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="student_answers", to="portal.programmingquestion")),
                ("submission", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="answers", to="portal.programmingsubmission")),
            ],
            options={"ordering": ["question__order", "question_id"]},
        ),
        migrations.AddConstraint(
            model_name="programmingsubmission",
            constraint=models.UniqueConstraint(fields=("assignment", "student", "version"), name="uniq_python_submission_version"),
        ),
        migrations.AddConstraint(
            model_name="programmingsubmission",
            constraint=models.UniqueConstraint(condition=models.Q(("status", "DRAFT")), fields=("assignment", "student"), name="uniq_active_python_draft"),
        ),
        migrations.AddConstraint(
            model_name="programminganswer",
            constraint=models.UniqueConstraint(fields=("submission", "question"), name="uniq_python_answer_per_question"),
        ),
    ]
