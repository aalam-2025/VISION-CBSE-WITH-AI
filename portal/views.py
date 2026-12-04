import hashlib
from difflib import SequenceMatcher
import json
import os
import tempfile
import zipfile
import uuid
import logging
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.hashers import check_password, make_password
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q, Sum, Avg, Count
from django.http import JsonResponse, HttpResponse, HttpResponseForbidden, FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.views.decorators.csrf import ensure_csrf_cookie
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from .decorators import creator_required, owner_required, student_required
from .forms import (SharedPasswordForm, ProfilePasswordForm, InitialSetupForm, UserCreateForm, QuestionForm,
                    ExamForm, AddExamQuestionForm, AnnouncementForm, ImportUploadForm,
                    SiteSettingsForm, RecheckForm)
from .models import (User, SiteConfiguration, LoginThrottle, Question, QuestionImport,
                     Exam, ExamQuestion, ExamGrant, ExamAttempt, ExamAnswer,
                     Announcement, Notification, RecheckRequest, RecheckItem, TechnicalError,
                     ProgrammingAssignment, ProgrammingSubmission)
from .storage_utils import storage_metrics, upload_is_allowed
from .services import (throttle_key, is_throttled, register_failed_login,
                       clear_login_failures, extract_import, auto_grade,
                       submit_attempt, create_attempt, notify_user, notify_role_or_users)


logger = logging.getLogger(__name__)

QUESTION_BATCH_SESSION_KEY = "question_create_batch_v1"
QUESTION_BATCH_OWNER_KEY = "question_create_batch_owner_v1"
QUESTION_BATCH_PENDING_IMAGE_KEY = "question_create_batch_pending_image_v1"
QUESTION_BATCH_LIMIT = 100


def _question_batch_delete_image(name):
    """Remove an image staged for a batch but not yet attached to a Question."""
    if name:
        try:
            default_storage.delete(name)
        except Exception:
            logger.exception("Unable to delete a staged question-batch image")


def _question_batch_clear(request, delete_images=True):
    items = request.session.get(QUESTION_BATCH_SESSION_KEY, [])
    if delete_images:
        for item in items:
            _question_batch_delete_image(item.get("image"))
    _question_batch_delete_image(request.session.get(QUESTION_BATCH_PENDING_IMAGE_KEY))
    request.session.pop(QUESTION_BATCH_SESSION_KEY, None)
    request.session.pop(QUESTION_BATCH_OWNER_KEY, None)
    request.session.pop(QUESTION_BATCH_PENDING_IMAGE_KEY, None)


def _question_batch_items(request):
    owner_id = request.session.get(QUESTION_BATCH_OWNER_KEY)
    if owner_id is not None and owner_id != request.user.pk:
        _question_batch_clear(request, delete_images=True)
    request.session[QUESTION_BATCH_OWNER_KEY] = request.user.pk
    items = request.session.get(QUESTION_BATCH_SESSION_KEY, [])
    return items if isinstance(items, list) else []


def _question_batch_store_upload(request, uploaded):
    if not uploaded:
        return ""
    extension = os.path.splitext(os.path.basename(uploaded.name))[1].lower()[:12]
    staged_name = f"question-images/batch-staged/user-{request.user.pk}/{uuid.uuid4().hex}{extension}"
    return default_storage.save(staged_name, uploaded)


def _question_batch_render(request, form, duplicate=None):
    items = _question_batch_items(request)
    return render(request, "portal/question_editor.html", {
        "form": form,
        "title": "Create custom questions",
        "submit_label": "Add question to batch",
        "duplicate": duplicate,
        "batch_enabled": True,
        "batch_items": items,
        "batch_count": len(items),
        "pending_batch_image": request.session.get(QUESTION_BATCH_PENDING_IMAGE_KEY, ""),
    })


def _question_batch_serialise_form(form, image_name=""):
    cleaned = form.cleaned_data
    model_fields = [
        "subject", "class_name", "chapter", "topic", "question_type", "text",
        "passage", "case_group", "marks", "negative_marks",
        "positive_per_correct_option", "deduction_per_wrong_option",
        "evaluation_mode", "numerical_tolerance",
    ]
    fields = {}
    for field in model_fields:
        value = cleaned.get(field)
        fields[field] = str(value) if isinstance(value, Decimal) else value
    question_type_labels = dict(Question._meta.get_field("question_type").choices)
    return {
        "key": uuid.uuid4().hex,
        "fields": fields,
        "options": cleaned.get("options", []),
        "correct_answer": cleaned.get("correct_answer", {}),
        "question_data": cleaned.get("question_data", {}),
        "image": image_name,
        "question_type_display": question_type_labels.get(cleaned.get("question_type"), cleaned.get("question_type", "Question")),
        "text_preview": " ".join((cleaned.get("text") or "").split())[:180],
        "subject_display": cleaned.get("subject", ""),
        "chapter_display": cleaned.get("chapter", ""),
        "marks_display": str(cleaned.get("marks", "1")),
    }


def find_likely_duplicate_question(text, exclude_pk=None):
    normalized = " ".join((text or "").casefold().split())
    if len(normalized) < 24:
        return Question.objects.filter(text__iexact=(text or "")).exclude(pk=exclude_pk).first()
    candidates = Question.objects.only("pk", "text").exclude(pk=exclude_pk).order_by("-updated_at")[:500]
    best = None; best_ratio = 0.0
    for candidate in candidates:
        other = " ".join(candidate.text.casefold().split())
        if not other: continue
        if other == normalized: return candidate
        # Very short texts are excluded above because similarity is unreliable.
        ratio = SequenceMatcher(None, normalized[:1200], other[:1200], autojunk=False).ratio()
        if ratio > best_ratio:
            best, best_ratio = candidate, ratio
    return best if best_ratio >= 0.92 else None

def client_ip(request):
    return request.META.get("REMOTE_ADDR", "unknown")[:60]


def decimal_value(value, default=Decimal("0")):
    """Convert model/config values to a finite Decimal without raising."""
    try:
        parsed = Decimal(str(value if value is not None else default))
        return parsed if parsed.is_finite() else default
    except (InvalidOperation, TypeError, ValueError):
        return default

def _login_lock_message(until):
    if until: return f"Too many incorrect attempts. Try again after {timezone.localtime(until).strftime('%I:%M %p')}."
    return "Too many incorrect attempts. Please try again after 15 minutes."

@ensure_csrf_cookie
def initial_setup(request):
    """One-time HTTPS setup for the first Owner and the two original Student profiles."""
    cfg = SiteConfiguration.current()
    if cfg.shared_password_hash or User.objects.filter(role="OWNER").exists():
        return render(request, "portal/setup_complete.html", status=410)
    if not settings.INITIAL_SETUP_TOKEN:
        return render(request, "portal/setup_token_missing.html", status=503)
    form = InitialSetupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        import secrets
        provided = form.cleaned_data["setup_token"]
        if not secrets.compare_digest(provided, settings.INITIAL_SETUP_TOKEN):
            messages.error(request, "The one-time setup token is incorrect.")
        else:
            from django.contrib.auth.hashers import make_password
            with transaction.atomic():
                for username, name, role, password in [
                    ("aman", "Aman Alam", "OWNER", form.cleaned_data["owner_password"]),
                    ("fatima", "Fatima Ambreen", "STUDENT", form.cleaned_data["fatima_password"]),
                    ("sabreen", "Sabreen Jabeen", "STUDENT", form.cleaned_data["sabreen_password"]),
                ]:
                    user = User(username=username, display_name=name, role=role)
                    user.set_password(password)
                    user.save()
                cfg.shared_password_hash = make_password(form.cleaned_data["shared_password"])
                cfg.save(update_fields=["shared_password_hash", "updated_at"])
            messages.success(request, "Initial accounts created. Remove INITIAL_SETUP_TOKEN from Render environment variables now.")
            return redirect("site_entry")
    return render(request, "portal/initial_setup.html", {"form": form})

@ensure_csrf_cookie
def site_entry(request):
    cfg = SiteConfiguration.current()
    if not cfg.shared_password_hash:
        return render(request, "portal/needs_setup.html")
    key = throttle_key("shared", client_ip(request), "site")
    locked, until = is_throttled(key)
    if request.method == "POST":
        if locked:
            messages.error(request, _login_lock_message(until))
        else:
            form = SharedPasswordForm(request.POST)
            if form.is_valid() and check_password(form.cleaned_data["password"], cfg.shared_password_hash):
                clear_login_failures(key)
                request.session["site_gate_ok"] = True
                request.session.cycle_key()
                return redirect("profile_select")
            register_failed_login(key)
            locked, until = is_throttled(key)
            messages.error(request, _login_lock_message(until) if locked else "Incorrect shared password.")
    else:
        form = SharedPasswordForm()
    return render(request, "portal/site_entry.html", {"form": form})

@login_required
@require_POST
def logout_view(request):
    gate_ok = request.session.get("site_gate_ok", False)
    logout(request)
    request.session["site_gate_ok"] = gate_ok
    messages.success(request, "You have been logged out of your portal.")
    return redirect("profile_select")

