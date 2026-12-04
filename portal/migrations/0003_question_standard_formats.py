from django.db import migrations, models


QUESTION_TYPES = [
    ("SINGLE_MCQ", "Single-correct MCQ"),
    ("MULTI_MCQ", "Multiple-correct MCQ"),
    ("ASSERTION_REASON", "Assertion and Reason"),
    ("TRUE_FALSE", "True / False"),
    ("MATCH_COLUMNS", "Match the Columns"),
    ("FILL_BLANK", "Fill in the Blanks"),
    ("ONE_WORD", "One-word Answer"),
    ("VERY_SHORT", "Very Short Answer"),
    ("SHORT", "Short Answer"),
    ("LONG", "Long Answer"),
    ("CASE_BASED", "Case-based Question"),
    ("SOURCE_BASED", "Source-based Question"),
    ("DATA_INTERPRETATION", "Data Interpretation"),
    ("DIAGRAM_BASED", "Diagram-based Question"),
    ("NUMERICAL", "Numerical Answer"),
    ("MATH_EXPRESSION", "Mathematical Expression"),
    ("STEPWISE", "Stepwise Solution"),
    ("CUSTOM", "Custom / Manually Evaluated"),
]


class Migration(migrations.Migration):
    dependencies = [("portal", "0002_siteconfiguration_profile_card_order")]

    operations = [
        migrations.AlterField(
            model_name="question",
            name="question_type",
            field=models.CharField(choices=QUESTION_TYPES, default="SINGLE_MCQ", max_length=20),
        ),
        migrations.AddField(
            model_name="question",
            name="question_data",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name="question",
            name="case_group",
            field=models.CharField(blank=True, max_length=80),
        ),
        migrations.AlterField(
            model_name="examquestion",
            name="question_type",
            field=models.CharField(choices=QUESTION_TYPES, max_length=20),
        ),
        migrations.AddField(
            model_name="examquestion",
            name="question_data",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
