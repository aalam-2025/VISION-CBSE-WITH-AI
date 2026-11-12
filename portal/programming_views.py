import logging
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.db.models import Count
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .decorators import creator_required, student_required
from .models import Notification, ProgrammingAnswer, ProgrammingAssignment, ProgrammingQuestion, ProgrammingSubmission, User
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
        ).count()
        return render(request, "portal/python_workspace_owner.html", {
            "assignments": assignments[:30],
            "assignment_count": assignments.count(),
            "pending_count": pending_count,
            "student_count": User.objects.filter(role="STUDENT", is_active=True).count(),
        })

    assignments = ProgrammingAssignment.objects.filter(
        assigned_students=request.user, status__in=["PUBLISHED", "CLOSED"]
    ).prefetch_related("questions").order_by("-published_at", "-created_at")
    assignment_rows = []
    for assignment in assignments[:50]:
        assignment.latest_submission = _student_latest_submission(assignment, request.user)
        assignment_rows.append(assignment)
    return render(request, "portal/python_workspace_student.html", {
        "assignments": assignment_rows,
        "active_count": sum(1 for item in assignment_rows if item.is_available_now),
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