def _profile_users_in_saved_order():
    """Return active profiles in the Owner's saved global display order."""
    users = list(User.objects.filter(is_active=True).order_by("role", "display_name", "pk"))
    config = SiteConfiguration.current()
    by_id = {user.pk: user for user in users}
    ordered = []
    seen = set()

    saved_order = config.profile_card_order if isinstance(config.profile_card_order, list) else []
    for raw_id in saved_order:
        try:
            profile_id = int(raw_id)
        except (TypeError, ValueError):
            continue
        if profile_id in by_id and profile_id not in seen:
            ordered.append(by_id[profile_id])
            seen.add(profile_id)

    # Newly created profiles are appended in the normal default order.
    ordered.extend(user for user in users if user.pk not in seen)
    return ordered


def profile_select(request):
    users = _profile_users_in_saved_order()
    # Presence is displayed on the common profile-selection page. A profile is
    # considered online while its authenticated session has sent a heartbeat
    # within the same 90-second window used by VISION Messenger.
    presence_cutoff = timezone.now() - timedelta(seconds=90)
    for profile in users:
        profile.is_online_now = bool(
            profile.last_seen_at and profile.last_seen_at >= presence_cutoff
        )
    selected = None
    form = ProfilePasswordForm()
    if request.method == "POST":
        selected = get_object_or_404(User, pk=request.POST.get("user_id"), is_active=True)
        key = throttle_key("profile", selected.username, client_ip(request))
        locked, until = is_throttled(key)
        if locked:
            messages.error(request, _login_lock_message(until))
        else:
            form = ProfilePasswordForm(request.POST)
            if form.is_valid():
                user = authenticate(request, username=selected.username, password=form.cleaned_data["password"])
                if user:
                    clear_login_failures(key)
                    login(request, user)
                    request.session["last_activity_ts"] = timezone.now().timestamp()
                    return redirect("dashboard")
                register_failed_login(key)
                locked, until = is_throttled(key)
                messages.error(request, _login_lock_message(until) if locked else "Incorrect individual portal password.")
    return render(request, "portal/profile_select.html", {"profiles": users, "selected": selected, "form": form})

@owner_required
def profile_arrangement(request):
    """Let only the Owner save the order used by the public profile selector."""
    config = SiteConfiguration.current()
    profiles = _profile_users_in_saved_order()

    if request.method == "POST":
        raw_order = request.POST.get("profile_order", "")
        try:
            submitted_order = json.loads(raw_order)
            if not isinstance(submitted_order, list):
                raise ValueError("The profile order must be a list.")
            order = [int(item) for item in submitted_order]
        except (TypeError, ValueError, json.JSONDecodeError):
            messages.error(request, "The profile order could not be read. Please arrange the cards again.")
            return redirect("profile_arrangement")

        active_ids = set(User.objects.filter(is_active=True).values_list("pk", flat=True))
        if len(order) != len(set(order)) or set(order) != active_ids:
            messages.error(request, "The arrangement was not saved because the profile list changed. Refresh and try again.")
            return redirect("profile_arrangement")

        config.profile_card_order = order
        config.save(update_fields=["profile_card_order", "updated_at"])
        messages.success(request, "Profile card arrangement saved. Everyone will now see this order.")
        return redirect("profile_arrangement")

    return render(request, "portal/profile_arrangement.html", {
        "profiles": profiles,
        "profile_order_json": json.dumps([profile.pk for profile in profiles]),
    })


@login_required
def dashboard(request):
    if request.user.role in {"OWNER", "ADMIN"}:
        exams = Exam.objects.all()[:8]
        students = User.objects.filter(role="STUDENT", is_active=True).count()
        pending = ExamAttempt.objects.filter(status="SUBMITTED", evaluated=False).count()
        context = {"exams": exams, "student_count": students, "pending_count": pending,
                   "question_count": Question.objects.count(), "attempt_count": ExamAttempt.objects.count(), "storage": storage_metrics()}
        return render(request, "portal/admin_dashboard.html", context)
    now = timezone.now()
    assigned = Exam.objects.filter(assigned_students=request.user, status="PUBLISHED").exclude(is_closed=True)
    active_attempts = ExamAttempt.objects.filter(student=request.user, status="IN_PROGRESS")
    published_results = ExamAttempt.objects.filter(status__in=["SUBMITTED", "GRADED"], exam__results_published=True)
    python_assignments = list(ProgrammingAssignment.objects.filter(
        assigned_students=request.user, status="PUBLISHED"
    ).order_by("-published_at", "-created_at")[:6])
    for programming_assignment in python_assignments:
        programming_assignment.latest_submission = ProgrammingSubmission.objects.filter(
            assignment=programming_assignment, student=request.user
        ).order_by("-version").first()
    return render(request, "portal/student_dashboard.html", {
        "upcoming_exams": assigned.filter(start_at__gt=now),
        "available_exams": assigned.filter(start_at__lte=now),
        "active_attempts": active_attempts,
        "my_results": published_results.filter(student=request.user),
        "python_assignments": python_assignments,
    })

@login_required
def notification_list(request):
    qs = Notification.objects.filter(user=request.user)
    if request.method == "POST":
        qs.filter(read_at__isnull=True).update(read_at=timezone.now())
        return redirect("notification_list")
    return render(request, "portal/notifications.html", {"items": qs[:100]})

@login_required
def notification_feed(request):
    try: after_id = max(0, int(request.GET.get("after", "0")))
    except (TypeError, ValueError): after_id = 0
    items = Notification.objects.filter(user=request.user, pk__gt=after_id).order_by("pk")[:20]
    return JsonResponse({
        "items": [{"id": item.pk, "title": item.title, "body": item.body, "url": item.url, "created_at": item.created_at.isoformat()} for item in items],
        "unread_count": Notification.objects.filter(user=request.user, read_at__isnull=True).count(),
    })

@require_POST
@login_required
def notification_read(request, pk):
    n = get_object_or_404(Notification, pk=pk, user=request.user)
    n.read_at = timezone.now(); n.save(update_fields=["read_at"])
    return redirect(n.url or "notification_list")

@login_required
def profile_settings(request):
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "appearance":
            mode = request.POST.get("theme_mode", "dark")
            color = request.POST.get("accent_color", "#7c5cff")
            if mode in {"dark", "light"} and len(color) == 7 and color.startswith("#"):
                request.user.theme_mode = mode
                request.user.accent_color = color
                request.user.save(update_fields=["theme_mode", "accent_color"])
                messages.success(request, "Your appearance settings were saved.")
        elif action == "picture":
            if request.FILES.get("profile_picture"):
                f = request.FILES["profile_picture"]
                extension = f.name.rsplit(".", 1)[-1].lower() if "." in f.name else ""
                allowed, warning = upload_is_allowed(f.size)
                if extension not in {"jpg", "jpeg", "png", "webp"}: messages.error(request, "Use JPG, JPEG, PNG or WEBP images only.")
                elif f.size > settings.MAX_UPLOAD_BYTES or not allowed: messages.error(request, warning or "Profile picture exceeds 25 MB.")
                else:
                    request.user.profile_picture = f; request.user.save(update_fields=["profile_picture"])
                    messages.success(request, "Profile picture updated.")
                    if warning: messages.warning(request, warning)
            elif request.POST.get("remove_picture"):
                if request.user.profile_picture: request.user.profile_picture.delete(save=False)
                request.user.profile_picture = None; request.user.save(update_fields=["profile_picture"])
                messages.success(request, "Profile picture removed. Your initials will be shown.")
        return redirect("profile_settings")
    return render(request, "portal/profile_settings.html")

@creator_required
def user_list(request):
    users = User.objects.exclude(role="OWNER").order_by("role", "display_name")
    original_names = {"aman", "fatima", "sabreen"}
    additional_count = User.objects.exclude(username__in=original_names).count()
    return render(request, "portal/user_list.html", {"users": users, "additional_count": additional_count})

@creator_required
def user_create(request):
    additional_count = User.objects.exclude(username__in={"aman", "fatima", "sabreen"}).count()
    if additional_count >= 10 or User.objects.count() >= 13:
        messages.error(request, "The account limit has been reached (13 total accounts).")
        return redirect("user_list")
    if request.method == "POST":
        form = UserCreateForm(request.POST, request.FILES)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.username = f"user_{os.urandom(4).hex()}"
            obj.set_password(form.cleaned_data["password"])
            obj.save()
            messages.success(request, f"Account created for {obj.display_name}.")
            uploaded = request.FILES.get("profile_picture")
            if uploaded:
                _allowed, upload_warning = upload_is_allowed(uploaded.size)
                if upload_warning: messages.warning(request, upload_warning)
            return redirect("user_list")
    else: form = UserCreateForm()
    return render(request, "portal/form_page.html", {"form": form, "title": "Create additional account", "submit_label": "Create account"})

