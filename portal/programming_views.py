import logging
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .decorators import creator_required, owner_required, student_required
from .models import (
    Notification, ProgrammingAnswer, ProgrammingAnswerReview, ProgrammingAssignment,
    ProgrammingLineAnnotation, ProgrammingQuestion, ProgrammingReview,
    ProgrammingSubmission, SiteConfiguration, User,
)
from .programming_forms import ProgrammingAssignmentForm, ProgrammingQuestionFormSet


logger = logging.getLogger(__name__)
MAX_SOURCE_CODE_CHARS = 150_000
MAX_PY_FILE_BYTES = 256 * 1024


def _assignment_can_accept_work(assignment):
    if assignment.status != "PUBLISHED" or assignment.start_at > timezone.now():
        return False
    if assignment.due_at and assignment.due_at < timezone.now() and not assignment.allow_late_submissions:
        return False
    return True


def _get_or_create_draft(assignment, student):
    """Return the one editable draft; make a new version only when needed."""
    draft = ProgrammingSubmission.objects.filter(
        assignment=assignment, student=student, status="DRAFT"
    ).first()
    if draft:
        return draft

    latest = ProgrammingSubmission.objects.filter(
        assignment=assignment, student=student
    ).order_by("-version").first()
    next_version = (latest.version + 1) if latest else 1
    try:
        with transaction.atomic():
            return ProgrammingSubmission.objects.create(
                assignment=assignment, student=student, version=next_version, status="DRAFT"
            )
    except IntegrityError:
        # A second tab/request may have created the draft at the same time.
        return ProgrammingSubmission.objects.get(
            assignment=assignment, student=student, status="DRAFT"
        )


def _student_latest_submission(assignment, student):
    return ProgrammingSubmission.objects.filter(
        assignment=assignment, student=student
    ).order_by("-version", "-created_at").first()


@login_required
def python_workspace_home(request):
    """Role-aware landing page for the separate Python Programming workspace."""
    if request.user.role in {"OWNER", "ADMIN"}:
        assignments = ProgrammingAssignment.objects.filter(created_by=request.user).annotate(
            workspace_question_count=Count("questions", distinct=True),
            workspace_submission_count=Count("submissions", distinct=True),
        ).order_by("-updated_at")
        pending_count = ProgrammingSubmission.objects.filter(
            assignment__created_by=request.user, status="SUBMITTED"
        ).filter(Q(review__isnull=True) | Q(review__is_published=False)).count()
        return render(request, "portal/python_workspace_owner.html", {
            "assignments": assignments[:30],
            "assignment_count": assignments.count(),
            "pending_count": pending_count,
            "student_count": User.objects.filter(role="STUDENT", is_active=True).count(),
            "peer_sharing_enabled": SiteConfiguration.current().peer_sharing_enabled,
        })

    assignments = ProgrammingAssignment.objects.filter(
        assigned_students=request.user, status__in=["PUBLISHED", "CLOSED"]
    ).prefetch_related("questions").order_by("-published_at", "-created_at")
    assignment_rows = []
    for assignment in assignments[:50]:
        assignment.latest_submission = _student_latest_submission(assignment, request.user)
        assignment_rows.append(assignment)
    visible_reviews = ProgrammingReview.objects.filter(
        submission__student=request.user, is_published=True
    ).count()
    return render(request, "portal/python_workspace_student.html", {
        "assignments": assignment_rows,
        "active_count": sum(1 for item in assignment_rows if item.is_available_now),
        "visible_reviews": visible_reviews,
    })


