from django.contrib import admin
from django.utils.html import format_html

from accounts.roles import ALL_REGIONS, Role, has_role, region_scope
from unfold.admin import ModelAdmin, TabularInline

from .csv_specs import EventCsv, RegionCsv, RegionScheduleCsv
from .csv_tools import CsvAdminMixin
from .models import (
    AuditEvent,
    CustomField,
    Event,
    EventCategory,
    PaymentPage,
    PortalSettings,
    PresentationRole,
    Region,
    RegionSchedule,
    Season,
    TeamState,
    TeamTransition,
)


@admin.register(Season)
class SeasonAdmin(ModelAdmin):
    list_display = ["name", "code", "is_current", "registration_open"]
    list_editable = ["is_current", "registration_open"]


def registration_link(region, *, full=False):
    if not region.pk:
        return "Save the region to get its link."
    if not (region.active and region.selectable_at_registration):
        return "None: teams can't pick this region."
    url = region.registration_url()
    if not full:
        return format_html('<a href="{}" target="_blank" rel="noopener">Open</a>', url)
    return format_html(
        '<code>{0}</code><br><a href="{0}" target="_blank" rel="noopener">Open</a> · '
        '<a href="#" onclick="navigator.clipboard.writeText(\'{0}\');this.textContent=\'Copied\';return false;">Copy</a>'
        "<br><small>Opens team registration with this region already picked. Share it with "
        "the region's schools.</small>",
        url,
    )


@admin.register(Region)
class RegionAdmin(CsvAdminMixin, ModelAdmin):
    csv_spec = RegionCsv
    list_display = ["name", "states", "active", "selectable_at_registration", "order", "link", "edit"]
    list_display_links = ["name"]
    list_editable = ["active", "selectable_at_registration", "order"]
    prepopulated_fields = {"code": ["name"]}
    readonly_fields = ["full_link"]
    fieldsets = [
        (None, {"fields": ["full_link", "name", "code", "states"]}),
        ("Registration", {"fields": ["active", "selectable_at_registration", "order"]}),
    ]

    def get_fieldsets(self, request, obj=None):
        fieldsets = super().get_fieldsets(request, obj)
        if obj is None:  # adding: no link yet
            fieldsets = [(None, {"fields": ["name", "code", "states"]}), *fieldsets[1:]]
        return fieldsets

    @admin.display(description="Registration link")
    def link(self, obj):
        return registration_link(obj)

    @admin.display(description="Registration link")
    def full_link(self, obj):
        return registration_link(obj, full=True)

    @admin.display(description="")
    def edit(self, obj):
        from django.urls import reverse

        return format_html(
            '<a href="{}" class="border border-base-200 rounded-default px-3 py-1.5 font-medium '
            'text-primary-600 hover:bg-base-50 whitespace-nowrap">Edit</a>',
            reverse("admin:core_region_change", args=[obj.pk]),
        )


class TransitionInline(TabularInline):
    model = TeamTransition
    fk_name = "from_state"
    extra = 0
    fields = [
        "to_state", "label", "min_role", "require_reason",
        "check_verified", "check_payment", "check_roster", "notify_team", "order",
    ]


@admin.register(TeamState)
class TeamStateAdmin(ModelAdmin):
    list_display = ["name", "team_label", "order", "is_initial", "blocks_emails", "roster_locked"]
    list_editable = ["order"]
    prepopulated_fields = {"slug": ["name"]}
    inlines = [TransitionInline]


@admin.register(TeamTransition)
class TeamTransitionAdmin(ModelAdmin):
    list_display = ["from_state", "to_state", "label", "min_role", "check_verified", "check_payment"]
    list_filter = ["from_state", "to_state"]


@admin.register(PresentationRole)
class PresentationRoleAdmin(ModelAdmin):
    list_display = ["name", "order"]
    list_editable = ["order"]


@admin.register(CustomField)
class CustomFieldAdmin(ModelAdmin):
    list_display = ["label", "key", "applies_to", "field_type", "required", "sensitive", "active", "order"]
    list_editable = ["required", "active", "order"]
    list_filter = ["applies_to", "active"]
    search_fields = ["label", "key"]
    fieldsets = [
        (None, {"fields": ["label", "key", "help_text"]}),
        ("Answer", {"fields": ["field_type", "choices"]}),
        ("Who answers", {"fields": ["applies_to", "ask_coach", "required"]}),
        ("Visibility", {"fields": ["sensitive", "active", "order"]}),
    ]

    class Media:
        js = ["admin/js/question_choices.js"]  # Choices only for Pick one / Pick any

    def get_readonly_fields(self, request, obj=None):
        # Answers are stored under the key, so it's fixed once created.
        return ["key"] if obj else []


