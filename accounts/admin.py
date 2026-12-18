import json
import logging

from django import forms
from django.conf import settings
from django.contrib import admin, messages
from django.contrib.auth.models import Group
from django.db import transaction
from django.http import HttpResponse
from unfold.admin import ModelAdmin
from unfold.widgets import UnfoldAdminCheckboxSelectMultipleWidget

from core.models import log_event
from core.privacy import export_person

from .models import RoleMapping, User
from .staff import group_choices, send_welcome


logger = logging.getLogger(__name__)
_SET_PASSWORD_ACTION = "Email a set-password link"


def _send_password_setup(request, user):
    try:
        if send_welcome(user):
            return True
    except Exception:
        logger.exception("Could not send password setup email to %s", user.email)

    messages.warning(
        request,
        f"The password setup email for {user.email} could not be sent. "
        f"To retry, select the account in the Users list and choose “{_SET_PASSWORD_ACTION}”.",
    )
    return False


@admin.register(RoleMapping)
class RoleMappingAdmin(ModelAdmin):
    list_display = ["group_name", "role", "region_list", "note"]
    list_filter = ["role"]
    filter_horizontal = ["regions"]

    @admin.display(description="Regions")
    def region_list(self, obj):
        return ", ".join(r.name for r in obj.regions.all()) or "All"


class UserForm(forms.ModelForm):
    """Local staff get their groups (and so their roles) here."""

    staff_groups = forms.MultipleChoiceField(
        required=False,
        widget=UnfoldAdminCheckboxSelectMultipleWidget,
        help_text="Local staff accounts get their roles from these groups, through Role mappings.",
    )

    class Meta:
        model = User
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "staff_groups" in self.fields:
            choices = group_choices()
            current = set(self.instance.staff_groups or []) - {c for c, _ in choices}
            self.fields["staff_groups"].choices = choices + [(g, f"{g} (no role mapping)") for g in sorted(current)]


@admin.register(User)
class UserAdmin(ModelAdmin):
    form = UserForm
    list_display = ["email", "full_name", "auth_source", "staff_groups", "is_active", "last_login"]
    list_filter = ["auth_source", "is_active"]
    search_fields = ["email", "full_name"]
    actions = ["resend_welcome", "export_personal_data"]

    def get_fields(self, request, obj=None):
        if obj is None:
            return ["email", "full_name", "staff_groups"]
        fields = ["email", "full_name", "is_active", "auth_source", "email_verified_at"]
        if obj.is_sso:
            fields += ["oidc_issuer", "oidc_sub", "oidc_groups", "oidc_synced_at"]
        else:
            fields += ["staff_groups"]
        return fields + ["last_login", "date_joined"]

    def get_readonly_fields(self, request, obj=None):
        if obj is None:
            return []
        return ["auth_source", "oidc_issuer", "oidc_sub", "oidc_groups", "oidc_synced_at",
                "last_login", "date_joined"]

    def save_model(self, request, obj, form, change):
        if not change:
            # New local staff: no password yet; they choose one from the emailed link.
            obj.set_unusable_password()
        super().save_model(request, obj, form, change)
        if not change:
            def send_password_setup():
                if _send_password_setup(request, obj):
                    messages.success(request, f"Sent a password setup email to {obj.email}.")

            transaction.on_commit(send_password_setup, using=obj._state.db, robust=True)
            if not settings.LOCAL_STAFF_LOGIN:
                messages.warning(
                    request,
                    "Staff login is set to SSO only, so this account can't sign in until staff "
                    "login is local or both (STAFF_LOGIN, or [auth] staff_login in portal.ini).",
                )

    @admin.action(description="Export personal data (privacy request)")
    def export_personal_data(self, request, queryset):
        """JSON of everything held about each selected person (a CCPA "right to know" request)."""
        data = [export_person(user.email) for user in queryset]
        for user in queryset:
            log_event("privacy.exported", f"Personal data exported for {user.email}.", actor=request.user)
        response = HttpResponse(json.dumps(data, indent=2, ensure_ascii=False), content_type="application/json")
        response["Content-Disposition"] = 'attachment; filename="personal-data.json"'
        return response

    @admin.action(description=_SET_PASSWORD_ACTION)
    def resend_welcome(self, request, queryset):
        sent = skipped = 0
        for user in queryset.iterator():
            if user.is_sso:
                skipped += 1
            elif _send_password_setup(request, user):
                sent += 1
        if sent:
            messages.success(request, f"Sent {sent} link(s).")
        if skipped:
            messages.info(request, "SSO accounts were skipped.")


# Portal roles come from IdP groups via RoleMapping; Django's own groups are unused.
admin.site.unregister(Group)

