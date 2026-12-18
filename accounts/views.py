import hashlib
from urllib.parse import unquote, urlsplit

from django.conf import settings
from django.contrib.auth import views as auth_views
from django.contrib.auth.forms import AuthenticationForm
from django.core.cache import cache
from django.forms import ValidationError
from django.shortcuts import redirect, render
from django.urls import Resolver404, resolve, reverse
from django.utils.http import url_has_allowed_host_and_scheme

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
        attrs = self.fields["username"].widget.attrs
        attrs.pop("autofocus", None)
        attrs.update({"autocomplete": "email", "inputmode": "email"})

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


def _staff_methods():
    return {
        "oidc_enabled": settings.OIDC_ENABLED,
        "local_staff": settings.LOCAL_STAFF_LOGIN,
        "emergency_login": settings.BREAK_GLASS_LOGIN and not settings.LOCAL_STAFF_LOGIN,
    }


def _staff_destination(next_url):
    if next_url:
        path = unquote(urlsplit(next_url).path)
        if settings.APPEND_SLASH and not path.endswith("/"):
            path += "/"
        try:
            destination = resolve(path)
        except Resolver404:
            return next_url
        if destination.view_name not in {"teams:register", "teams:register_region"}:
            return next_url
    return reverse("staff:home")


class LoginView(auth_views.LoginView):
    template_name = "accounts/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True

    def form_valid(self, form):
        cache.delete(_throttle_key(self.request, form.cleaned_data.get("username")))
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**_staff_methods(), **kwargs)
        if context["oidc_enabled"]:
            context["staff_next"] = _staff_destination(context[self.redirect_field_name])
        return context

    def get_success_url(self):
        next_url = self.get_redirect_url()
        if not next_url:
            return self.get_default_redirect_url()
        user = self.request.user
        if user.is_sso or is_staff_member(user):
            return _staff_destination(next_url)
        return next_url

    def get_default_redirect_url(self):
        return "/team/"


def staff_login(request):
    if request.user.is_authenticated and is_staff_member(request.user):
        return redirect("staff:home")
    next_url = request.GET.get("next")
    if not url_has_allowed_host_and_scheme(next_url, {request.get_host()}, require_https=request.is_secure()):
        next_url = ""
    return render(
        request,
        "accounts/staff_login.html",
        {
            **_staff_methods(),
            "next": _staff_destination(next_url),
        },
    )


def staff_login_failed(request):
    return render(request, "accounts/staff_login_failed.html", status=403)
