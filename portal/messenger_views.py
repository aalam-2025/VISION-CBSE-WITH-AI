import mimetypes
import os
from datetime import timedelta
from django.conf import settings
from django.contrib import messages as flash
from django.contrib.auth.decorators import login_required
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import Q, Count
from django.http import JsonResponse, HttpResponseForbidden, Http404, FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.text import get_valid_filename
from django.views.decorators.http import require_POST
from django.core.exceptions import ValidationError
from .models import (
    User, Notification, Conversation, ConversationMember, ChatMessage,
    ChatDelivery, ChatReaction, ChatTyping,
)
from .storage_utils import upload_is_allowed

PRESENCE_ONLINE_SECONDS = 90
TYPING_ACTIVE_SECONDS = 8
CHAT_POLL_SECONDS = 5
MAX_CHAT_UPLOAD_BYTES = 25 * 1024 * 1024
ALLOWED_CHAT_EXTENSIONS = {
    "png", "jpg", "jpeg", "webp", "gif", "pdf", "txt", "csv",
    "doc", "docx", "xls", "xlsx", "ppt", "pptx",
}
ALLOWED_REACTIONS = ["👍", "❤️", "😂", "🎉", "🤔", "👏"]


def _heartbeat(user):
    User.objects.filter(pk=user.pk).update(last_seen_at=timezone.now())


def _online(user):
    return bool(user.last_seen_at and user.last_seen_at >= timezone.now() - timedelta(seconds=PRESENCE_ONLINE_SECONDS))


def _member_or_404(request, conversation_id):
    return get_object_or_404(
        ConversationMember.objects.select_related("conversation", "conversation__created_by"),
        conversation_id=conversation_id,
        user=request.user,
        is_active=True,
    )


def _group_can_manage(request, member):
    return member.conversation.kind == "GROUP" and (request.user.role == "OWNER" or member.role == "ADMIN" or member.conversation.created_by_id == request.user.pk)


def _message_status(message, viewer):
    active_recipients = message.conversation.memberships.filter(is_active=True).exclude(user_id=message.sender_id).values_list("user_id", flat=True)
    receipts = list(message.deliveries.filter(user_id__in=active_recipients).values_list("delivered_at", "read_at"))
    if not receipts:
        return "Sent"
    if all(read_at is not None for _, read_at in receipts):
        return "Read"
    if all(delivered_at is not None for delivered_at, _ in receipts):
        return "Delivered"
    return "Sent"


def _chat_attachment_size(message):
    try:
        return message.attachment.size if message.attachment else 0
    except (OSError, ValueError, NotImplementedError):
        return 0


def _chat_storage_bytes():
    total = 0
    for message in ChatMessage.objects.exclude(attachment="").only("attachment"):
        total += _chat_attachment_size(message)
    return total


@login_required
def presence_ping(request):
    if request.method != "POST":
        return JsonResponse({"ok": False}, status=405)
    now = timezone.now()
    User.objects.filter(pk=request.user.pk).update(last_seen_at=now)
    # The user has an active authenticated page, so pending message deliveries have reached their account.
    ChatDelivery.objects.filter(user=request.user, delivered_at__isnull=True).update(delivered_at=now)
    return JsonResponse({"ok": True, "online": True})


def profile_presence_feed(request):
    """Return profile availability to visitors who passed the shared site gate.

    This endpoint is intentionally usable before individual profile login so
    the common profile-selection screen can refresh status badges. It does not
    accept or update a user heartbeat; only authenticated sessions establish
    a profile's online presence.
    """
    if not request.session.get("site_gate_ok"):
        return JsonResponse({"detail": "Website access is required."}, status=403)
    if request.method != "GET":
        return JsonResponse({"detail": "GET required."}, status=405)

    now = timezone.now()
    cutoff = now - timedelta(seconds=PRESENCE_ONLINE_SECONDS)
    profiles = User.objects.filter(is_active=True).values(
        "pk", "last_seen_at"
    )
    rows = []
    for profile in profiles:
        last_seen = profile["last_seen_at"]
        rows.append({
            "id": profile["pk"],
            "online": bool(last_seen and last_seen >= cutoff),
            "last_seen": last_seen.isoformat() if last_seen else None,
        })
    return JsonResponse({"users": rows, "server_time": now.isoformat()})