@creator_required
def python_assignment_create(request):
    if request.method == "POST":
        form = ProgrammingAssignmentForm(request.POST)
        question_formset = ProgrammingQuestionFormSet(request.POST, prefix="questions")
        form_valid = form.is_valid()
        questions_valid = question_formset.is_valid()
        nonempty_forms = []
        if questions_valid:
            for question_form in question_formset.forms:
                data = getattr(question_form, "cleaned_data", {})
                if data and not data.get("DELETE") and data.get("title") and data.get("prompt"):
                    nonempty_forms.append(question_form)
        if form_valid and questions_valid and nonempty_forms:
            with transaction.atomic():
                assignment = form.save(commit=False)
                assignment.created_by = request.user
                assignment.status = "DRAFT"
                assignment.save()
                form.save_m2m()
                for order, question_form in enumerate(nonempty_forms, start=1):
                    question = question_form.save(commit=False)
                    question.assignment = assignment
                    question.order = order
                    question.save()
            messages.success(request, "Python assignment created as a draft. Review it, then publish it to the selected students.")
            return redirect("python_assignment_detail", pk=assignment.pk)
        if form_valid and questions_valid and not nonempty_forms:
            messages.error(request, "Add at least one complete programming question before saving the assignment.")
    else:
        form = ProgrammingAssignmentForm()
        question_formset = ProgrammingQuestionFormSet(prefix="questions")

    return render(request, "portal/python_assignment_form.html", {
        "form": form,
        "question_formset": question_formset,
        "title": "Create Python assignment",
    })


@creator_required
def python_assignment_detail(request, pk):
    assignment = get_object_or_404(
        ProgrammingAssignment.objects.prefetch_related("questions", "assigned_students"),
        pk=pk, created_by=request.user,
    )
    submissions = assignment.submissions.select_related("student").prefetch_related("answers").order_by("student__display_name", "-version")
    latest_by_student = {}
    for submission in submissions:
        latest_by_student.setdefault(submission.student_id, submission)
    return render(request, "portal/python_assignment_detail.html", {
        "assignment": assignment,
        "submissions": submissions,
        "latest_by_student": latest_by_student,
    })


@creator_required
@require_POST
def python_assignment_publish(request, pk):
    assignment = get_object_or_404(ProgrammingAssignment, pk=pk, created_by=request.user)
    if assignment.status != "DRAFT":
        messages.warning(request, "Only a draft programming assignment can be published.")
        return redirect("python_assignment_detail", pk=pk)
    if not assignment.questions.exists():
        messages.error(request, "Add at least one programming question before publishing.")
        return redirect("python_assignment_detail", pk=pk)
    recipients = list(assignment.assigned_students.filter(role="STUDENT", is_active=True))
    if not recipients:
        messages.error(request, "Select at least one active student before publishing.")
        return redirect("python_assignment_detail", pk=pk)

    assignment.status = "PUBLISHED"
    assignment.published_at = timezone.now()
    assignment.save(update_fields=["status", "published_at", "updated_at"])
    target_url = reverse("python_assignment_student", kwargs={"pk": assignment.pk})
    Notification.objects.bulk_create([
        Notification(
            user=student,
            title="New Python Programming assignment",
            body=f'{assignment.title} is ready. Open Python Programming to read the questions and submit your code.',
            url=target_url,
        )
        for student in recipients
    ])
    messages.success(request, f"Published to {len(recipients)} student(s). Notifications have been added to their website dashboards.")
    return redirect("python_assignment_detail", pk=pk)


@creator_required
@require_POST
def python_assignment_close(request, pk):
    assignment = get_object_or_404(ProgrammingAssignment, pk=pk, created_by=request.user)
    if assignment.status == "PUBLISHED":
        assignment.status = "CLOSED"
        assignment.save(update_fields=["status", "updated_at"])
        messages.success(request, "The Python assignment is now closed. Students can still view their submission history.")
    return redirect("python_assignment_detail", pk=pk)