@creator_required
def user_update(request, pk):
    user = get_object_or_404(User, pk=pk)
    if user.role == "OWNER": return HttpResponseForbidden("Owner account is protected.")
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "toggle_active":
            user.is_active = not user.is_active; user.save(update_fields=["is_active"])
            messages.success(request, "Account access updated. Records are preserved.")
        elif action == "reset_password":
            pw = request.POST.get("new_password", "")
            cfg = SiteConfiguration.current()
            valid = len(pw) >= 8 and (not cfg.require_uppercase or any(c.isupper() for c in pw)) and (not cfg.require_lowercase or any(c.islower() for c in pw)) and (not cfg.require_number or any(c.isdigit() for c in pw)) and (not cfg.require_special or any(not c.isalnum() for c in pw))
            if valid:
                user.set_password(pw); user.save(update_fields=["password"]); messages.success(request, "Password reset. Provide the new password privately to the user.")
            else: messages.error(request, "Password does not meet the configured requirements.")
        elif action == "change_role":
            if request.user.role != "OWNER": messages.error(request, "Only Aman can change an existing user's role.")
            else:
                role = request.POST.get("role")
                if role in {"ADMIN", "STUDENT"}:
                    user.role = role; user.save(update_fields=["role"]); messages.success(request, "User role updated.")
        elif action == "delete":
            if request.POST.get("confirm") == "DELETE":
                user.delete(); messages.success(request, "User and associated account records deleted.")
        return redirect("user_list")
    return render(request, "portal/user_update.html", {"target_user": user})

@creator_required
def profile_picture_manage(request, pk):
    user = get_object_or_404(User, pk=pk)
    if user.role == "OWNER" and request.user.role != "OWNER": return HttpResponseForbidden()
    if request.method == "POST":
        if request.FILES.get("profile_picture"):
            f = request.FILES["profile_picture"]
            extension = f.name.rsplit(".", 1)[-1].lower() if "." in f.name else ""
            allowed, warning = upload_is_allowed(f.size)
            if extension not in {"jpg", "jpeg", "png", "webp"}: messages.error(request, "Use JPG, JPEG, PNG or WEBP images only.")
            elif f.size > settings.MAX_UPLOAD_BYTES or not allowed: messages.error(request, warning or "Maximum upload size is 25 MB.")
            else:
                user.profile_picture = f; user.save(update_fields=["profile_picture"])
                messages.success(request, "Profile picture updated.")
                if warning: messages.warning(request, warning)
        elif request.POST.get("remove"):
            if user.profile_picture: user.profile_picture.delete(save=False)
            user.profile_picture = None; user.save(update_fields=["profile_picture"])
        return redirect("user_list")
    return render(request, "portal/form_page.html", {"title": f"Manage picture: {user.display_name}", "picture_user": user})

@creator_required
def settings_view(request):
    if request.user.role != "OWNER": return HttpResponseForbidden("Only Aman can change Owner settings.")
    cfg = SiteConfiguration.current()
    if request.method == "POST":
        form = SiteSettingsForm(request.POST, request.FILES, instance=cfg)
        if form.is_valid():
            obj = form.save()
            for field_name in ("site_logo", "background_music"):
                upload = request.FILES.get(field_name)
                if upload:
                    _allowed, upload_warning = upload_is_allowed(upload.size)
                    if upload_warning: messages.warning(request, upload_warning)
            new_pw = form.cleaned_data.get("new_shared_password", "")
            if new_pw:
                if len(new_pw) < 8:
                    messages.error(request, "Shared password must be at least 8 characters.")
                    return redirect("settings")
                obj.shared_password_hash = make_password(new_pw)
                obj.save(update_fields=["shared_password_hash", "updated_at"])
            messages.success(request, "Settings saved.")
            return redirect("settings")
    else: form = SiteSettingsForm(instance=cfg)
    return render(request, "portal/settings.html", {"form": form, "config": cfg})

@owner_required
def technical_errors(request):
    TechnicalError.objects.filter(created_at__lt=timezone.now()-timedelta(days=30)).delete()
    return render(request, "portal/technical_errors.html", {"errors": TechnicalError.objects.all()[:100]})

@creator_required
def question_list(request):
    qs = Question.objects.all()
    q = request.GET.get("q", "").strip()
    for field in ["subject", "class_name", "chapter", "topic"]:
        val = request.GET.get(field, "").strip()
        if val: qs = qs.filter(**{f"{field}__icontains": val})
    if q: qs = qs.filter(Q(text__icontains=q) | Q(passage__icontains=q))
    type_filter = request.GET.get("question_type", "").strip()
    if type_filter in dict(Question._meta.get_field("question_type").choices):
        qs = qs.filter(question_type=type_filter)
    sort = request.GET.get("sort", "subject")
    if sort not in {"subject", "-subject", "chapter", "-chapter", "topic", "-topic", "-updated_at", "-created_at"}: sort = "subject"
    qs = qs.order_by(sort, "id")
    page = Paginator(qs, 25).get_page(request.GET.get("page"))
    return render(request, "portal/question_list.html", {"page": page, "filters": request.GET, "sort": sort, "question_types": Question._meta.get_field("question_type").choices, "type_filter": type_filter})

@creator_required
def question_create(request):
    """Create one or many shared Question Bank entries in a single workspace."""
    batch = _question_batch_items(request)
    if request.method == "POST":
        action = request.POST.get("action", "add_to_batch")

        if action == "remove_from_batch":
            remove_key = request.POST.get("batch_key", "")
            remaining = []
            for item in batch:
                if item.get("key") == remove_key:
                    _question_batch_delete_image(item.get("image"))
                else:
                    remaining.append(item)
            request.session[QUESTION_BATCH_SESSION_KEY] = remaining
            messages.success(request, "Question removed from the batch.")
            return redirect("question_create")

        if action == "clear_batch":
            _question_batch_clear(request, delete_images=True)
            messages.info(request, "The question batch was cleared.")
            return redirect("question_create")

        if action == "save_batch":
            batch = _question_batch_items(request)
            if not batch:
                messages.warning(request, "Add at least one question before saving the batch.")
                return redirect("question_create")
            try:
                with transaction.atomic():
                    for item in batch:
                        question = Question(
                            **item["fields"],
                            options=item.get("options", []),
                            correct_answer=item.get("correct_answer", {}),
                            question_data=item.get("question_data", {}),
                            created_by=request.user,
                            image=item.get("image") or None,
                        )
                        question.save()
            except Exception:
                logger.exception("Unable to save the queued question batch for user %s", request.user.pk)
                messages.error(request, "The batch could not be saved. No questions were added. Your queued questions are still here; please check the deployment logs or contact the Owner.")
                return redirect("question_create")

            saved_count = len(batch)
            # The queued images now belong to saved Question records, so do not
            # delete them. A pending image from a duplicate-confirmation screen
            # was not added to the queue and can be removed safely.
            _question_batch_delete_image(request.session.get(QUESTION_BATCH_PENDING_IMAGE_KEY))
            request.session.pop(QUESTION_BATCH_SESSION_KEY, None)
            request.session.pop(QUESTION_BATCH_OWNER_KEY, None)
            request.session.pop(QUESTION_BATCH_PENDING_IMAGE_KEY, None)
            messages.success(request, f"Successfully saved {saved_count} question(s) to the shared Question Bank.")
            return redirect("question_list")

        form = QuestionForm(request.POST, request.FILES)
        if form.is_valid():
            current_text = form.cleaned_data.get("text", "").strip()
            duplicate = find_likely_duplicate_question(current_text)
            uploaded = request.FILES.get("image")
            pending_image = request.session.get(QUESTION_BATCH_PENDING_IMAGE_KEY, "")
            posted_pending = request.POST.get("pending_batch_image", "")
            if posted_pending != pending_image:
                posted_pending = ""

            if duplicate and request.POST.get("keep_duplicate") != "yes":
                # Preserve a diagram/image upload while the creator confirms
                # whether a similar existing question should be duplicated.
                if uploaded:
                    _question_batch_delete_image(pending_image)
                    pending_image = _question_batch_store_upload(request, uploaded)
                    request.session[QUESTION_BATCH_PENDING_IMAGE_KEY] = pending_image
                messages.warning(request, "A likely duplicate was found. Review it, then choose Add to batch again to keep this question.")
                return _question_batch_render(request, form, duplicate=duplicate)

            if len(batch) >= QUESTION_BATCH_LIMIT:
                messages.error(request, f"A batch can contain at most {QUESTION_BATCH_LIMIT} questions. Save this batch before starting another.")
                return _question_batch_render(request, form)

            if uploaded:
                _question_batch_delete_image(pending_image)
                image_name = _question_batch_store_upload(request, uploaded)
            elif posted_pending and pending_image:
                image_name = pending_image
            else:
                image_name = ""

            entry = _question_batch_serialise_form(form, image_name=image_name)
            batch = list(batch)
            batch.append(entry)
            request.session[QUESTION_BATCH_SESSION_KEY] = batch
            request.session[QUESTION_BATCH_OWNER_KEY] = request.user.pk
            request.session.pop(QUESTION_BATCH_PENDING_IMAGE_KEY, None)
            request.session.modified = True

            if uploaded:
                _allowed, upload_warning = upload_is_allowed(uploaded.size)
                if upload_warning:
                    messages.warning(request, upload_warning)
            messages.success(request, f"Question {len(batch)} added to your batch. You can add another question or save all {len(batch)} now.")
            return redirect("question_create")
    else:
        form = QuestionForm(initial={"question_type": "SINGLE_MCQ", "marks": 1, "negative_marks": 0})

    return _question_batch_render(request, form)

