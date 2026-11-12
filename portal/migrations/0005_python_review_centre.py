# Generated for VISION Python Workspace Phase 2 review centre.
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.core.validators


class Migration(migrations.Migration):
    dependencies = [
        ("portal", "0004_python_workspace"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="siteconfiguration",
            name="peer_sharing_enabled",
            field=models.BooleanField(default=True),
        ),
        migrations.CreateModel(
            name="ProgrammingReview",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("overall_feedback", models.TextField(blank=True)),
                ("private_notes", models.TextField(blank=True)),
                ("overall_adjustment", models.DecimalField(decimal_places=2, default=0, max_digits=7)),
                ("adjustment_reason", models.CharField(blank=True, max_length=500)),
                ("is_published", models.BooleanField(db_index=True, default=False)),
                ("published_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("reviewed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="python_reviews_written", to=settings.AUTH_USER_MODEL)),
                ("submission", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="review", to="portal.programmingsubmission")),
            ],
            options={"ordering": ["-updated_at", "-pk"]},
        ),
        migrations.CreateModel(
            name="ProgrammingAnswerReview",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("marks_awarded", models.DecimalField(decimal_places=2, default=0, max_digits=7)),
                ("feedback", models.TextField(blank=True)),
                ("corrected_code", models.TextField(blank=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("answer", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="teacher_review", to="portal.programminganswer")),
                ("review", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="answer_reviews", to="portal.programmingreview")),
            ],
            options={"ordering": ["answer__question__order", "answer_id"]},
        ),
        migrations.CreateModel(
            name="ProgrammingLineAnnotation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("line_number", models.PositiveIntegerField(validators=[django.core.validators.MinValueValidator(1)])),
                ("comment", models.TextField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("answer_review", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="annotations", to="portal.programminganswerreview")),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="python_line_annotations", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["line_number", "pk"]},
        ),
    ]