@login_required
def presence_directory(request):
    _heartbeat(request.user)
    users = list(User.objects.filter(is_active=True).order_by("display_name", "username"))
    now = timezone.now()
    for user in users:
        user.is_online_now = bool(user.last_seen_at and user.last_seen_at >= now - timedelta(seconds=PRESENCE_ONLINE_SECONDS))
    return render(request, "portal/presence_directory.html", {"people": users})


@login_required
def presence_feed(request):
    _heartbeat(request.user)
    now = timezone.now()
    users = User.objects.filter(is_active=True).order_by("display_name").values(
        "id", "display_name", "username", "last_seen_at", "role"
    )
    rows = []
    for user in users:
        last_seen = user["last_seen_at"]
        online = bool(last_seen and last_seen >= now - timedelta(seconds=PRESENCE_ONLINE_SECONDS))
        rows.append({"id": user["id"], "name": user["display_name"] or user["username"],
                     "online": online, "last_seen": last_seen.isoformat() if last_seen else None})
    return JsonResponse({"users": rows, "server_time": now.isoformat()})


@login_required
def messenger_home(request):
    _heartbeat(request.user)
    conversations = Conversation.objects.filter(
        memberships__user=request.user, memberships__is_active=True
    ).annotate(active_member_count=Count("memberships", filter=Q(memberships__is_active=True))).order_by("-updated_at")
    members = ConversationMember.objects.filter(user=request.user, is_active=True).select_related("conversation")
    member_map = {m.conversation_id: m for m in members}
    cards = []
    for conversation in conversations:
        member = member_map.get(conversation.pk)
        if not member:
            continue
        last_message = conversation.messages.filter(created_at__gt=member.cleared_at).select_related("sender").order_by("-created_at").first() if member.cleared_at else conversation.messages.select_related("sender").order_by("-created_at").first()
        unread = ChatDelivery.objects.filter(message__conversation=conversation, user=request.user, read_at__isnull=True).count()
        if member.cleared_at:
            unread = ChatDelivery.objects.filter(message__conversation=conversation, user=request.user,
                message__created_at__gt=member.cleared_at, read_at__isnull=True).count()
        title = conversation.name if conversation.kind == "GROUP" else "Direct chat"
        if conversation.kind == "DIRECT":
            other = conversation.memberships.filter(is_active=True).exclude(user=request.user).select_related("user").first()
            title = other.user.display_name if other else "Direct conversation"
            conversation.other_user = other.user if other else None
            conversation.other_online = _online(other.user) if other else False
        cards.append({"conversation": conversation, "member": member, "title": title,
                      "last_message": last_message, "unread": unread,
                      "other_user": getattr(conversation, "other_user", None),
                      "other_online": getattr(conversation, "other_online", False)})
    contacts = User.objects.filter(is_active=True).exclude(pk=request.user.pk).order_by("display_name")
    now = timezone.now()
    for contact in contacts:
        contact.is_online_now = bool(contact.last_seen_at and contact.last_seen_at >= now - timedelta(seconds=PRESENCE_ONLINE_SECONDS))
    storage_bytes = _chat_storage_bytes() if request.user.role == "OWNER" else 0
    return render(request, "portal/messenger_home.html", {
        "chat_cards": cards, "contacts": contacts, "chat_storage_bytes": storage_bytes,
        "chat_storage_mb": round(storage_bytes / (1024 * 1024), 2),
    })