@student_required
def python_assignment_student(request, pk):
    assignment = get_object_or_404(
        ProgrammingAssignment.objects.prefetch_related("questions"),
        pk=pk, assigned_students=request.user, status__in=["PUBLISHED", "CLOSED"],
    )
    accepting_work = _assignment_can_accept_work(assignment)
    latest = _student_latest_submission(assignment, request.user)
    if latest is None and accepting_work:
        latest = _get_or_create_draft(assignment, request.user)

    history = list(ProgrammingSubmission.objects.filter(
        assignment=assignment, student=request.user
    ).prefetch_related("answers").order_by("-version"))
    selected_submission = latest
    requested_version = request.GET.get("version", "").strip()
    if requested_version.isdigit():
        selected_submission = next((item for item in history if item.version == int(requested_version)), None)
        if selected_submission is None:
            selected_submission = latest
    is_latest_version = bool(latest and selected_submission and latest.pk == selected_submission.pk)

    answers_by_question = {}
    if selected_submission:
        answers_by_question = {
            answer.question_id: answer for answer in selected_submission.answers.all()
        }
    questions = list(assignment.questions.all())
    for question in questions:
        question.student_answer = answers_by_question.get(question.pk)
    can_edit = bool(accepting_work and is_latest_version and selected_submission and selected_submission.status == "DRAFT")
    can_start_revision = bool(accepting_work and is_latest_version and selected_submission and selected_submission.status == "SUBMITTED")
    site_config = SiteConfiguration.current()
    peer_reviews = ProgrammingReview.objects.filter(
        submission__assignment=assignment,
        submission__student__in=assignment.assigned_students.all(),
        submission__status__in=["SUBMITTED", "SUPERSEDED"],
        is_published=True,
    ).exclude(submission__student=request.user).select_related(
        "submission__student", "submission__assignment"
    ).order_by("submission__student__display_name", "-submission__version") if site_config.peer_sharing_enabled else ProgrammingReview.objects.none()
    own_published_reviews = ProgrammingReview.objects.filter(
        submission__assignment=assignment, submission__student=request.user, is_published=True
    ).select_related("submission").order_by("-submission__version")
    return render(request, "portal/python_assignment_student.html", {
        "assignment": assignment,
        "questions": questions,
        "submission": selected_submission,
        "latest_submission": latest,
        "submission_history": history,
        "can_edit": can_edit,
        "can_start_revision": can_start_revision,
        "is_latest_version": is_latest_version,
        "answered_count": sum(1 for answer in answers_by_question.values() if answer.source_code.strip()),
        "peer_reviews": peer_reviews,
        "own_published_reviews": own_published_reviews,
        "peer_sharing_enabled": site_config.peer_sharing_enabled,
    })


@student_required
@require_POST
def python_submission_revision(request, pk):
    assignment = get_object_or_404(
        ProgrammingAssignment, pk=pk, assigned_students=request.user, status="PUBLISHED"
    )
    if not _assignment_can_accept_work(assignment):
        messages.error(request, "This assignment is no longer accepting revisions.")
        return redirect("python_assignment_student", pk=pk)
    latest = _student_latest_submission(assignment, request.user)
    if not latest or latest.status != "SUBMITTED":
        messages.error(request, "A new version can be started after a previous version has been submitted.")
        return redirect("python_assignment_student", pk=pk)

    with transaction.atomic():
        draft = _get_or_create_draft(assignment, request.user)
        if draft.version == latest.version + 1 and not draft.answers.exists():
            for old_answer in latest.answers.select_related("question"):
                ProgrammingAnswer.objects.create(
                    submission=draft,
                    question=old_answer.question,
                    source_code=old_answer.source_code,
                    uploaded_filename=old_answer.uploaded_filename,
                )
    messages.success(request, f"Revision version {draft.version} is ready. Your previous submission has been preserved.")
    return redirect("python_assignment_student", pk=pk)


@student_required
@require_POST
def python_answer_save(request, submission_pk, question_pk):
    submission = get_object_or_404(
        ProgrammingSubmission.objects.select_related("assignment"),
        pk=submission_pk, student=request.user,
    )
    # A delayed autosave arriving after Submit is a normal client race, not a 404.
    if submission.status != "DRAFT":
        return JsonResponse({"saved": False, "submitted": True, "error": "This submission is already submitted."}, status=409)
    question = ProgrammingQuestion.objects.filter(pk=question_pk, assignment=submission.assignment).first()
    if question is None:
        return JsonResponse({"saved": False, "error": "This question does not belong to the assignment."}, status=400)
    if not _assignment_can_accept_work(submission.assignment):
        return JsonResponse({"saved": False, "error": "This assignment is no longer accepting code."}, status=409)
    source_code = request.POST.get("source_code", "")
    if len(source_code) > MAX_SOURCE_CODE_CHARS:
        return JsonResponse({"saved": False, "error": "This answer is too large. Please keep each program under 150,000 characters."}, status=413)
    filename = request.POST.get("uploaded_filename", "").strip()
    if filename and ("/" in filename or "\\" in filename or not filename.lower().endswith(".py")):
        filename = ""
    answer, _ = ProgrammingAnswer.objects.update_or_create(
        submission=submission,
        question=question,
        defaults={"source_code": source_code, "uploaded_filename": filename[:255]},
    )
    return JsonResponse({"saved": True, "updated_at": answer.updated_at.isoformat()})


