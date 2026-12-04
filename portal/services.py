import csv
import hashlib
import io
import json
import re
import zipfile
from decimal import Decimal, InvalidOperation
from datetime import timedelta

from django.contrib.auth.hashers import check_password
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from .models import (
    LoginThrottle, SiteConfiguration, Exam, ExamAttempt, ExamAnswer,
    ExamQuestion, Notification, User, TechnicalError,
)

LOCK_AFTER = 10
LOCK_MINUTES = 15

def throttle_key(kind, identity, ip=""):
    raw = f"{kind}:{identity}:{ip}".lower().encode("utf-8", "ignore")
    return hashlib.sha256(raw).hexdigest()

def is_throttled(key):
    obj = LoginThrottle.objects.filter(key=key).first()
    if obj is None:
        return False, None
    return obj.is_locked, obj.locked_until

def register_failed_login(key):
    obj, _ = LoginThrottle.objects.get_or_create(key=key)
    if obj.locked_until and obj.locked_until <= timezone.now():
        obj.failed_attempts = 0
        obj.locked_until = None
    obj.failed_attempts += 1
    if obj.failed_attempts >= LOCK_AFTER:
        obj.locked_until = timezone.now() + timedelta(minutes=LOCK_MINUTES)
        obj.failed_attempts = 0
    obj.save()
    return obj

def clear_login_failures(key):
    LoginThrottle.objects.filter(key=key).delete()

def notify_user(user, title, body="", url=""):
    return Notification.objects.create(user=user, title=title, body=body, url=url)

def notify_role_or_users(title, body, audience="ALL", users=None, url=""):
    qs = User.objects.filter(is_active=True)
    if audience == "STUDENTS": qs = qs.filter(role="STUDENT")
    elif audience == "ADMINS": qs = qs.filter(role__in=["OWNER", "ADMIN"])
    elif audience == "SELECTED": qs = qs.filter(pk__in=[u.pk for u in (users or [])])
    for user in qs.iterator(): notify_user(user, title, body, url)

def normalise_answer(value):
    if value is None: return ""
    if isinstance(value, list): return "|".join(normalise_answer(v) for v in value)
    if isinstance(value, dict):
        if "values" in value: return normalise_answer(value["values"])
        if "value" in value: return normalise_answer(value["value"])
        return json.dumps(value, sort_keys=True, ensure_ascii=False)
    return re.sub(r"\s+", " ", str(value)).strip().casefold()

def decimal_value(value, default=Decimal("0")):
    try: return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError): return default

def auto_grade(question, student_answer):
    """Return (marks, needs_manual_review) for the question's standard response format."""
    maximum = decimal_value(question.marks)
    if question.evaluation_mode == "MANUAL":
        return Decimal("0"), True

    qtype = getattr(question, "answer_type", question.question_type)
    expected = question.correct_answer or {}
    student_answer = student_answer if isinstance(student_answer, (dict, list, str, int, float)) else {}

    def wrong_objective_score(actual_value):
        # A blank response is unanswered, not incorrect. Configured negative
        # marks apply only to an attempted objective/exact-answer response.
        if not normalise_answer(actual_value):
            return Decimal("0")
        return -max(Decimal("0"), decimal_value(question.negative_marks))
    if qtype == "MULTI_MCQ":
        correct = set(expected.get("values", [])) if isinstance(expected, dict) else set(expected if isinstance(expected, list) else [])
        selected = set(student_answer.get("values", [])) if isinstance(student_answer, dict) else set(student_answer if isinstance(student_answer, list) else [])
        if not correct:
            return Decimal("0"), True
        correct_hits = len(correct & selected)
        wrong_hits = len(selected - correct)
        positive = decimal_value(question.positive_per_correct_option)
        deduction = decimal_value(question.deduction_per_wrong_option)
        if positive == 0:
            positive = maximum / Decimal(len(correct))
        score = positive * correct_hits - deduction * wrong_hits
        return max(Decimal("0"), min(maximum, score)), False

    if qtype == "MATCH_COLUMNS":
        pairs = expected.get("pairs", {}) if isinstance(expected, dict) else {}
        matches = student_answer.get("matches", {}) if isinstance(student_answer, dict) else {}
        if not isinstance(pairs, dict) or not pairs:
            return Decimal("0"), True
        each = maximum / Decimal(len(pairs))
        awarded = sum((each for key, value in pairs.items() if str(matches.get(key, "")) == str(value)), Decimal("0"))
        return min(maximum, awarded), False

    if qtype == "FILL_BLANK":
        expected_blanks = expected.get("blanks") if isinstance(expected, dict) else None
        actual_blanks = student_answer.get("values") if isinstance(student_answer, dict) else None
        if expected_blanks is not None:
            if not isinstance(actual_blanks, list) or len(actual_blanks) != len(expected_blanks) or not expected_blanks:
                return Decimal("0"), False
            each = maximum / Decimal(len(expected_blanks))
            awarded = sum((each for exp, act in zip(expected_blanks, actual_blanks) if normalise_answer(exp) == normalise_answer(act)), Decimal("0"))
            return min(maximum, awarded), False
        # Backwards compatibility for older single-blank questions.
        expected_value = expected.get("value", "") if isinstance(expected, dict) else expected
        if isinstance(student_answer, dict):
            actual = student_answer.get("value", "")
            if not actual and isinstance(student_answer.get("values"), list):
                actual = student_answer["values"][0] if student_answer["values"] else ""
        else:
            actual = student_answer
        if normalise_answer(expected_value) == normalise_answer(actual):
            return maximum, False
        return Decimal("0"), True

    if qtype == "NUMERICAL":
        expected_value = expected.get("value", "") if isinstance(expected, dict) else expected
        actual = student_answer.get("value", "") if isinstance(student_answer, dict) else student_answer
        try:
            diff = abs(Decimal(str(expected_value)) - Decimal(str(actual)))
            if diff <= decimal_value(question.numerical_tolerance):
                return maximum, False
            return Decimal("0"), False
        except (InvalidOperation, ValueError, TypeError):
            return Decimal("0"), False

    if qtype in {"VERY_SHORT", "SHORT", "LONG", "CUSTOM", "STEPWISE", "MATH_EXPRESSION"}:
        return Decimal("0"), True

    if qtype == "ONE_WORD":
        expected_value = expected.get("value", "") if isinstance(expected, dict) else expected
        actual = student_answer.get("value", "") if isinstance(student_answer, dict) else student_answer
        if normalise_answer(expected_value) == normalise_answer(actual):
            return maximum, False
        return wrong_objective_score(actual), False

    if qtype == "TRUE_FALSE":
        expected_value = expected.get("value", "") if isinstance(expected, dict) else expected
        actual = student_answer.get("value", "") if isinstance(student_answer, dict) else student_answer
        if normalise_answer(expected_value) == normalise_answer(actual):
            return maximum, False
        return wrong_objective_score(actual), False

    # Single MCQ and Assertion–Reason use a key such as A, B, C or D.
    if qtype in {"SINGLE_MCQ", "ASSERTION_REASON"}:
        expected_value = expected.get("value", "") if isinstance(expected, dict) else expected
        actual = student_answer.get("value", "") if isinstance(student_answer, dict) else student_answer
        if normalise_answer(expected_value) == normalise_answer(actual):
            return maximum, False
        return wrong_objective_score(actual), False

    return Decimal("0"), True

