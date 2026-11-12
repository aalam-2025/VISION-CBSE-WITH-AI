from .models import SiteConfiguration, Notification, ChatDelivery

def site_context(request):
    config = None
    unread = 0
    latest_notification_id = 0
    unread_chat_count = 0
    if request.user.is_authenticated:
        try:
            unread = Notification.objects.filter(user=request.user, read_at__isnull=True).count()
            latest_notification_id = Notification.objects.filter(user=request.user).order_by("-pk").values_list("pk", flat=True).first() or 0
            unread_chat_count = ChatDelivery.objects.filter(user=request.user, read_at__isnull=True).count()
        except Exception:
            pass
    try:
        config = SiteConfiguration.current()
    except Exception:
        pass
    return {"site_display_name": "VISION CBSE WITH AI", "site_config": config, "unread_notification_count": unread, "latest_notification_id": latest_notification_id, "unread_chat_count": unread_chat_count}