@login_required
@require_POST
def start_direct_chat(request, user_pk):
    _heartbeat(request.user)
    other = get_object_or_404(User, pk=user_pk, is_active=True)
    if other.pk == request.user.pk:
        flash.error(request, "You cannot start a personal chat with yourself.")
        return redirect("messenger_home")
    direct_key = ":".join(str(pk) for pk in sorted([request.user.pk, other.pk]))
    with transaction.atomic():
        conversation, _ = Conversation.objects.get_or_create(
            direct_key=direct_key,
            defaults={"kind": "DIRECT", "created_by": request.user},
        )
        for participant in (request.user, other):
            chat_member, _ = ConversationMember.objects.get_or_create(conversation=conversation, user=participant,
                defaults={"role": "ADMIN", "is_active": True})
            if not chat_member.is_active:
                chat_member.is_active = True
                chat_member.save(update_fields=["is_active"])
    return redirect("messenger_chat", conversation_id=conversation.pk)


@login_required
@require_POST
def create_group_chat(request):
    _heartbeat(request.user)
    name = (request.POST.get("name") or "").strip()[:120]
    member_ids = list(dict.fromkeys(int(x) for x in request.POST.getlist("members") if str(x).isdigit()))
    members = list(User.objects.filter(pk__in=member_ids, is_active=True))
    if not name:
        flash.error(request, "Enter a name for the group.")
        return redirect("messenger_home")
    if len(members) < 1:
        flash.error(request, "Choose at least one other member for the group.")
        return redirect("messenger_home")
    with transaction.atomic():
        conversation = Conversation.objects.create(kind="GROUP", name=name, created_by=request.user)
        ConversationMember.objects.create(conversation=conversation, user=request.user, role="ADMIN")
        for user in members:
            if user.pk != request.user.pk:
                ConversationMember.objects.get_or_create(conversation=conversation, user=user, defaults={"role": "MEMBER"})
                Notification.objects.create(user=user, title=f"Added to {name}", body=f"{request.user.display_name or request.user.username} added you to a VISION Messenger group.", url=reverse("messenger_chat", kwargs={"conversation_id": conversation.pk}))
    return redirect("messenger_chat", conversation_id=conversation.pk)


@login_required
def messenger_chat(request, conversation_id):
    _heartbeat(request.user)
    member = _member_or_404(request, conversation_id)
    conversation = member.conversation
    qs = ChatMessage.objects.filter(conversation=conversation)
    if member.cleared_at:
        qs = qs.filter(created_at__gt=member.cleared_at)
    search = (request.GET.get("q") or "").strip()[:120]
    if search:
        qs = qs.filter(Q(content__icontains=search) | Q(attachment_name__icontains=search))
    all_messages = list(qs.select_related("sender", "reply_to", "reply_to__sender").prefetch_related("reactions", "reactions__user", "deliveries").order_by("-created_at")[:100])
    all_messages.reverse()
    now = timezone.now()
    member.last_read_at = now
    member.save(update_fields=["last_read_at"])
    ChatDelivery.objects.filter(message__conversation=conversation, user=request.user, read_at__isnull=True).update(delivered_at=now, read_at=now)
    # A message is delivered when it reaches a participant's chat poll and read when the chat is open.
    for message in all_messages:
        message.delivery_label = _message_status(message, request.user) if message.sender_id == request.user.pk else ""
        message.can_edit = message.sender_id == request.user.pk and message.created_at >= now - timedelta(minutes=30)
        message.attachment_is_image = os.path.splitext(message.attachment_name or "")[1].lower() in {".png", ".jpg", ".jpeg", ".webp", ".gif"}
        if message.sender_id != request.user.pk:
            ChatDelivery.objects.update_or_create(message=message, user=request.user,
                defaults={"delivered_at": now, "read_at": now})
    other_members = list(conversation.memberships.filter(is_active=True).exclude(user=request.user).select_related("user").order_by("user__display_name"))
    for item in other_members:
        item.is_online_now = _online(item.user)
    typing_users = ChatTyping.objects.filter(conversation=conversation, updated_at__gte=now - timedelta(seconds=TYPING_ACTIVE_SECONDS)).exclude(user=request.user).select_related("user")
    conversation_display_name = conversation.name if conversation.kind == "GROUP" else (other_members[0].user.display_name if other_members else "Direct chat")
    return render(request, "portal/messenger_chat.html", {
        "conversation": conversation, "conversation_display_name": conversation_display_name,
        "membership": member, "chat_messages": all_messages,
        "other_members": other_members, "typing_users": typing_users, "search": search,
        "can_manage_group": _group_can_manage(request, member), "active_member_count": conversation.memberships.filter(is_active=True).count(), "all_users": User.objects.filter(is_active=True).exclude(pk__in=conversation.memberships.values_list("user_id", flat=True)).order_by("display_name"),
        "reactions": ALLOWED_REACTIONS,
    })