@creator_required
def question_update(request, pk):
    q = get_object_or_404(Question, pk=pk)
    if request.method == "POST":
        form = QuestionForm(request.POST, request.FILES, instance=q)
        if form.is_valid():
            form.save()
            # Synchronise only examination drafts; published exams are immutable.
            for copy in ExamQuestion.objects.filter(source_question=q, exam__status="DRAFT"):
                _copy_question_fields(q, copy)
            messages.success(request, "Question updated. Draft copies were synchronised; published versions are unchanged.")
            return redirect("question_list")
    else:
        form = QuestionForm(instance=q)
    return render(request, "portal/question_editor.html", {"form": form, "title": "Edit question", "submit_label": "Update question"})

def _copy_question_fields(q, copy):
    for field in ["question_type", "text", "passage", "image", "options", "correct_answer", "question_data", "case_group", "marks", "negative_marks", "positive_per_correct_option", "deduction_per_wrong_option", "evaluation_mode", "numerical_tolerance"]:
        setattr(copy, field, getattr(q, field))
    copy.save()

@creator_required
@require_POST
def question_delete(request, pk):
    q = get_object_or_404(Question, pk=pk)
    q.delete()  # ExamQuestion copies remain because source_question is SET_NULL.
    messages.success(request, "Question removed from the Question Bank. Existing exam copies remain.")
    return redirect("question_list")

@creator_required
def import_upload(request):
    if request.method == "POST":
        form = ImportUploadForm(request.POST, request.FILES)
        if form.is_valid():
            f = form.cleaned_data["file"]
            try:
                preview, notes = extract_import(f, f.name)
                f.seek(0)
                batch = QuestionImport.objects.create(uploaded_by=request.user, source_file=f, original_name=f.name, preview_items=preview, extraction_notes=notes)
                _allowed, upload_warning = upload_is_allowed(f.size)
                if upload_warning: messages.warning(request, upload_warning)
                return redirect("import_preview", pk=batch.pk)
            except Exception as exc:
                messages.error(request, f"Could not read this file: {exc}")
    else: form = ImportUploadForm()
    return render(request, "portal/form_page.html", {"form": form, "title": "Import questions", "submit_label": "Preview import", "help_text": "PDF, DOCX, XLSX, XLS, CSV. Maximum 25 MB. Every import must be reviewed before saving."})

@creator_required
def import_preview(request, pk):
    batch = get_object_or_404(QuestionImport, pk=pk)
    if batch.status != "PREVIEW": return redirect("question_list")
    if request.method == "POST":
        try:
            data = json.loads(request.POST.get("preview_json", "[]"))
            if not isinstance(data, list) or len(data) > 500: raise ValueError("Preview must be a list of at most 500 questions.")
            with transaction.atomic():
                for row in data:
                    if not isinstance(row, dict):
                        raise ValueError("Every imported question must be an object.")
                    text = str(row.get("text", "")).strip()
                    if not text: continue
                    options = row.get("options", [])
                    correct = row.get("correct_answer", {})
                    question_data = row.get("question_data", {})
                    if isinstance(options, str): options = json.loads(options or "[]")
                    if isinstance(correct, str): correct = json.loads(correct or "{}")
                    if isinstance(question_data, str): question_data = json.loads(question_data or "{}")
                    if not isinstance(options, list) or not isinstance(correct, (dict, list)) or not isinstance(question_data, dict):
                        raise ValueError("Options must be a list, the answer key must be an object or list, and question_data must be an object.")
                    question_type = row.get("question_type", "CUSTOM")
                    if question_type not in dict(Question._meta.get_field("question_type").choices): question_type = "CUSTOM"
                    form_data = {
                        "subject": str(row.get("subject", "Imported"))[:100] or "Imported",
                        "class_name": str(row.get("class_name", ""))[:40],
                        "chapter": str(row.get("chapter", ""))[:120],
                        "topic": str(row.get("topic", ""))[:120],
                        "question_type": question_type,
                        "text": text,
                        "passage": str(row.get("passage", "")),
                        "case_group": str(row.get("case_group", ""))[:80],
                        "marks": str(row.get("marks", 1)),
                        "negative_marks": str(row.get("negative_marks", 0)),
                        "positive_per_correct_option": str(row.get("positive_per_correct_option", 0)),
                        "deduction_per_wrong_option": str(row.get("deduction_per_wrong_option", 0)),
                        "evaluation_mode": row.get("evaluation_mode", "AUTO"),
                        "numerical_tolerance": str(row.get("numerical_tolerance", 0)),
                        "options_json": json.dumps(options, ensure_ascii=False),
                        "correct_answer_json": json.dumps(correct, ensure_ascii=False),
                        "question_data_json": json.dumps(question_data, ensure_ascii=False),
                    }
                    form = QuestionForm(form_data)
                    if not form.is_valid():
                        raise ValueError(f"Question '{text[:80]}' needs correction: {form.errors.as_text()}")
                    question = form.save(commit=False)
                    question.created_by = request.user
                    question.save()
            batch.status = "IMPORTED"; batch.save(update_fields=["status"])
            messages.success(request, "Reviewed questions were validated and added to the shared Question Bank.")
            return redirect("question_list")
        except Exception as exc:
            messages.error(request, f"Please correct the preview data before importing: {exc}")
    return render(request, "portal/import_preview.html", {"batch": batch, "preview_json": json.dumps(batch.preview_items, ensure_ascii=False, indent=2)})

@creator_required
def exam_list(request):
    return render(request, "portal/exam_list.html", {"exams": Exam.objects.all()})

@creator_required
def exam_create(request):
    if request.method == "POST":
        form = ExamForm(request.POST)
        if form.is_valid():
            exam = form.save(commit=False); exam.created_by = request.user; exam.save(); form.save_m2m()
            messages.success(request, "Exam draft created. Add questions before publishing.")
            return redirect("exam_detail", pk=exam.pk)
    else: form = ExamForm()
    return render(request, "portal/form_page.html", {"form": form, "title": "Create examination", "submit_label": "Create draft"})

@creator_required
def exam_edit(request, pk):
    exam = get_object_or_404(Exam, pk=pk)
    if exam.has_started:
        messages.error(request, "This examination version is locked. Create a new draft version to make changes.")
        return redirect("exam_detail", pk=exam.pk)
    if request.method == "POST":
        form = ExamForm(request.POST, instance=exam)
        if form.is_valid(): form.save(); messages.success(request, "Exam updated."); return redirect("exam_detail", pk=exam.pk)
    else: form = ExamForm(instance=exam)
    return render(request, "portal/form_page.html", {"form": form, "title": "Edit examination", "submit_label": "Save changes"})

@creator_required
def exam_detail(request, pk):
    exam = get_object_or_404(Exam, pk=pk)
    students = User.objects.filter(role="STUDENT", is_active=True).order_by("display_name")
    return render(request, "portal/exam_detail.html", {"exam": exam, "questions": exam.questions.all(), "grants": exam.grants.select_related("student"), "students": students})

def _exam_batch_session_key(request, exam):
    return f"exam_question_batch_v1_{request.user.pk}_{exam.pk}"


def _exam_batch_items(request, exam):
    items = request.session.get(_exam_batch_session_key(request, exam), [])
    return items if isinstance(items, list) else []


def _exam_batch_clear(request, exam, delete_images=True):
    key = _exam_batch_session_key(request, exam)
    items = request.session.get(key, [])
    if delete_images:
        for item in items if isinstance(items, list) else []:
            _question_batch_delete_image(item.get("image"))
    request.session.pop(key, None)


def _exam_batch_store_upload(request, exam, uploaded):
    if not uploaded:
        return ""
    extension = os.path.splitext(os.path.basename(uploaded.name))[1].lower()[:12]
    staged_name = f"question-images/exam-batch-staged/user-{request.user.pk}/exam-{exam.pk}/{uuid.uuid4().hex}{extension}"
    return default_storage.save(staged_name, uploaded)


def _exam_batch_render(request, exam, form, auto_selected=None):
    batch = _exam_batch_items(request, exam)
    return render(request, "portal/exam_add_question.html", {
        "exam": exam, "form": form, "bank": Question.objects.all().order_by("subject", "chapter")[:200],
        "auto_selected": auto_selected or [], "exam_batch_items": batch, "exam_batch_count": len(batch),
    })


