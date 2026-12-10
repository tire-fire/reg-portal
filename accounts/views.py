import hashlib

from django.conf import settings
from django.contrib.auth import views as auth_views
from django.contrib.auth.forms import AuthenticationForm
from django.core.cache import cache
from django.forms import ValidationError
from django.shortcuts import redirect, render

from .roles import is_staff_member


def _client_ip(request):
    return request.META.get("REMOTE_ADDR", "")


def _throttle_key(request, email):
    raw = f"{(email or '').strip().lower()}|{_client_ip(request)}"
    return "login-fail:" + hashlib.sha256(raw.encode()).hexdigest()


class LoginForm(AuthenticationForm):
    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": "That email and password don't match an account.",
        "locked": "Too many failed attempts. Try again in a few minutes, or reset your password.",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].label = "Email"
        self.fields["username"].widget.attrs.update({"autocomplete": "email", "autofocus": True})

    def clean(self):
        key = _throttle_key(self.request, self.data.get("username"))
        if cache.get(key, 0) >= settings.LOGIN_MAX_FAILURES:
            raise ValidationError(self.error_messages["locked"], code="locked")
        try:
            return super().clean()
        except ValidationError:
            try:
                cache.incr(key)
            except ValueError:
                cache.set(key, 1, settings.LOGIN_LOCKOUT_SECONDS)
            raise


class LoginView(auth_views.LoginView):
    template_name = "accounts/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True

    def form_valid(self, form):
        cache.delete(_throttle_key(self.request, form.cleaned_data.get("username")))
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            oidc_enabled=settings.OIDC_ENABLED, local_staff=settings.LOCAL_STAFF_LOGIN, **kwargs
        )

    def get_default_redirect_url(self):
        return "/team/"


def staff_login(request):
    if request.user.is_authenticated and is_staff_member(request.user):
        return redirect("staff:home")
    return render(
        request,
        "accounts/staff_login.html",
        {
            "oidc_enabled": settings.OIDC_ENABLED,
            "local_staff": settings.LOCAL_STAFF_LOGIN or not settings.OIDC_ENABLED,
            "next": request.GET.get("next", "/staff/"),
        },
    )


def staff_login_failed(request):
    return render(request, "accounts/staff_login_failed.html", status=403)