@student_required
@require_POST
def python_submission_submit(request, pk):
    submission = get_object_or_404(
        ProgrammingSubmission.objects.select_related("assignment"),
        pk=pk, student=request.user,
    )
    assignment = submission.assignment
    if submission.status != "DRAFT":
        messages.info(request, "This version has already been submitted. Your saved submission history is unchanged.")
        return redirect("python_assignment_student", pk=assignment.pk)
    if not _assignment_can_accept_work(assignment):
        messages.error(request, "This assignment is no longer accepting submissions.")
        return redirect("python_assignment_student", pk=assignment.pk)

    questions = list(assignment.questions.all())
    saved_count = 0
    with transaction.atomic():
        for question in questions:
            source_code = request.POST.get(f"source_code_{question.pk}", "")
            filename = request.POST.get(f"uploaded_filename_{question.pk}", "").strip()
            if len(source_code) > MAX_SOURCE_CODE_CHARS:
                messages.error(request, f"Question {question.order} contains too much code. Please reduce its size and submit again.")
                return redirect("python_assignment_student", pk=assignment.pk)
            if filename and ("/" in filename or "\\" in filename or not filename.lower().endswith(".py")):
                filename = ""
            if source_code.strip():
                saved_count += 1
            ProgrammingAnswer.objects.update_or_create(
                submission=submission,
                question=question,
                defaults={"source_code": source_code, "uploaded_filename": filename[:255]},
            )
        if saved_count == 0:
            messages.error(request, "Write code for at least one question before submitting the assignment.")
            return redirect("python_assignment_student", pk=assignment.pk)
        # Preserve earlier versions, but label them as superseded once a newer
        # version is finally submitted. Their source code remains unchanged.
        ProgrammingSubmission.objects.filter(
            assignment=assignment, student=request.user, status="SUBMITTED"
        ).exclude(pk=submission.pk).update(status="SUPERSEDED")
        submission.status = "SUBMITTED"
        submission.submitted_at = timezone.now()
        submission.save(update_fields=["status", "submitted_at", "updated_at"])

    owner = assignment.created_by
    if owner and owner.is_active:
        Notification.objects.create(
            user=owner,
            title="Python assignment submitted",
            body=f"{request.user.display_name} submitted version {submission.version} of {assignment.title}.",
            url=reverse("python_assignment_detail", kwargs={"pk": assignment.pk}),
        )
    messages.success(request, f"Your assignment has been submitted. {saved_count} of {len(questions)} question(s) contain code. Your submission history has been saved.")
    return redirect("python_assignment_student", pk=assignment.pk)


# ---------------------------------------------------------------------------
# Python Workspace Phase 2: manual code review, publishing and analytics.
# ---------------------------------------------------------------------------

def _reviewable_submission(pk, user):
    return get_object_or_404(
        ProgrammingSubmission.objects.select_related("assignment", "student").prefetch_related(
            "answers__question"
        ),
        pk=pk,
        assignment__created_by=user,
        status__in=["SUBMITTED", "SUPERSEDED"],
    )


def _parse_line_annotations(raw_text, source_code, question_title):
    """Parse one annotation per line in the format: line number | comment."""
    annotations = []
    errors = []
    max_line = max(1, len((source_code or "").splitlines()))
    for line_index, raw_line in enumerate((raw_text or "").splitlines(), start=1):
        if not raw_line.strip():
            continue
        if "|" not in raw_line:
            errors.append(f'{question_title}: annotation row {line_index} must use "line number | comment".')
            continue
        left, right = raw_line.split("|", 1)
        try:
            line_number = int(left.strip())
        except (TypeError, ValueError):
            errors.append(f"{question_title}: annotation row {line_index} needs a whole-number line number.")
            continue
        comment = right.strip()
        if line_number < 1 or line_number > max_line:
            errors.append(f"{question_title}: line {line_number} is outside the submitted code (1–{max_line}).")
        elif not comment:
            errors.append(f"{question_title}: add a comment for line {line_number}.")
        elif len(comment) > 2000:
            errors.append(f"{question_title}: each line comment must be 2,000 characters or fewer.")
        else:
            annotations.append((line_number, comment))
    return annotations, errors


