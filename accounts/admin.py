from django.contrib import admin
from unfold.admin import ModelAdmin, TabularInline
from django.contrib.auth.models import Group

from .models import RoleMapping, User


@admin.register(RoleMapping)
class RoleMappingAdmin(ModelAdmin):
    list_display = ["group_name", "role", "region_list", "note"]
    list_filter = ["role"]
    filter_horizontal = ["regions"]

    @admin.display(description="Regions")
    def region_list(self, obj):
        return ", ".join(r.name for r in obj.regions.all()) or "All"


@admin.register(User)
class UserAdmin(ModelAdmin):
    list_display = ["email", "full_name", "auth_source", "is_active", "email_verified_at", "last_login"]
    list_filter = ["auth_source", "is_active"]
    search_fields = ["email", "full_name"]
    fields = [
        "email", "full_name", "is_active", "auth_source", "email_verified_at",
        "oidc_issuer", "oidc_sub", "oidc_groups", "oidc_synced_at", "last_login", "date_joined",
    ]
    readonly_fields = [
        "auth_source", "oidc_issuer", "oidc_sub", "oidc_groups", "oidc_synced_at",
        "last_login", "date_joined",
    ]


# Portal roles come from IdP groups via RoleMapping; Django's own groups are unused.
admin.site.unregister(Group)