@transaction.atomic
def submit_attempt(attempt, force=False):
    attempt = ExamAttempt.objects.select_for_update().get(pk=attempt.pk)
    if attempt.status != "IN_PROGRESS": return attempt
    if timezone.now() < attempt.deadline_at and not force:
        return attempt
    total = Decimal("0")
    all_evaluated = True
    for answer in attempt.answers.select_related("question"):
        question = answer.question
        score, needs_manual = auto_grade(question, answer.answer)
        if needs_manual:
            answer.evaluated = False
            all_evaluated = False
        else:
            answer.marks_awarded = score
            answer.evaluated = True
        answer.save(update_fields=["marks_awarded", "evaluated", "updated_at"])
        total += decimal_value(answer.marks_awarded)
    attempt.status = "SUBMITTED"
    attempt.submitted_at = timezone.now()
    attempt.total_awarded = total
    attempt.evaluated = all_evaluated
    attempt.time_spent_seconds = max(0, int((attempt.submitted_at - attempt.started_at).total_seconds()))
    attempt.save()
    exam = attempt.exam
    if exam.availability_mode == "AUTO_ALL":
        assigned_ids = set(exam.assigned_students.filter(is_active=True).values_list("id", flat=True))
        submitted_ids = set(exam.attempts.filter(status__in=["SUBMITTED", "GRADED"]).values_list("student_id", flat=True))
        if assigned_ids and assigned_ids.issubset(submitted_ids):
            exam.is_closed = True
            exam.save(update_fields=["is_closed", "updated_at"])
    return attempt

def create_attempt(exam, student):
    from .models import ExamGrant
    now = timezone.now()
    active = ExamAttempt.objects.filter(exam=exam, student=student, status="IN_PROGRESS").first()
    if active:
        return active
    if exam.status != "PUBLISHED" or exam.is_closed:
        raise ValueError("This examination is not accepting new attempts.")
    if now < exam.start_at:
        raise ValueError("This examination has not started yet.")
    if not exam.assigned_students.filter(pk=student.pk).exists():
        raise ValueError("You have not been assigned this examination.")
    grant = ExamGrant.objects.filter(exam=exam, student=student).first()
    if grant and grant.special_access_until and now > grant.special_access_until:
        raise ValueError("Your special access window has expired.")
    attempt_count = ExamAttempt.objects.filter(exam=exam, student=student).count()
    allowed = 1 + (grant.extra_attempts if grant else 0)
    if attempt_count >= allowed:
        raise ValueError("You have already used your permitted attempt(s).")
    attempt = ExamAttempt.objects.create(
        exam=exam, student=student, attempt_number=attempt_count + 1,
        deadline_at=now + timedelta(minutes=exam.duration_minutes),
    )
    questions = list(exam.questions.all())
    if exam.shuffle_questions:
        import random
        # Keep case-study groups together; shuffle blocks, not individual linked items.
        groups = {}
        for q in questions:
            key = q.case_group or f"single-{q.pk}"
            groups.setdefault(key, []).append(q)
        blocks = list(groups.values())
        random.shuffle(blocks)
        questions = [q for block in blocks for q in block]
    import random
    for index, q in enumerate(questions, 1):
        option_order = [str(o.get("key", i)) for i, o in enumerate(q.options or []) if isinstance(o, dict)]
        if exam.shuffle_options:
            random.shuffle(option_order)
        ExamAnswer.objects.create(attempt=attempt, question=q, display_order=index-1, option_order=option_order, visited=(index == 1))
    return attempt