@login_required
@require_POST
def send_chat_message(request, conversation_id):
    member = _member_or_404(request, conversation_id)
    conversation = member.conversation
    content = (request.POST.get("content") or "").strip()[:10000]
    upload = request.FILES.get("attachment")
    reply_id = request.POST.get("reply_to")
    reply_to = None
    if reply_id and str(reply_id).isdigit():
        reply_to = get_object_or_404(ChatMessage, pk=int(reply_id), conversation=conversation)
        if member.cleared_at and reply_to.created_at <= member.cleared_at:
            raise Http404
    if not content and not upload:
        flash.error(request, "Write a message or attach a file.")
        return redirect("messenger_chat", conversation_id=conversation.pk)
    if upload:
        ext = os.path.splitext(upload.name)[1].lower().lstrip(".")
        if ext not in ALLOWED_CHAT_EXTENSIONS:
            flash.error(request, "That file type is not allowed in chat.")
            return redirect("messenger_chat", conversation_id=conversation.pk)
        if upload.size > MAX_CHAT_UPLOAD_BYTES:
            flash.error(request, "Chat attachments must be 25 MB or smaller.")
            return redirect("messenger_chat", conversation_id=conversation.pk)
        allowed, warning = upload_is_allowed(upload.size)
        if not allowed:
            flash.error(request, warning or "The website storage limit has been reached.")
            return redirect("messenger_chat", conversation_id=conversation.pk)
    message = ChatMessage.objects.create(conversation=conversation, sender=request.user,
        content=content, reply_to=reply_to, attachment=upload,
        attachment_name=get_valid_filename(upload.name)[:255] if upload else "")
    recipients = list(conversation.memberships.filter(is_active=True).exclude(user=request.user).select_related("user"))
    for recipient in recipients:
        ChatDelivery.objects.get_or_create(message=message, user=recipient.user)
        Notification.objects.create(user=recipient.user, title=f"New message from {request.user.display_name or request.user.username}",
            body=(content[:160] if content else f"Shared a file: {message.attachment_name}"),
            url=reverse("messenger_chat", kwargs={"conversation_id": conversation.pk}))
    conversation.updated_at = timezone.now()
    conversation.last_message_at = message.created_at
    conversation.save(update_fields=["updated_at", "last_message_at"])
    return redirect("messenger_chat", conversation_id=conversation.pk)


