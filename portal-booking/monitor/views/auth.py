"""Ingreso y salida (A07): bloqueo por intentos fallidos, mensaje genérico, auditoría, logout por POST."""
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import views as auth_views
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters

from ..audit import audit, client_ip
from ..models import LoginAttempt

GENERIC_ERROR = "Usuario o contraseña incorrectos, o acceso bloqueado temporalmente."


def _locked(username: str, ip: str | None) -> bool:
    since = timezone.now() - timedelta(minutes=settings.LOGIN_LOCK_MINUTES)
    by_user = LoginAttempt.objects.filter(username=username, success=False, created_at__gte=since).count()
    by_ip = LoginAttempt.objects.filter(ip=ip, success=False, created_at__gte=since).count() if ip else 0
    return by_user >= settings.LOGIN_MAX_FAILURES or by_ip >= settings.LOGIN_MAX_FAILURES_IP


class PortalAuthForm(AuthenticationForm):
    error_messages = {"invalid_login": GENERIC_ERROR, "inactive": GENERIC_ERROR}

    def clean(self):
        username = (self.data.get("username") or "").strip().lower()[:150]
        ip = client_ip(self.request) if self.request else None
        if _locked(username, ip):
            LoginAttempt.objects.create(username=username, ip=ip, success=False)
            audit(self.request, "login_bloqueado", "intento durante el bloqueo", username=username)
            raise self.get_invalid_login_error()
        try:
            cleaned = super().clean()
        except ValidationError:
            LoginAttempt.objects.create(username=username, ip=ip, success=False)
            audit(self.request, "login_fallido", "", username=username)
            if _locked(username, ip):
                audit(self.request, "bloqueo", f"{settings.LOGIN_LOCK_MINUTES} min", username=username)
            raise
        LoginAttempt.objects.create(username=username, ip=ip, success=True)
        return cleaned


class PortalLoginView(auth_views.LoginView):
    template_name = "registration/login.html"
    authentication_form = PortalAuthForm
    redirect_authenticated_user = True

    @classmethod
    def as_view(cls, **kwargs):
        view = super().as_view(**kwargs)
        return sensitive_post_parameters("password")(never_cache(csrf_protect(view)))

    def form_valid(self, form):
        response = super().form_valid(form)  # Django rota la sesión al ingresar
        audit(self.request, "login", "")
        return response


class PortalLogoutView(auth_views.LogoutView):
    http_method_names = ["post", "options"]

    def post(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            audit(request, "logout", "")
        return super().post(request, *args, **kwargs)