@creator_required
def exam_add_question(request, pk):
    """Add one question or build a validated multi-question batch for a draft exam."""
    exam = get_object_or_404(Exam, pk=pk)
    if exam.has_started or exam.status != "DRAFT":
        messages.error(request, "This examination version is locked.")
        return redirect("exam_detail", pk=pk)
    session_key = f"auto_selected_questions_{exam.pk}"
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "save_exam_batch":
            batch = _exam_batch_items(request, exam)
            if not batch:
                messages.warning(request, "Add at least one question using Add Next Question before saving the batch.")
                return redirect("exam_add_question", pk=pk)
            try:
                with transaction.atomic():
                    for item in batch:
                        fields = dict(item.get("fields", {}))
                        ExamQuestion.objects.create(
                            exam=exam, order=exam.questions.count(),
                            question_type=fields.get("question_type", "SINGLE_MCQ"),
                            text=fields.get("text", ""), passage=fields.get("passage", ""),
                            section=fields.get("section", ""), case_group=fields.get("case_group", ""),
                            marks=fields.get("marks", "1"), negative_marks=fields.get("negative_marks", "0"),
                            positive_per_correct_option=fields.get("positive_per_correct_option", "0"),
                            deduction_per_wrong_option=fields.get("deduction_per_wrong_option", "0"),
                            evaluation_mode=fields.get("evaluation_mode", "AUTO"),
                            numerical_tolerance=fields.get("numerical_tolerance", "0"),
                            image=item.get("image", "") or None,
                            options=item.get("options", []), correct_answer=item.get("correct_answer", {}),
                            question_data=item.get("question_data", {}),
                        )
            except Exception:
                logger.exception("Unable to save exam question batch for exam %s", exam.pk)
                messages.error(request, "The question batch could not be saved. Your queued questions are still here; check the deployment logs or contact the Owner.")
                return redirect("exam_add_question", pk=pk)
            count = len(batch)
            _exam_batch_clear(request, exam, delete_images=False)
            messages.success(request, f"Added all {count} question(s) to the examination draft.")
            return redirect("exam_detail", pk=pk)
        if action == "remove_exam_batch_item":
            key = _exam_batch_session_key(request, exam)
            batch = _exam_batch_items(request, exam)
            remaining = []
            for item in batch:
                if item.get("key") == request.POST.get("batch_key"):
                    _question_batch_delete_image(item.get("image"))
                else:
                    remaining.append(item)
            request.session[key] = remaining
            return redirect("exam_add_question", pk=pk)
        if action == "clear_exam_batch":
            _exam_batch_clear(request, exam, delete_images=True)
            messages.info(request, "The queued examination questions were cleared.")
            return redirect("exam_add_question", pk=pk)
        if action == "bank":
            q = get_object_or_404(Question, pk=request.POST.get("question_id"))
            ExamQuestion.objects.create(exam=exam, source_question=q, order=exam.questions.count(), section=request.POST.get("section", ""),
                question_type=q.question_type, text=q.text, passage=q.passage, image=q.image, options=q.options, correct_answer=q.correct_answer,
                question_data=q.question_data, case_group=q.case_group, marks=q.marks, negative_marks=q.negative_marks, positive_per_correct_option=q.positive_per_correct_option,
                deduction_per_wrong_option=q.deduction_per_wrong_option, evaluation_mode=q.evaluation_mode, numerical_tolerance=q.numerical_tolerance)
            messages.success(request, "Question copied into the draft.")
            return redirect("exam_detail", pk=pk)
        if action == "auto":
            import random
            pool = Question.objects.all()
            for field in ["subject", "class_name", "chapter", "topic"]:
                value = request.POST.get(field, "").strip()
                if value: pool = pool.filter(**{f"{field}__iexact": value})
            try: quantity = max(1, min(100, int(request.POST.get("quantity", "1"))))
            except ValueError: quantity = 1
            candidates = list(pool)
            if not candidates:
                messages.error(request, "No questions match those filters.")
                return redirect("exam_add_question", pk=pk)
            chosen = random.sample(candidates, min(quantity, len(candidates)))
            request.session[session_key] = [q.pk for q in chosen]
            return _exam_batch_render(request, exam, AddExamQuestionForm(initial={"question_type": "SINGLE_MCQ", "marks": 1}), chosen)
        if action == "confirm_auto":
            chosen_ids = request.POST.getlist("question_ids")
            chosen = list(Question.objects.filter(pk__in=chosen_ids))
            if not chosen:
                messages.error(request, "Keep at least one selected question before confirming.")
                return redirect("exam_add_question", pk=pk)
            by_id = {str(q.pk): q for q in chosen}
            chosen = [by_id[qid] for qid in chosen_ids if qid in by_id]
            for q in chosen:
                ExamQuestion.objects.create(exam=exam, source_question=q, order=exam.questions.count(),
                    question_type=q.question_type, text=q.text, passage=q.passage, image=q.image, options=q.options,
                    correct_answer=q.correct_answer, question_data=q.question_data, case_group=q.case_group, marks=q.marks, negative_marks=q.negative_marks,
                    positive_per_correct_option=q.positive_per_correct_option, deduction_per_wrong_option=q.deduction_per_wrong_option,
                    evaluation_mode=q.evaluation_mode, numerical_tolerance=q.numerical_tolerance)
            request.session.pop(session_key, None)
            messages.success(request, f"{len(chosen)} reviewed question(s) copied into the examination draft.")
            return redirect("exam_detail", pk=pk)
        if action == "cancel_auto":
            request.session.pop(session_key, None)
            return redirect("exam_add_question", pk=pk)

        form = AddExamQuestionForm(request.POST, request.FILES)
        if form.is_valid():
            cleaned = form.cleaned_data
            uploaded = request.FILES.get("image")
            image_name = _exam_batch_store_upload(request, exam, uploaded) if uploaded else ""
            fields = {}
            for name in ["section", "question_type", "text", "passage", "case_group", "marks", "negative_marks", "positive_per_correct_option", "deduction_per_wrong_option", "evaluation_mode", "numerical_tolerance"]:
                value = cleaned.get(name)
                fields[name] = str(value) if isinstance(value, Decimal) else value
            batch = _exam_batch_items(request, exam)
            batch.append({"key": uuid.uuid4().hex, "fields": fields,
                          "options": cleaned.get("options", []), "correct_answer": cleaned.get("correct_answer", {}),
                          "question_data": cleaned.get("question_data", {}), "image": image_name,
                          "text_preview": " ".join((cleaned.get("text") or "").split())[:160],
                          "question_type_display": dict(Question._meta.get_field("question_type").choices).get(cleaned.get("question_type"), cleaned.get("question_type")),
                          "marks_display": str(cleaned.get("marks", 1))})
            request.session[_exam_batch_session_key(request, exam)] = batch
            request.session.modified = True
            messages.success(request, f"Question {len(batch)} added. Click Add Next Question to create another, or save the queued questions to the draft.")
            return redirect("exam_add_question", pk=pk)
    else:
        form = AddExamQuestionForm(initial={"question_type": "SINGLE_MCQ", "marks": 1})
    bank = Question.objects.all().order_by("subject", "chapter")[:200]
    preview_ids = request.session.get(session_key, [])
    auto_selected = list(Question.objects.filter(pk__in=preview_ids)) if preview_ids else []
    if preview_ids:
        by_id = {q.pk: q for q in auto_selected}
        auto_selected = [by_id[qid] for qid in preview_ids if qid in by_id]
    return _exam_batch_render(request, exam, form, auto_selected)

@creator_required
@require_POST
def exam_question_remove(request, pk, question_pk):
    exam = get_object_or_404(Exam, pk=pk)
    if exam.has_started or exam.status != "DRAFT": return HttpResponseForbidden("Published version is locked.")
    get_object_or_404(ExamQuestion, pk=question_pk, exam=exam).delete()
    messages.success(request, "Question removed from draft.")
    return redirect("exam_detail", pk=pk)

@creator_required
@require_POST
def exam_publish(request, pk):
    exam = get_object_or_404(Exam, pk=pk)
    if not exam.questions.exists(): messages.error(request, "Add at least one question before publishing.")
    else:
        exam.status = "PUBLISHED"; exam.save(update_fields=["status", "updated_at"])
        messages.success(request, "Examination published.")
    return redirect("exam_detail", pk=pk)

@creator_required
@require_POST
def exam_close(request, pk):
    exam = get_object_or_404(Exam, pk=pk); exam.is_closed = True; exam.save(update_fields=["is_closed", "updated_at"])
    messages.success(request, "New attempts are now closed. Active students can finish their own timers.")
    return redirect("exam_detail", pk=pk)

@creator_required
@require_POST
def exam_reopen(request, pk):
    exam = get_object_or_404(Exam, pk=pk)
    selected = request.POST.getlist("students")
    if selected:
        users = User.objects.filter(pk__in=selected, role="STUDENT", is_active=True)
        exam.assigned_students.add(*users)
    else:
        users = exam.assigned_students.filter(is_active=True)
    exam.is_closed = False; exam.save(update_fields=["is_closed", "updated_at"])
    for user in users: notify_user(user, "Examination reopened", f"{exam.title} is available to start or resume according to your attempt permissions.", reverse("student_exams"))
    messages.success(request, "Examination reopened. Notifications were sent to the selected students.")
    return redirect("exam_detail", pk=pk)