@login_required
def chat_poll(request, conversation_id):
    member = _member_or_404(request, conversation_id)
    _heartbeat(request.user)
    conversation = member.conversation
    now = timezone.now()
    qs = ChatMessage.objects.filter(conversation=conversation)
    if member.cleared_at:
        qs = qs.filter(created_at__gt=member.cleared_at)
    search = (request.GET.get("q") or "").strip()[:120]
    if search:
        qs = qs.filter(Q(content__icontains=search) | Q(attachment_name__icontains=search))
    # A compact full window sync keeps edits, deletions and reactions consistent
    # across participants without requiring a separate event-stream service.
    rows = list(qs.select_related("sender", "reply_to", "reply_to__sender")
                .prefetch_related("reactions", "reactions__user", "deliveries")
                .order_by("-pk")[:100])
    rows.reverse()
    messages_data = []
    for item in rows:
        if item.sender_id != request.user.pk:
            ChatDelivery.objects.update_or_create(message=item, user=request.user,
                defaults={"delivered_at": now, "read_at": now})
        messages_data.append({
            "id": item.pk, "sender_id": item.sender_id,
            "sender": (item.sender.display_name or item.sender.username) if item.sender else "Former member",
            "mine": item.sender_id == request.user.pk,
            "content": item.content,
            "created_at": item.created_at.isoformat(),
            "reply_to": ({"id": item.reply_to_id, "sender": ((item.reply_to.sender.display_name or item.reply_to.sender.username) if item.reply_to.sender else "Former member"),
                          "content": item.reply_to.content[:180]} if item.reply_to_id else None),
            "attachment_name": item.attachment_name,
            "attachment_is_image": os.path.splitext(item.attachment_name or "")[1].lower() in {".png", ".jpg", ".jpeg", ".webp", ".gif"},
            "attachment_url": reverse("chat_attachment", kwargs={"conversation_id": conversation.pk, "message_id": item.pk}) if item.attachment else "",
            "status": _message_status(item, request.user) if item.sender_id == request.user.pk else "",
            "reactions": list(item.reactions.values("emoji").annotate(count=Count("id"))),
            "react_url": reverse("react_chat_message", kwargs={"conversation_id": conversation.pk, "message_id": item.pk}),
            "delete_url": reverse("delete_chat_message", kwargs={"conversation_id": conversation.pk, "message_id": item.pk}),
            "edit_url": reverse("edit_chat_message", kwargs={"conversation_id": conversation.pk, "message_id": item.pk}),
            "reply_url": reverse("messenger_chat", kwargs={"conversation_id": conversation.pk}),
            "can_delete": item.sender_id == request.user.pk or request.user.role == "OWNER" or _group_can_manage(request, member),
            "can_edit": item.sender_id == request.user.pk and item.created_at >= now - timedelta(minutes=30),
            "is_edited": item.is_edited,
        })
    typing = list(ChatTyping.objects.filter(conversation=conversation, updated_at__gte=now - timedelta(seconds=TYPING_ACTIVE_SECONDS)).exclude(user=request.user).values_list("user__display_name", flat=True))
    sent_messages = ChatMessage.objects.filter(conversation=conversation, sender=request.user).order_by("-pk")[:100]
    statuses = [{"id": sent.pk, "status": _message_status(sent, request.user)} for sent in sent_messages]
    return JsonResponse({"messages": messages_data, "full_sync": True, "typing": typing, "statuses": statuses,
                         "history_version": conversation.history_version, "server_time": now.isoformat()})


@login_required
@require_POST
def chat_typing(request, conversation_id):
    member = _member_or_404(request, conversation_id)
    ChatTyping.objects.update_or_create(conversation=member.conversation, user=request.user, defaults={"updated_at": timezone.now()})
    return JsonResponse({"ok": True})


@login_required
@require_POST
def edit_chat_message(request, conversation_id, message_id):
    member = _member_or_404(request, conversation_id)
    message = get_object_or_404(ChatMessage, pk=message_id, conversation=member.conversation)
    if message.sender_id != request.user.pk:
        return HttpResponseForbidden("Only the sender can edit this message.")
    if message.created_at < timezone.now() - timedelta(minutes=30):
        flash.error(request, "Messages can only be edited within 30 minutes of sending.")
        return redirect("messenger_chat", conversation_id=conversation_id)
    content = (request.POST.get("content") or "").strip()
    if not content:
        flash.error(request, "An edited message cannot be empty.")
    else:
        message.content = content[:10000]
        message.is_edited = True
        message.edited_at = timezone.now()
        message.save(update_fields=["content", "is_edited", "edited_at"])
    return redirect("messenger_chat", conversation_id=conversation_id)


