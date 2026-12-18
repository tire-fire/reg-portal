"""Local staff accounts: created by administrators, password set by the person."""

from django.contrib.auth.tokens import default_token_generator
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from core.emails import absolute_url, send_system_email

from .models import RoleMapping, User


def group_choices():
    """[(group, "group — Role: regions")] for every group in the role mappings."""
    labels = {}
    for mapping in RoleMapping.objects.prefetch_related("regions").order_by("group_name"):
        regions = ", ".join(r.name for r in mapping.regions.all()) or "all regions"
        labels.setdefault(mapping.group_name, []).append(f"{mapping.get_role_display()}: {regions}")
    return [(group, f"{group} — {'; '.join(roles)}") for group, roles in labels.items()]


def set_password_link(user):
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    return absolute_url(reverse("accounts:password_reset_confirm", args=[uid, token]))


def create_local_staff(email, *, full_name="", groups=(), send_email=True):
    user = User.objects.create_user(email=email, password=None, full_name=full_name)
    user.staff_groups = list(groups)
    user.save(update_fields=["staff_groups"])
    if send_email:
        send_welcome(user)
    return user


def send_welcome(user):
    return send_system_email(
        user.email,
        "Your staff account",
        "staff_welcome",
        {"user": user, "link": set_password_link(user)},
    )