@creator_required
@require_POST
def exam_grant_attempt(request, pk, user_pk):
    exam = get_object_or_404(Exam, pk=pk)
    student = get_object_or_404(User, pk=user_pk, role="STUDENT")
    exam.assigned_students.add(student)
    grant, _ = ExamGrant.objects.get_or_create(exam=exam, student=student, defaults={"granted_by": request.user})
    grant.extra_attempts += 1; grant.granted_by = request.user; grant.save()
    notify_user(student, "Additional attempt granted", f"You have been granted an additional attempt for {exam.title}.", reverse("student_exams"))
    messages.success(request, "One additional attempt granted. It uses the original exam duration.")
    return redirect("exam_detail", pk=pk)

@creator_required
@require_POST
def exam_new_version(request, pk):
    original = get_object_or_404(Exam, pk=pk)
    clone = Exam.objects.create(
        title=original.title, subject=original.subject, class_name=original.class_name,
        description=original.description, instructions=original.instructions,
        duration_minutes=original.duration_minutes, start_at=original.start_at,
        availability_mode=original.availability_mode, is_closed=False, status="DRAFT",
        shuffle_questions=original.shuffle_questions, shuffle_options=original.shuffle_options,
        passing_percentage=original.passing_percentage, grade_ranges=original.grade_ranges,
        version=original.version + 1, previous_version=original, created_by=request.user,
    )
    clone.assigned_students.set(original.assigned_students.all())
    for q in original.questions.all():
        ExamQuestion.objects.create(
            exam=clone, source_question=q.source_question, section=q.section, order=q.order,
            question_type=q.question_type, text=q.text, passage=q.passage, image=q.image,
            options=q.options, correct_answer=q.correct_answer, question_data=q.question_data, marks=q.marks,
            negative_marks=q.negative_marks, positive_per_correct_option=q.positive_per_correct_option,
            deduction_per_wrong_option=q.deduction_per_wrong_option, evaluation_mode=q.evaluation_mode,
            numerical_tolerance=q.numerical_tolerance, case_group=q.case_group,
        )
    messages.success(request, f"A new draft version ({clone.version}) was created. Earlier attempts remain attached to the original version.")
    return redirect("exam_detail", pk=clone.pk)

@student_required
def student_exams(request):
    exams = Exam.objects.filter(assigned_students=request.user, status="PUBLISHED")
    return render(request, "portal/student_exams.html", {"exams": exams})

@student_required
def exam_instructions(request, pk):
    exam = get_object_or_404(Exam, pk=pk, assigned_students=request.user, status="PUBLISHED")
    if exam.is_closed and not ExamAttempt.objects.filter(exam=exam, student=request.user, status="IN_PROGRESS").exists():
        messages.error(request, "This examination is closed to new attempts."); return redirect("student_exams")
    if timezone.now() < exam.start_at:
        messages.info(request, f"This examination starts at {timezone.localtime(exam.start_at).strftime('%d %b %Y, %I:%M %p')}.")
    return render(request, "portal/exam_instructions.html", {"exam": exam})

@student_required
@require_POST
def exam_begin(request, pk):
    exam = get_object_or_404(Exam, pk=pk)
    if request.POST.get("acknowledge") != "yes":
        messages.error(request, "Please acknowledge the examination instructions before starting."); return redirect("exam_instructions", pk=pk)
    try:
        attempt = create_attempt(exam, request.user)
        request.session["active_exam_id"] = attempt.pk
        return redirect("exam_attempt", pk=attempt.pk)
    except ValueError as exc:
        messages.error(request, str(exc)); return redirect("student_exams")

@student_required
def exam_attempt(request, pk):
    attempt = get_object_or_404(ExamAttempt, pk=pk, student=request.user)
    if attempt.status == "IN_PROGRESS" and attempt.remaining_seconds <= 0:
        submit_attempt(attempt)
        return redirect("result_detail", pk=attempt.pk)
    if attempt.status != "IN_PROGRESS": return redirect("result_detail", pk=attempt.pk)
    answers = list(attempt.answers.select_related("question").all())
    if not answers:
        messages.error(request, "No questions were found in this attempt."); return redirect("student_exams")
    # Case/source groups can contain several linked sub-questions. Show the
    # shared passage or data table once, while keeping each question independent.
    seen_contexts = set()
    for item in answers:
        question = item.question
        data = question.question_data or {}
        table = data.get("table", {}) if isinstance(data, dict) else {}
        has_table = isinstance(table, dict) and bool(table.get("headers") and table.get("rows"))
        has_context = bool(question.passage) or (question.question_type == "DATA_INTERPRETATION" and has_table)
        if not has_context:
            item.show_context_material = False
            continue
        if question.case_group:
            context_key = (question.case_group, question.passage or "", json.dumps(table, sort_keys=True, ensure_ascii=False) if has_table else "")
            item.show_context_material = context_key not in seen_contexts
            seen_contexts.add(context_key)
        else:
            item.show_context_material = True
    return render(request, "portal/exam_attempt.html", {"attempt": attempt, "answers": answers, "first_answer": answers[0]})

@student_required
@require_POST
def answer_save(request, pk):
    # Find the student's attempt first, then report a completed attempt as a
    # normal conflict (409). Filtering by status in get_object_or_404 caused
    # harmless late autosaves to be recorded as technical 404 errors.
    attempt = get_object_or_404(ExamAttempt, pk=pk, student=request.user)
    if attempt.status != "IN_PROGRESS":
        return JsonResponse({
            "ok": False,
            "submitted": True,
            "message": "This examination has already been submitted. Your answers can no longer be changed.",
        }, status=409)
    if attempt.remaining_seconds <= 0:
        submit_attempt(attempt)
        request.session.pop("active_exam_id", None)
        return JsonResponse({"ok": False, "submitted": True, "message": "Time expired; your attempt was submitted."}, status=409)

    try:
        data = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({"ok": False, "message": "Invalid request body."}, status=400)
    if not isinstance(data, dict):
        return JsonResponse({"ok": False, "message": "Invalid answer data."}, status=400)
    try:
        question_id = int(data.get("question_id"))
    except (TypeError, ValueError):
        return JsonResponse({"ok": False, "message": "A valid question ID is required."}, status=400)

    answer = attempt.answers.filter(question_id=question_id).first()
    if answer is None:
        return JsonResponse({"ok": False, "message": "That question is not part of this examination attempt."}, status=400)

    if "answer" in data:
        answer.answer = data["answer"]
    if "is_review" in data:
        answer.is_review = bool(data["is_review"])
    answer.visited = True
    try:
        time_spent = max(0, int(data.get("time_spent_seconds", 0) or 0))
    except (TypeError, ValueError):
        time_spent = 0
    answer.time_spent_seconds = max(answer.time_spent_seconds, time_spent)
    answer.save()
    return JsonResponse({"ok": True, "saved_at": timezone.localtime(answer.updated_at).strftime("%H:%M:%S"), "remaining": attempt.remaining_seconds})

@student_required
@require_POST
def exam_submit(request, pk):
    attempt = get_object_or_404(ExamAttempt, pk=pk, student=request.user, status="IN_PROGRESS")
    # Student may voluntarily submit early; deadline submission is also enforced server-side.
    submit_attempt(attempt, force=True)
    request.session.pop("active_exam_id", None)
    messages.success(request, "Your examination has been submitted.")
    return redirect("result_detail", pk=attempt.pk)

@creator_required
def submissions_list(request):
    attempts = ExamAttempt.objects.select_related("exam", "student").filter(status__in=["SUBMITTED", "GRADED"]).order_by("-submitted_at")
    return render(request, "portal/submissions.html", {"attempts": attempts})

@creator_required
def grade_attempt(request, pk):
    attempt = get_object_or_404(ExamAttempt, pk=pk, status__in=["SUBMITTED", "GRADED"])
    answers = attempt.answers.select_related("question")
    if request.method == "POST":
        was_published = attempt.exam.results_published
        if was_published and request.POST.get("confirm_correction") != "yes":
            messages.error(request, "This result is already published. Confirm the correction before students see revised marks.")
            return redirect("grade_attempt", pk=pk)
        for answer in answers:
            raw = request.POST.get(f"marks_{answer.pk}")
            if raw is not None:
                try:
                    value = Decimal(raw)
                    if value < 0 or value > Decimal(answer.question.marks):
                        raise InvalidOperation
                    answer.marks_awarded = value
                    answer.feedback = request.POST.get(f"feedback_{answer.pk}", "")[:4000]
                    answer.evaluated = True
                    answer.save()
                except (InvalidOperation, ValueError):
                    messages.error(request, f"Enter a valid mark between 0 and {answer.question.marks} for every answer.")
                    return redirect("grade_attempt", pk=pk)
        attempt.total_awarded = sum((a.marks_awarded for a in answers), Decimal("0"))
        attempt.evaluated = all(a.evaluated for a in answers)
        attempt.status = "GRADED" if attempt.evaluated else "SUBMITTED"
        attempt.save()
        if was_published:
            notify_user(attempt.student, "Revised result published", f"Your marks for {attempt.exam.title} were corrected and the revised result is available.", reverse("result_detail", args=[attempt.pk]))
            messages.success(request, "Confirmed correction saved. The student has been notified of the revised result.")
        else:
            messages.success(request, "Evaluation saved. Publish results only after reviewing the marks.")
        return redirect("grade_attempt", pk=pk)
    return render(request, "portal/grade_attempt.html", {"attempt": attempt, "answers": answers, "result_already_published": attempt.exam.results_published})

