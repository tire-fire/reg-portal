from django.db import connection
from django.http import JsonResponse


class HealthCheckMiddleware:
    """GET /healthz: 200 if the app and its database answer, else 503.

    Runs before ALLOWED_HOSTS checks, because probes come by pod IP.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path != "/healthz":
            return self.get_response(request)
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
        except Exception:
            return JsonResponse({"status": "error", "database": "unavailable"}, status=503)
        return JsonResponse({"status": "ok"})