@creator_required
def python_submission_review(request, pk):
    submission = _reviewable_submission(pk, request.user)
    assignment = submission.assignment
    questions = list(assignment.questions.all())
    answers_by_question = {answer.question_id: answer for answer in submission.answers.all()}

    if request.method == "POST":
        action = request.POST.get("action", "save_draft")
        if action not in {"save_draft", "publish"}:
            action = "save_draft"
        errors = []
        payloads = []
        question_marks_total = Decimal("0")
        for question in questions:
            answer = answers_by_question.get(question.pk)
            source_code = answer.source_code if answer else ""
            if answer is None:
                answer = ProgrammingAnswer.objects.create(submission=submission, question=question, source_code="")
                answers_by_question[question.pk] = answer
            key = str(answer.pk)
            try:
                marks = Decimal(request.POST.get(f"marks_awarded_{key}", "0").strip() or "0")
            except (InvalidOperation, AttributeError):
                marks = Decimal("-1")
            if not marks.is_finite() or marks < 0 or marks > question.marks or marks.as_tuple().exponent < -2:
                errors.append(f"{question.title}: marks must be between 0 and {question.marks}, using at most two decimal places.")
            feedback = request.POST.get(f"feedback_{key}", "").strip()
            corrected_code = request.POST.get(f"corrected_code_{key}", "")
            annotation_text = request.POST.get(f"annotations_{key}", "")
            if len(feedback) > 20000:
                errors.append(f"{question.title}: feedback is too long.")
            if len(corrected_code) > MAX_SOURCE_CODE_CHARS:
                errors.append(f"{question.title}: corrected code exceeds the 150,000-character limit.")
            annotations, annotation_errors = _parse_line_annotations(annotation_text, source_code, question.title)
            errors.extend(annotation_errors)
            if marks.is_finite() and marks >= 0:
                question_marks_total += marks
            payloads.append({
                "answer": answer,
                "marks": marks,
                "feedback": feedback,
                "corrected_code": corrected_code,
                "annotations": annotations,
            })

        try:
            adjustment = Decimal(request.POST.get("overall_adjustment", "0").strip() or "0")
        except (InvalidOperation, AttributeError):
            adjustment = Decimal("-999999")
        adjustment_reason = request.POST.get("adjustment_reason", "").strip()
        overall_feedback = request.POST.get("overall_feedback", "").strip()
        private_notes = request.POST.get("private_notes", "").strip()
        if not adjustment.is_finite():
            errors.append("The overall adjustment must be a valid number.")
        elif adjustment.as_tuple().exponent < -2:
            errors.append("The overall adjustment can use at most two decimal places.")
        elif question_marks_total + adjustment < 0 or question_marks_total + adjustment > assignment.total_marks:
            errors.append(f"Question marks plus adjustment must produce a total from 0 to {assignment.total_marks}.")
        if adjustment != 0 and not adjustment_reason:
            errors.append("Explain any non-zero overall adjustment so the student can understand it.")
        if len(adjustment_reason) > 500:
            errors.append("The adjustment reason must be 500 characters or fewer.")
        if len(overall_feedback) > 30000 or len(private_notes) > 30000:
            errors.append("Overall feedback and private notes must each be 30,000 characters or fewer.")

        if errors:
            for error in errors:
                messages.error(request, error)
        else:
            with transaction.atomic():
                review, _ = ProgrammingReview.objects.get_or_create(submission=submission)
                review.overall_feedback = overall_feedback
                review.private_notes = private_notes
                review.overall_adjustment = adjustment
                review.adjustment_reason = adjustment_reason
                review.reviewed_by = request.user
                review.is_published = action == "publish"
                review.published_at = timezone.now() if action == "publish" else None
                review.save()
                for item in payloads:
                    answer_review, _ = ProgrammingAnswerReview.objects.update_or_create(
                        review=review,
                        answer=item["answer"],
                        defaults={
                            "marks_awarded": item["marks"],
                            "feedback": item["feedback"],
                            "corrected_code": item["corrected_code"],
                        },
                    )
                    answer_review.annotations.all().delete()
                    ProgrammingLineAnnotation.objects.bulk_create([
                        ProgrammingLineAnnotation(
                            answer_review=answer_review,
                            line_number=line_number,
                            comment=comment,
                            created_by=request.user,
                        )
                        for line_number, comment in item["annotations"]
                    ])

                if action == "publish":
                    student = submission.student
                    Notification.objects.create(
                        user=student,
                        title="Your Python code review is published",
                        body=f"Your review for {assignment.title} (version {submission.version}) is ready to view.",
                        url=reverse("python_review_view", kwargs={"submission_pk": submission.pk}),
                    )
            if action == "publish":
                messages.success(request, "Review published. The student can now see the marks, comments and corrections.")
            else:
                messages.success(request, "Review draft saved privately. The student and peers cannot see it yet.")
            return redirect("python_submission_review", pk=submission.pk)

    review = ProgrammingReview.objects.filter(submission=submission).first()
    answer_review_map = {}
    if review:
        answer_review_map = {
            item.answer_id: item
            for item in review.answer_reviews.prefetch_related("annotations").all()
        }
    for question in questions:
        answer = answers_by_question.get(question.pk)
        question.review_answer = answer
        question.answer_review = answer_review_map.get(answer.pk) if answer else None
        annotation_rows = question.answer_review.annotations.all() if question.answer_review else []
        saved_annotations = "\n".join(f"{item.line_number} | {item.comment}" for item in annotation_rows)
        if request.method == "POST":
            question.review_marks_text = request.POST.get(f"marks_awarded_{answer.pk}", "0") if answer else "0"
            question.review_feedback_text = request.POST.get(f"feedback_{answer.pk}", "") if answer else ""
            question.review_corrected_text = request.POST.get(f"corrected_code_{answer.pk}", "") if answer else ""
            question.annotations_text = request.POST.get(f"annotations_{answer.pk}", saved_annotations) if answer else saved_annotations
        else:
            question.review_marks_text = question.answer_review.marks_awarded if question.answer_review else "0"
            question.review_feedback_text = question.answer_review.feedback if question.answer_review else ""
            question.review_corrected_text = question.answer_review.corrected_code if question.answer_review else ""
            question.annotations_text = saved_annotations
    form_data = request.POST if request.method == "POST" else None
    return render(request, "portal/python_submission_review.html", {
        "submission": submission,
        "assignment": assignment,
        "questions": questions,
        "review": review,
        "overall_adjustment_text": form_data.get("overall_adjustment", "0") if form_data else (review.overall_adjustment if review else "0"),
        "adjustment_reason_text": form_data.get("adjustment_reason", "") if form_data else (review.adjustment_reason if review else ""),
        "overall_feedback_text": form_data.get("overall_feedback", "") if form_data else (review.overall_feedback if review else ""),
        "private_notes_text": form_data.get("private_notes", "") if form_data else (review.private_notes if review else ""),
    })