@creator_required
@require_POST
def publish_results(request, pk):
    exam = get_object_or_404(Exam, pk=pk)
    pending = exam.attempts.filter(status="SUBMITTED", evaluated=False).exists()
    if pending:
        messages.error(request, "Some submitted attempts still need manual evaluation. Finish grading before publishing results.")
        return redirect("exam_detail", pk=exam.pk)
    exam.results_published = True; exam.save(update_fields=["results_published", "updated_at"])
    for attempt in exam.attempts.filter(status__in=["SUBMITTED", "GRADED"]):
        notify_user(attempt.student, "Results published", f"Results for {exam.title} are now available.", reverse("result_detail", args=[attempt.pk]))
    messages.success(request, "Results published to all Student accounts, as approved.")
    return redirect("exam_detail", pk=pk)

@login_required
def result_detail(request, pk):
    attempt = get_object_or_404(ExamAttempt, pk=pk)
    if request.user.role == "STUDENT" and not attempt.exam.results_published:
        return HttpResponseForbidden("Results are not published yet.")
    # Approved policy: all students can see every student's published records.
    if request.user.role == "STUDENT" and attempt.exam.results_published is False: return HttpResponseForbidden()
    answers = attempt.answers.select_related("question").all()
    total = attempt.exam.total_marks or Decimal("0")
    percentage = (attempt.total_awarded / total * Decimal("100")) if total else Decimal("0")
    grade = "-"
    for label, bounds in (attempt.exam.grade_ranges or {}).items():
        try:
            if Decimal(str(bounds["min"])) <= percentage <= Decimal(str(bounds["max"])): grade = label
        except Exception: pass
    passed = percentage >= decimal_value(attempt.exam.passing_percentage)
    return render(request, "portal/result_detail.html", {"attempt": attempt, "answers": answers, "total": total, "percentage": percentage, "grade": grade, "passed": passed, "recheck_requests": attempt.recheck_requests.all()})

@student_required
def shared_results(request):
    attempts = ExamAttempt.objects.filter(exam__results_published=True, status__in=["SUBMITTED", "GRADED"]).select_related("exam", "student")
    by_exam = {}
    for attempt in attempts:
        total = attempt.exam.total_marks or Decimal("0")
        percentage = (attempt.total_awarded / total * Decimal("100")) if total else Decimal("0")
        correct = sum(1 for answer in attempt.answers.select_related("question") if answer.evaluated and answer.marks_awarded >= answer.question.marks)
        by_exam.setdefault(attempt.exam_id, []).append({"attempt": attempt, "percentage": percentage, "correct": correct, "time": attempt.time_spent_seconds})
    rank_rows = []
    for _exam_id, rows in by_exam.items():
        rows.sort(key=lambda row: (-row["percentage"], -row["correct"], row["time"]))
        rank = 0; previous = None
        for index, row in enumerate(rows, 1):
            key = (row["percentage"], row["correct"], row["time"])
            if key != previous: rank = index
            row["rank"] = rank; previous = key; rank_rows.append(row)
    rank_rows.sort(key=lambda row: (row["attempt"].exam.title.casefold(), row["rank"], row["attempt"].student.display_name.casefold()))
    return render(request, "portal/shared_results.html", {"rows": rank_rows})