def extract_import(file_obj, filename):
    """Extract an editable first-pass preview. Human review is always required."""
    ext = filename.rsplit(".", 1)[-1].lower()
    raw = file_obj.read()
    items = []
    notes = "Review and correct every question before importing. Complex layouts, scanned pages and embedded diagrams may need manual repair."
    if ext == "csv":
        text = raw.decode("utf-8-sig", errors="replace")
        rows = list(csv.DictReader(io.StringIO(text)))
        for row in rows:
            items.append({
                "subject": row.get("subject", ""), "class_name": row.get("class", row.get("class_name", "")),
                "chapter": row.get("chapter", ""), "topic": row.get("topic", ""),
                "question_type": row.get("question_type", "SINGLE_MCQ"), "text": row.get("question_text", row.get("text", "")),
                "options": row.get("options", "[]"), "correct_answer": row.get("correct_answer", "{}"),
                "question_data": row.get("question_data", "{}"), "passage": row.get("passage", ""),
                "case_group": row.get("case_group", ""), "marks": row.get("marks", "1"),
            })
    elif ext in {"xlsx", "xls"}:
        if ext == "xlsx":
            from openpyxl import load_workbook
            wb = load_workbook(io.BytesIO(raw), data_only=True, read_only=True)
            ws = wb.active
            rows = list(ws.iter_rows(values_only=True))
            if rows:
                headers = [str(v or "").strip().lower() for v in rows[0]]
                for row in rows[1:]:
                    record = {headers[i]: (row[i] if i < len(row) else "") for i in range(len(headers))}
                    items.append({"subject": str(record.get("subject", "")), "class_name": str(record.get("class", record.get("class_name", ""))), "chapter": str(record.get("chapter", "")), "topic": str(record.get("topic", "")), "question_type": str(record.get("question_type", "SINGLE_MCQ")), "text": str(record.get("question_text", record.get("text", ""))), "options": record.get("options", "[]"), "correct_answer": record.get("correct_answer", "{}"), "question_data": record.get("question_data", "{}"), "passage": record.get("passage", ""), "case_group": record.get("case_group", ""), "marks": str(record.get("marks", "1"))})
        else:
            import xlrd
            wb = xlrd.open_workbook(file_contents=raw)
            ws = wb.sheet_by_index(0)
            headers = [str(ws.cell_value(0, c)).strip().lower() for c in range(ws.ncols)] if ws.nrows else []
            for r in range(1, ws.nrows):
                rec = {headers[c]: ws.cell_value(r, c) for c in range(min(ws.ncols, len(headers)))}
                items.append({"subject": str(rec.get("subject", "")), "class_name": str(rec.get("class", rec.get("class_name", ""))), "chapter": str(rec.get("chapter", "")), "topic": str(rec.get("topic", "")), "question_type": str(rec.get("question_type", "SINGLE_MCQ")), "text": str(rec.get("question_text", rec.get("text", ""))), "options": rec.get("options", "[]"), "correct_answer": rec.get("correct_answer", "{}"), "question_data": rec.get("question_data", "{}"), "passage": rec.get("passage", ""), "case_group": rec.get("case_group", ""), "marks": str(rec.get("marks", "1"))})
    elif ext == "docx":
        from docx import Document
        doc = Document(io.BytesIO(raw))
        blocks = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        for row in doc.tables:
            blocks.extend(" | ".join(c.text.strip() for c in r.cells) for r in row.rows)
        items = [{"subject": "", "class_name": "", "chapter": "", "topic": "", "question_type": "CUSTOM", "text": block, "options": "[]", "correct_answer": "{}", "question_data": "{}", "marks": "1"} for block in blocks]
    elif ext == "pdf":
        import fitz
        doc = fitz.open(stream=raw, filetype="pdf")
        blocks = []
        for page in doc:
            text = page.get_text("text")
            blocks.extend([b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()])
        items = [{"subject": "", "class_name": "", "chapter": "", "topic": "", "question_type": "CUSTOM", "text": block, "options": "[]", "correct_answer": "{}", "question_data": "{}", "marks": "1"} for block in blocks]
    else:
        raise ValueError("This file type is not a question import format.")
    if not items: notes += " No structured questions could be extracted; use the preview to add/correct rows manually."
    return items[:500], notes