@admin.register(RegionSchedule)
class RegionScheduleAdmin(CsvAdminMixin, ModelAdmin):
    """Deadlines and team rules per region. Region leaders edit their own regions."""

    csv_spec = RegionScheduleCsv
    list_display = ["region", "season", "registration_opens", "registration_closes", "roster_deadline", "rules", "competitions", "link"]
    list_filter = ["season", "region"]
    fieldsets = [
        (None, {"fields": ["season", "region"]}),
        ("Deadlines", {"fields": ["registration_opens", "registration_closes", "roster_deadline"]}),
        ("Team rules", {
            "description": "Leave blank to use the portal defaults (Portal settings).",
            "fields": ["min_members", "max_members", "max_alternates", "max_graduates", "one_team_per_school", "min_coaches", "max_coaches"],
        }),
    ]

    @admin.display(description="Team rules")
    def rules(self, obj):
        from .rules import rules_for

        return rules_for(obj.season, obj.region, schedule=obj).summary()

    @admin.display(description="Registration link")
    def link(self, obj):
        return registration_link(obj.region)

    @admin.display(description="Qualifiers & regionals")
    def competitions(self, obj):
        """This region's qualifier and regional dates from the events calendar."""
        from .templatetags.events import event_when

        events = Event.objects.filter(
            regions=obj.region, category__name__in=["Qualifier", "Regional"]
        ).select_related("category")
        return "; ".join(f"{e.category.name} {event_when(e)}" for e in events) or "—"

    def _scope(self, request):
        return region_scope(request.user, Role.ORGANIZER)

    def get_queryset(self, request):
        qs = super().get_queryset(request).select_related("season", "region")
        scope = self._scope(request)
        return qs if scope is ALL_REGIONS else qs.filter(region_id__in=scope)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "region":
            scope = self._scope(request)
            regions = Region.objects.filter(active=True)
            kwargs["queryset"] = regions if scope is ALL_REGIONS else regions.filter(id__in=scope)
        if db_field.name == "season" and "initial" not in kwargs:
            kwargs["initial"] = Season.current()
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def _allowed(self, request, obj):
        return obj is None or has_role(request.user, Role.ORGANIZER, obj.region)

    def has_change_permission(self, request, obj=None):
        return super().has_change_permission(request, obj) and self._allowed(request, obj)

    def has_delete_permission(self, request, obj=None):
        return super().has_delete_permission(request, obj) and self._allowed(request, obj)


@admin.register(PaymentPage)
class PaymentPageAdmin(ModelAdmin):
    list_display = ["season", "region", "amount"]
    list_filter = ["season"]


@admin.register(PortalSettings)
class PortalSettingsAdmin(ModelAdmin):
    fieldsets = [
        ("Default team rules", {
            "description": "Every region uses these unless its region schedule says otherwise.",
            "fields": ["min_team_members", "max_team_members", "max_alternates", "max_graduates", "one_team_per_school", "min_coaches", "max_coaches"],
        }),
        ("Notifications", {"fields": ["staff_notification_email"]}),
        ("Home page", {"fields": ["home_intro", "home_events_count"]}),
        ("Privacy", {
            "description": "The public privacy policy at /privacy/, linked from every page and registration form.",
            "fields": ["organization_name", "privacy_contact_email", "privacy_policy_updated", "privacy_policy"],
        }),
        ("Events page", {"fields": ["events_page_title", "events_intro"]}),
    ]

    def has_add_permission(self, request):
        return not PortalSettings.objects.exists() and super().has_add_permission(request)

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AuditEvent)
class AuditEventAdmin(ModelAdmin):
    list_display = ["created_at", "kind", "team", "actor", "message"]
    list_filter = ["kind"]
    search_fields = ["message", "team__team_id", "actor__email"]
    readonly_fields = [f.name for f in AuditEvent._meta.fields]

    # The audit log is append-only.
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(EventCategory)
class EventCategoryAdmin(ModelAdmin):
    list_display = ["name", "color", "order"]
    list_editable = ["order"]


@admin.register(Event)
class EventAdmin(CsvAdminMixin, ModelAdmin):
    csv_spec = EventCsv
    list_display = ["title", "category", "starts_at", "ends_at", "region_list", "is_published", "is_featured"]
    list_filter = ["is_published", "is_featured", "category", "regions"]
    list_editable = ["is_published", "is_featured"]
    search_fields = ["title", "summary", "location"]
    date_hierarchy = "starts_at"
    filter_horizontal = ["regions"]
    fieldsets = [
        (None, {"fields": ["title", "category", "summary", "body"]}),
        ("When and where", {"fields": ["starts_at", "ends_at", "all_day", "location", "regions"]}),
        ("Link", {"fields": ["link_url", "link_label"]}),
        ("Visibility", {"fields": ["is_published", "is_featured"]}),
    ]
    @admin.display(description="Regions")
    def region_list(self, obj):
        return ", ".join(r.name for r in obj.regions.all()) or "All"
