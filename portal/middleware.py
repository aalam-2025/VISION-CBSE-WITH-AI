import traceback
from django.contrib.auth import logout
from django.shortcuts import redirect, render
from django.utils import timezone
from django.urls import reverse
from .models import SiteConfiguration, TechnicalError

EXEMPT_PREFIXES = ("/site-entry/", "/initial-setup/", "/health/", "/static/", "/media/")

class IdleSessionMiddleware:
    """Ends an idle portal session after 60 minutes; attempts remain stored in the DB."""
    def __init__(self, get_response): self.get_response = get_response
    def __call__(self, request):
        if request.user.is_authenticated:
            now = timezone.now().timestamp()
            last = request.session.get("last_activity_ts")
            if last and now - float(last) > 3600:
                gate_ok = request.session.get("site_gate_ok", False)
                logout(request)
                request.session["site_gate_ok"] = gate_ok
                request.session["idle_logout"] = True
            if request.user.is_authenticated:
                request.session["last_activity_ts"] = now
        return self.get_response(request)

class SharedGateMiddleware:
    """The shared website password is checked before the profile selector or portals."""
    def __init__(self, get_response): self.get_response = get_response
    def __call__(self, request):
        if not any(request.path.startswith(prefix) for prefix in EXEMPT_PREFIXES):
            if not request.session.get("site_gate_ok", False):
                return redirect(f"{reverse('site_entry')}?next={request.path}")
        return self.get_response(request)

class MaintenanceMiddleware:
    def __init__(self, get_response): self.get_response = get_response
    def __call__(self, request):
        if request.path.startswith(EXEMPT_PREFIXES):
            return self.get_response(request)
        try:
            config = SiteConfiguration.current()
            if config.maintenance_mode and request.path != "/":
                is_owner = request.user.is_authenticated and request.user.role == "OWNER"
                is_active_attempt = request.path.startswith("/exams/attempt/") and config.allow_active_exams_during_maintenance
                if not is_owner and not is_active_attempt:
                    return render(request, "portal/maintenance.html", {"message": config.maintenance_message}, status=503)
        except Exception:
            # The maintenance control must never make the application unavailable during first setup.
            pass
        return self.get_response(request)

class TechnicalErrorMiddleware:
    def __init__(self, get_response): self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        """Persist an application exception and notify the Owner without masking it."""
        try:
            TechnicalError.objects.create(
                path=request.path[:500], method=request.method,
                error_type=type(exception).__name__, message=str(exception)[:5000],
                trace="".join(traceback.format_exception(type(exception), exception, exception.__traceback__))[-20000:],
            )
            from .models import User, Notification
            owner = User.objects.filter(role="OWNER", is_active=True).first()
            if owner:
                Notification.objects.create(
                    user=owner, title="Website technical error",
                    body=f"{type(exception).__name__} occurred while handling {request.method} {request.path[:200]}. Open Owner → Technical errors for details.",
                    url="/owner/technical-errors/",
                )
        except Exception:
            # Logging failure must not hide the original application exception.
            pass
        return None