@login_required
def download_result_pdf(request, pk):
    attempt = get_object_or_404(ExamAttempt, pk=pk)
    if request.user.role == "STUDENT" and not attempt.exam.results_published: return HttpResponseForbidden()
    from io import BytesIO
    from html import escape
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak, KeepTogether
    total = attempt.exam.total_marks or Decimal("0")
    percentage = (attempt.total_awarded / total * Decimal("100")) if total else Decimal("0")
    grade = "-"
    for label, bounds in (attempt.exam.grade_ranges or {}).items():
        try:
            if Decimal(str(bounds["min"])) <= percentage <= Decimal(str(bounds["max"])): grade = label
        except Exception: pass
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=18*mm, leftMargin=18*mm, topMargin=18*mm, bottomMargin=18*mm)
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="Question", parent=styles["Heading3"], fontSize=10, leading=14, spaceBefore=10, spaceAfter=5))
    styles.add(ParagraphStyle(name="BodySmall", parent=styles["BodyText"], fontSize=9, leading=12, spaceAfter=4))
    story = [Paragraph("VISION CBSE WITH AI", styles["Title"]), Paragraph(escape(attempt.exam.title), styles["Heading2"]),
             Paragraph(f"Student: {escape(attempt.student.display_name)}", styles["BodyText"]),
             Paragraph(f"Score: {attempt.total_awarded} / {total} &nbsp; | &nbsp; {percentage:.2f}% &nbsp; | &nbsp; Grade: {escape(grade)} &nbsp; | &nbsp; {'PASS' if percentage >= decimal_value(attempt.exam.passing_percentage) else 'FAIL'}", styles["BodyText"]), Spacer(1, 8)]
    def readable_answer(question, value):
        value = value if isinstance(value, (dict, list)) else {"value": value}
        kind = getattr(question, "answer_type", question.question_type)
        options = {str(item.get("key")): str(item.get("text", "")) for item in (question.options or []) if isinstance(item, dict)}
        def choice(key):
            key = str(key)
            return f"{key}. {options[key]}" if key in options and options[key] else key
        if kind in {"SINGLE_MCQ", "ASSERTION_REASON", "TRUE_FALSE"}:
            return choice(value.get("value", "")) or "—"
        if kind == "MULTI_MCQ":
            return ", ".join(choice(item) for item in value.get("values", [])) or "—"
        if kind == "FILL_BLANK":
            items = value.get("values", value.get("blanks", []))
            if isinstance(items, list): return " | ".join(str(item) for item in items) or "—"
        if kind == "MATCH_COLUMNS":
            matches = value.get("matches", value.get("pairs", {}))
            left = {str(item.get("key")): str(item.get("text", "")) for item in (question.question_data or {}).get("column_a", []) if isinstance(item, dict)}
            right = {str(item.get("key")): str(item.get("text", "")) for item in (question.question_data or {}).get("column_b", []) if isinstance(item, dict)}
            return "; ".join(f"{key} ({left.get(str(key), '')}) → {item} ({right.get(str(item), '')})" for key, item in matches.items()) if isinstance(matches, dict) and matches else "—"
        if kind == "STEPWISE" and isinstance(value.get("steps"), list):
            return " | ".join(str(step.get("value", "")) for step in value["steps"] if isinstance(step, dict)) or "—"
        return str(value.get("expression", value.get("value", "—")))

    for index, answer in enumerate(attempt.answers.select_related("question").all(), 1):
        question = answer.question
        student_answer = readable_answer(question, answer.answer)
        correct_answer = readable_answer(question, question.correct_answer)
        parts = [Paragraph(f"Question {index} — {escape(question.get_question_type_display())} — {answer.marks_awarded} / {question.marks} marks", styles["Question"])]
        if question.passage:
            parts.append(Paragraph(f"Supporting material: {escape(question.passage).replace(chr(10), '<br/>')}", styles["BodySmall"]))
        if question.question_type == "ASSERTION_REASON":
            parts.append(Paragraph(f"Assertion (A): {escape((question.question_data or {}).get('assertion', ''))}", styles["BodySmall"]))
            parts.append(Paragraph(f"Reason (R): {escape((question.question_data or {}).get('reason', ''))}", styles["BodySmall"]))
        prompt_text = escape(question.text).replace("[[blank]]", "____________")
        parts.append(Paragraph(prompt_text.replace("\n", "<br/>"), styles["BodySmall"]))
        if question.question_type == "DATA_INTERPRETATION":
            table_data = (question.question_data or {}).get("table", {})
            headers, rows = table_data.get("headers", []), table_data.get("rows", [])
            if headers and rows:
                parts.append(Table([[Paragraph(escape(str(cell)), styles["BodySmall"]) for cell in headers]] + [[Paragraph(escape(str(cell)), styles["BodySmall"]) for cell in row] for row in rows], repeatRows=1, style=TableStyle([("GRID", (0,0), (-1,-1), .4, colors.grey), ("BACKGROUND", (0,0), (-1,0), colors.whitesmoke)])))
        parts.extend([Paragraph(f"Your answer: {escape(student_answer)}", styles["BodySmall"]),
                      Paragraph(f"Correct answer: {escape(correct_answer)}", styles["BodySmall"])])
        if answer.feedback:
            parts.append(Paragraph(f"Examiner comment: {escape(answer.feedback)}", styles["BodySmall"]))
        story.append(KeepTogether(parts))
    doc.build(story)
    buffer.seek(0)
    response = HttpResponse(buffer.getvalue(), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="vision-result-{attempt.pk}.pdf"'
    return response

@creator_required
def download_exam_excel(request, pk):
    from openpyxl import Workbook
    exam = get_object_or_404(Exam, pk=pk)
    wb = Workbook(); ws = wb.active; ws.title = "Results"
    ws.append(["Student", "Attempt", "Marks", "Maximum marks", "Percentage", "Submitted at", "Time taken (seconds)"])
    total = exam.total_marks or Decimal("0")
    for attempt in exam.attempts.filter(status__in=["SUBMITTED", "GRADED"]).select_related("student"):
        pct = (attempt.total_awarded / total * Decimal("100")) if total else Decimal("0")
        ws.append([attempt.student.display_name, attempt.attempt_number, float(attempt.total_awarded), float(total), float(pct), attempt.submitted_at.isoformat() if attempt.submitted_at else "", attempt.time_spent_seconds])
    response = HttpResponse(content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="exam-{exam.pk}-results.xlsx"'
    wb.save(response); return response

@student_required
def create_recheck(request, pk):
    attempt = get_object_or_404(ExamAttempt, pk=pk, student=request.user, exam__results_published=True)
    eligible = attempt.answers.select_related("question")
    if request.method == "POST":
        selected = request.POST.getlist("answers")
        if request.POST.get("entire_exam") == "yes":
            selected = list(eligible.values_list("pk", flat=True))
        if not selected: messages.error(request, "Select at least one question."); return redirect("create_recheck", pk=pk)
        selected_answers = [eligible.filter(pk=answer_id).first() for answer_id in selected]
        selected_answers = [answer for answer in selected_answers if answer]
        if not selected_answers:
            messages.error(request, "Select at least one valid question.")
            return redirect("create_recheck", pk=pk)
        missing_explanations = [answer.pk for answer in selected_answers if not request.POST.get(f"explanation_{answer.pk}", "").strip()]
        if missing_explanations:
            messages.error(request, "Write an explanation for every selected question.")
            return redirect("create_recheck", pk=pk)
        recheck = RecheckRequest.objects.create(attempt=attempt, student=request.user)
        for answer in selected_answers:
            explanation = request.POST.get(f"explanation_{answer.pk}", "").strip()
            RecheckItem.objects.create(request=recheck, answer=answer, explanation=explanation)
        if not recheck.items.exists(): recheck.delete(); messages.error(request, "Add an explanation for at least one selected question.")
        else:
            notify_role_or_users("Rechecking request submitted", f"{request.user.display_name} requested rechecking for {attempt.exam.title}.", audience="ADMINS", url=reverse("recheck_admin_list"))
            messages.success(request, "Your rechecking request was submitted.")
        return redirect("result_detail", pk=pk)
    return render(request, "portal/recheck_create.html", {"attempt": attempt, "answers": eligible})

@creator_required
def recheck_admin_list(request):
    return render(request, "portal/recheck_admin_list.html", {"requests": RecheckRequest.objects.select_related("attempt", "student").all()})

@creator_required
def recheck_admin_detail(request, pk):
    recheck = get_object_or_404(RecheckRequest, pk=pk)
    if request.method == "POST":
        status = request.POST.get("status")
        if status not in dict(RecheckRequest.STATUS): status = "UNDER_REVIEW"
        if status == "MARKS_CHANGED" and request.POST.get("confirm_correction") != "yes":
            messages.error(request, "Tick the correction confirmation before publishing revised marks.")
            return redirect("recheck_admin_detail", pk=pk)
        revised_values = {}
        if status == "MARKS_CHANGED":
            for item in recheck.items.select_related("answer__question"):
                raw = request.POST.get(f"marks_{item.pk}")
                try: value = Decimal(raw)
                except (InvalidOperation, TypeError, ValueError):
                    messages.error(request, "Enter a valid revised mark for every selected question.")
                    return redirect("recheck_admin_detail", pk=pk)
                if value < 0 or value > Decimal(item.answer.question.marks):
                    messages.error(request, "Revised marks must be between zero and the question's maximum marks.")
                    return redirect("recheck_admin_detail", pk=pk)
                revised_values[item.answer_id] = value
        recheck.status = status; recheck.reviewed_by = request.user; recheck.save()
        if status in {"MARKS_CHANGED", "NO_CHANGE", "REJECTED"}:
            if status == "MARKS_CHANGED":
                for answer_id, value in revised_values.items():
                    ExamAnswer.objects.filter(pk=answer_id).update(marks_awarded=value, updated_at=timezone.now())
                total = sum((a.marks_awarded for a in recheck.attempt.answers.all()), Decimal("0"))
                recheck.attempt.total_awarded = total; recheck.attempt.save(update_fields=["total_awarded"])
            notify_user(recheck.student, f"Rechecking update: {recheck.get_status_display()}", f"Your rechecking request for {recheck.attempt.exam.title} has been updated.", reverse("result_detail", args=[recheck.attempt.pk]))
        messages.success(request, "Rechecking request updated.")
        return redirect("recheck_admin_detail", pk=pk)
    return render(request, "portal/recheck_admin_detail.html", {"recheck": recheck})

@creator_required
def announcement_list(request):
    return render(request, "portal/announcement_list.html", {"announcements": Announcement.objects.all()})

@creator_required
def announcement_create(request):
    if request.method == "POST":
        form = AnnouncementForm(request.POST)
        if form.is_valid():
            ann = form.save(commit=False); ann.created_by = request.user; ann.save(); form.save_m2m()
            notify_role_or_users(ann.title, ann.body, ann.audience, ann.recipients.all(), reverse("dashboard"))
            messages.success(request, "Announcement published.")
            return redirect("announcement_list")
    else: form = AnnouncementForm()
    return render(request, "portal/form_page.html", {"form": form, "title": "Create announcement", "submit_label": "Publish announcement"})

@creator_required
def announcement_update(request, pk):
    announcement = get_object_or_404(Announcement, pk=pk)
    if request.method == "POST":
        form = AnnouncementForm(request.POST, instance=announcement)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.save()
            form.save_m2m()
            messages.success(request, "Announcement updated.")
            return redirect("announcement_list")
    else:
        form = AnnouncementForm(instance=announcement)
    return render(request, "portal/form_page.html", {"form": form, "title": "Edit announcement", "submit_label": "Save announcement"})

@creator_required
@require_POST
def announcement_delete(request, pk):
    announcement = get_object_or_404(Announcement, pk=pk)
    announcement.delete()
    messages.success(request, "Announcement deleted.")
    return redirect("announcement_list")

@login_required
def announcements_for_user(request):
    items = [a for a in Announcement.objects.filter(is_active=True).order_by("-created_at") if a.visible_to(request.user)]
    return render(request, "portal/announcements.html", {"announcements": items})

@owner_required
def manual_backup(request):
    """JSON data backup. Media objects remain in Supabase Storage and are listed in manifest."""
    if request.method == "POST":
        from django.core import serializers
        from django.apps import apps
        models = [m for m in apps.get_models() if m._meta.app_label == "portal"]
        payload = []
        for model in models:
            if model.__name__ in {"LoginThrottle", "TechnicalError"}: continue
            excluded = {"User": {"password", "last_login"}, "SiteConfiguration": {"shared_password_hash"}}.get(model.__name__, set())
            fields = [field.name for field in model._meta.fields if field.name not in excluded]
            payload.extend(json.loads(serializers.serialize("json", model.objects.all(), fields=fields)))
        buffer = ContentFile(json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))
        response = HttpResponse(buffer.read(), content_type="application/json")
        response["Content-Disposition"] = f'attachment; filename="vision-cbse-data-backup-{timezone.now().date()}.json"'
        return response
    return render(request, "portal/backup.html")

@creator_required
def exam_analytics(request, pk):
    exam = get_object_or_404(Exam, pk=pk)
    attempts = exam.attempts.filter(status__in=["SUBMITTED", "GRADED"])
    total = exam.total_marks or Decimal("0")
    stats = []
    for a in attempts.select_related("student"):
        pct = (a.total_awarded / total * Decimal("100")) if total else Decimal("0")
        stats.append({"student": a.student, "marks": a.total_awarded, "percentage": round(pct, 2), "time": a.time_spent_seconds})
    return render(request, "portal/analytics.html", {"exam": exam, "stats": stats, "average": round(sum((x["percentage"] for x in stats), Decimal("0"))/len(stats), 2) if stats else 0})