@owner_required
@require_POST
def python_peer_sharing_toggle(request):
    config = SiteConfiguration.current()
    requested = request.POST.get("enabled") == "1"
    config.peer_sharing_enabled = requested
    config.save(update_fields=["peer_sharing_enabled", "updated_at"])
    messages.success(
        request,
        "Peer review sharing is now enabled. Students can see each other's published reviews." if requested
        else "Peer review sharing is now disabled. Students can see only their own published reviews.",
    )
    return redirect("python_workspace_home")


@login_required
def python_review_view(request, submission_pk):
    submission = get_object_or_404(
        ProgrammingSubmission.objects.select_related("assignment", "student"),
        pk=submission_pk,
        status__in=["SUBMITTED", "SUPERSEDED"],
    )
    if request.user.is_creator:
        if submission.assignment.created_by_id != request.user.pk:
            return get_object_or_404(ProgrammingSubmission, pk=-1)
    else:
        if request.user.role != "STUDENT" or not submission.assignment.assigned_students.filter(pk=request.user.pk).exists():
            return get_object_or_404(ProgrammingSubmission, pk=-1)
        config = SiteConfiguration.current()
        is_own_review = submission.student_id == request.user.pk
        if not submission.assignment.assigned_students.filter(pk=submission.student_id).exists():
            return get_object_or_404(ProgrammingSubmission, pk=-1)
        if not is_own_review and not config.peer_sharing_enabled:
            return get_object_or_404(ProgrammingSubmission, pk=-1)

    review = get_object_or_404(
        ProgrammingReview.objects.select_related("submission", "reviewed_by").prefetch_related(
            "answer_reviews__answer__question", "answer_reviews__annotations"
        ),
        submission=submission,
        is_published=True,
    )
    answer_reviews = list(review.answer_reviews.all())
    return render(request, "portal/python_review_view.html", {
        "submission": submission,
        "assignment": submission.assignment,
        "review": review,
        "answer_reviews": answer_reviews,
        "is_own_review": submission.student_id == request.user.pk,
    })


