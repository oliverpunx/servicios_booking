"""Middleware de seguridad del portal.

- SecurityHeadersMiddleware: Content-Security-Policy estricta (el portal no usa JavaScript propio;
  la administración de Django sí, solo desde el mismo origen), Permissions-Policy, sin caché.
- LoginRequiredMiddleware: toda página exige sesión, salvo el login y los estáticos (A01).
"""
from django.conf import settings
from django.contrib.auth.views import redirect_to_login

CSP_PORTAL = ("default-src 'none'; style-src 'self'; img-src 'self' data:; form-action 'self'; "
              "frame-ancestors 'none'; base-uri 'none'")
CSP_ADMIN = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
             "connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")


class SecurityHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        self.admin_prefix = "/" + settings.ADMIN_PATH

    def __call__(self, request):
        response = self.get_response(request)
        is_admin = request.path.startswith(self.admin_prefix)
        response.headers["Content-Security-Policy"] = CSP_ADMIN if is_admin else CSP_PORTAL
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        if not request.path.startswith("/" + settings.STATIC_URL):
            response.headers["Cache-Control"] = "no-store"
        return response


class LoginRequiredMiddleware:
    PUBLIC_NAMES = {"login"}

    def __init__(self, get_response):
        self.get_response = get_response
        self.static_prefix = "/" + settings.STATIC_URL
        self.admin_prefix = "/" + settings.ADMIN_PATH

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if request.user.is_authenticated:
            return None
        if request.path.startswith(self.static_prefix) or request.path.startswith(self.admin_prefix):
            return None  # estáticos públicos; la administración tiene su propio login de superusuario
        match = request.resolver_match
        if match and match.url_name in self.PUBLIC_NAMES:
            return None
        return redirect_to_login(request.get_full_path())