@login_required
@require_POST
def delete_chat_message(request, conversation_id, message_id):
    member = _member_or_404(request, conversation_id)
    message = get_object_or_404(ChatMessage, pk=message_id, conversation=member.conversation)
    permitted = message.sender_id == request.user.pk or request.user.role == "OWNER" or (member.conversation.kind == "GROUP" and _group_can_manage(request, member))
    if not permitted:
        return HttpResponseForbidden("You cannot delete this message.")
    stored_name = message.attachment.name if message.attachment else ""
    message.delete()
    storage_failed = False
    if stored_name:
        try:
            default_storage.delete(stored_name)
        except Exception:
            storage_failed = True
    if storage_failed:
        flash.warning(request, "The message was deleted, but its attachment could not be removed from storage. Please ask the Owner to inspect storage.")
    return redirect("messenger_chat", conversation_id=conversation_id)


@login_required
@require_POST
def react_chat_message(request, conversation_id, message_id):
    member = _member_or_404(request, conversation_id)
    message = get_object_or_404(ChatMessage, pk=message_id, conversation=member.conversation)
    emoji = request.POST.get("emoji", "")
    if emoji not in ALLOWED_REACTIONS:
        return HttpResponseForbidden("Unsupported reaction.")
    reaction, created = ChatReaction.objects.get_or_create(message=message, user=request.user, emoji=emoji)
    if not created:
        reaction.delete()
    return redirect("messenger_chat", conversation_id=conversation_id)


@login_required
@require_POST
def clear_chat_for_me(request, conversation_id):
    member = _member_or_404(request, conversation_id)
    member.cleared_at = timezone.now()
    member.last_read_at = member.cleared_at
    member.save(update_fields=["cleared_at", "last_read_at"])
    ChatDelivery.objects.filter(user=request.user, message__conversation=member.conversation, read_at__isnull=True).update(read_at=member.cleared_at)
    flash.success(request, "This chat was cleared from your view. Other participants retain their messages; this does not reclaim attachment storage.")
    return redirect("messenger_chat", conversation_id=conversation_id)


@login_required
@require_POST
def reset_chat_for_everyone(request, conversation_id):
    if request.user.role == "OWNER":
        conversation = get_object_or_404(Conversation, pk=conversation_id)
        member = ConversationMember.objects.filter(conversation=conversation, user=request.user, is_active=True).first()
    else:
        member = _member_or_404(request, conversation_id)
        conversation = member.conversation
    allowed = request.user.role == "OWNER" or conversation.kind == "DIRECT" or (member is not None and _group_can_manage(request, member))
    if not allowed:
        return HttpResponseForbidden("Only a group admin or the website Owner can reset this group for everyone.")
    if request.POST.get("confirm_reset") != "RESET":
        flash.error(request, "Type RESET in the confirmation field to permanently delete this chat history.")
        return redirect("messenger_chat", conversation_id=conversation_id)
    stored_names = list(ChatMessage.objects.filter(conversation=conversation).exclude(attachment="").values_list("attachment", flat=True))
    with transaction.atomic():
        ChatMessage.objects.filter(conversation=conversation).delete()
        ChatTyping.objects.filter(conversation=conversation).delete()
        ConversationMember.objects.filter(conversation=conversation).update(cleared_at=None, last_read_at=timezone.now())
        Notification.objects.filter(url=reverse("messenger_chat", kwargs={"conversation_id": conversation.pk}), title__startswith="New message from").delete()
        conversation.updated_at = timezone.now()
        conversation.last_message_at = None
        conversation.history_version += 1
        conversation.save(update_fields=["updated_at", "last_message_at", "history_version"])
    # Storage deletion follows the successful database commit. Each chat upload is unique to one message.
    deletion_errors = 0
    for stored_name in stored_names:
        try:
            default_storage.delete(stored_name)
        except Exception:
            deletion_errors += 1
    if deletion_errors:
        flash.warning(request, f"The chat records were removed, but {deletion_errors} stored attachment(s) could not be deleted. Contact the Owner to inspect storage.")
    else:
        flash.success(request, "Chat history and its attachments were permanently deleted for everyone. The conversation remains available for new messages.")
    if request.user.role == "OWNER" and member is None:
        return redirect("chat_storage")
    return redirect("messenger_chat", conversation_id=conversation_id)