@login_required
def python_analytics(request):
    if request.user.role in {"OWNER", "ADMIN"}:
        assignments = list(ProgrammingAssignment.objects.filter(created_by=request.user).prefetch_related("questions"))
        assignment_ids = [item.pk for item in assignments]
        submissions = list(ProgrammingSubmission.objects.filter(
            assignment_id__in=assignment_ids, status__in=["SUBMITTED", "SUPERSEDED"]
        ).select_related("student", "assignment").prefetch_related("review__answer_reviews__answer__question"))
        rows = []
        student_ids = {item.student_id for item in submissions}
        students = User.objects.filter(pk__in=student_ids).order_by("display_name")
        for student in students:
            student_submissions = [item for item in submissions if item.student_id == student.pk]
            published_reviews = [item.review for item in student_submissions if hasattr(item, "review") and item.review.is_published]
            percentages = [
                float(review.total_awarded / review.total_possible * Decimal("100"))
                for review in published_reviews if review.total_possible > 0
            ]
            rows.append({
                "student": student,
                "submission_count": len(student_submissions),
                "review_count": len(published_reviews),
                "average_percent": round(sum(percentages) / len(percentages), 1) if percentages else None,
            })
        assignment_rows = []
        for assignment in assignments:
            items = [item for item in submissions if item.assignment_id == assignment.pk]
            published = [item for item in items if hasattr(item, "review") and item.review.is_published]
            assignment_rows.append({"assignment": assignment, "submission_count": len(items), "published_count": len(published)})
        context = {"is_owner_analytics": True, "student_rows": rows, "assignment_rows": assignment_rows}
    else:
        reviews = list(ProgrammingReview.objects.filter(
            submission__student=request.user, is_published=True
        ).select_related("submission__assignment").prefetch_related("answer_reviews__answer__question"))
        result_rows = []
        topic_totals = {}
        percentages = []
        for review in reviews:
            possible = review.total_possible
            awarded = review.total_awarded
            percent = (awarded / possible * Decimal("100")) if possible else Decimal("0")
            percentages.append(float(percent))
            result_rows.append({
                "review": review,
                "assignment": review.submission.assignment,
                "percent": round(float(percent), 1),
            })
            for answer_review in review.answer_reviews.all():
                topic = answer_review.answer.question.topic or "General Python"
                bucket = topic_totals.setdefault(topic, {"awarded": Decimal("0"), "possible": Decimal("0")})
                bucket["awarded"] += answer_review.marks_awarded
                bucket["possible"] += answer_review.answer.question.marks
        topic_rows = [
            {"topic": topic, "percent": round(float(values["awarded"] / values["possible"] * 100), 1) if values["possible"] else 0}
            for topic, values in sorted(topic_totals.items())
        ]
        context = {
            "is_owner_analytics": False,
            "result_rows": result_rows,
            "topic_rows": topic_rows,
            "average_percent": round(sum(percentages) / len(percentages), 1) if percentages else None,
            "review_count": len(reviews),
        }
    return render(request, "portal/python_analytics.html", context)
