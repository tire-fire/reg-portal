import re

from django.conf import settings
from django.db import connection
from django.middleware.csp import ContentSecurityPolicyMiddleware as _CSPMiddleware
from django.http import JsonResponse


class HealthCheckMiddleware:
    """GET /livez checks the process; /healthz also checks database readiness.

    Runs before ALLOWED_HOSTS checks, because probes come by pod IP.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path == "/livez":
            return JsonResponse({"status": "ok"})
        if request.path != "/healthz":
            return self.get_response(request)
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
        except Exception:
            return JsonResponse({"status": "error", "database": "unavailable"}, status=503)
        return JsonResponse({"status": "ok"})


class ContentSecurityPolicyMiddleware(_CSPMiddleware):
    """Django's CSP middleware, with settings.ADMIN_CSP for the admin portal."""

    def process_response(self, request, response):
        if request.path.startswith("/admin/") and not hasattr(response, "_csp_config"):
            response._csp_config = settings.ADMIN_CSP
        return super().process_response(request, response)


# Pages reached by a private link: the link itself is the credential.
PRIVATE_LINK_PATHS = re.compile(
    r"^/(verify|invite|join|documents/u|password/reset)/[^/]+/"
)


class PrivacyHeadersMiddleware:
    """Limit what browsers and caches keep or expose.

    - Permissions-Policy turns off device features the portal never uses.
    - Signed-in pages and private-link pages are never stored by browsers or
      shared caches, so personal data doesn't linger on shared computers.
    - Private-link pages are also kept out of search engines.
    """

    PERMISSIONS = "camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()"

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.headers.setdefault("Permissions-Policy", self.PERMISSIONS)
        private_link = bool(PRIVATE_LINK_PATHS.match(request.path))
        user = getattr(request, "user", None)
        if private_link or (user is not None and user.is_authenticated):
            response.headers["Cache-Control"] = "no-store, private"
        if private_link:
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response