@login_required
@require_POST
def add_group_members(request, conversation_id):
    member = _member_or_404(request, conversation_id)
    conversation = member.conversation
    if conversation.kind != "GROUP" or not _group_can_manage(request, member):
        return HttpResponseForbidden("Only a group admin can add members.")
    ids = [int(x) for x in request.POST.getlist("members") if str(x).isdigit()]
    users = User.objects.filter(pk__in=ids, is_active=True)
    added = 0
    newly_added = []
    for user in users:
        existing = ConversationMember.objects.filter(conversation=conversation, user=user).first()
        if existing and not existing.is_active:
            existing.is_active = True
            existing.role = "MEMBER"
            existing.save(update_fields=["is_active", "role"])
            added += 1
            newly_added.append(user)
        elif not existing:
            ConversationMember.objects.create(conversation=conversation, user=user, role="MEMBER", is_active=True)
            added += 1
            newly_added.append(user)
    for user in newly_added:
        Notification.objects.create(user=user, title=f"Added to {conversation.name}", body=f"{request.user.display_name or request.user.username} added you to a VISION Messenger group.", url=reverse("messenger_chat", kwargs={"conversation_id": conversation.pk}))
    flash.success(request, f"Added or restored {added} member(s) to the group.")
    return redirect("messenger_chat", conversation_id=conversation_id)


@login_required
@require_POST
def leave_group(request, conversation_id):
    member = _member_or_404(request, conversation_id)
    if member.conversation.kind != "GROUP":
        return HttpResponseForbidden("You cannot leave a personal chat.")
    if member.role == "ADMIN" and member.conversation.memberships.filter(is_active=True, role="ADMIN").count() == 1:
        successor = member.conversation.memberships.filter(is_active=True).exclude(pk=member.pk).order_by("joined_at").first()
        if successor:
            successor.role = "ADMIN"
            successor.save(update_fields=["role"])
    member.is_active = False
    member.save(update_fields=["is_active"])
    return redirect("messenger_home")


@login_required
def chat_attachment(request, conversation_id, message_id):
    member = _member_or_404(request, conversation_id)
    message = get_object_or_404(ChatMessage, pk=message_id, conversation=member.conversation)
    if member.cleared_at and message.created_at <= member.cleared_at:
        raise Http404
    if not message.attachment:
        raise Http404
    try:
        stream = message.attachment.open("rb")
    except (FileNotFoundError, OSError):
        raise Http404
    content_type, _ = mimetypes.guess_type(message.attachment_name or message.attachment.name)
    is_image = (message.attachment_name or "").lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif"))
    return FileResponse(stream, as_attachment=not is_image, filename=message.attachment_name or "chat-attachment", content_type=content_type or "application/octet-stream")


@login_required
def chat_storage(request):
    _heartbeat(request.user)
    if request.user.role != "OWNER":
        return HttpResponseForbidden("Owner access required.")
    total_bytes = _chat_storage_bytes()
    conversation_rows = []
    for conversation in Conversation.objects.annotate(message_count=Count("messages")).order_by("-updated_at"):
        size = 0
        for message in conversation.messages.exclude(attachment="").only("attachment"):
            size += _chat_attachment_size(message)
        conversation_rows.append({"conversation": conversation, "message_count": conversation.message_count,
                                  "attachment_bytes": size, "attachment_mb": round(size / (1024 * 1024), 2),
                                  "is_member": conversation.memberships.filter(user=request.user, is_active=True).exists()})
    return render(request, "portal/chat_storage.html", {"total_bytes": total_bytes,
        "total_mb": round(total_bytes / (1024 * 1024), 2), "conversation_rows": conversation_rows})
