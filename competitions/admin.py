"""Competitions in the admin portal.

Organizers manage competitions for their own regions; Administrators and
all-region organizers manage every competition (e.g. Nationals).
"""

import tempfile
import zipfile

from django.contrib import admin, messages
from django.http import FileResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe
from unfold.admin import ModelAdmin, TabularInline
from unfold.decorators import action, display

from accounts.roles import ALL_REGIONS, Role, has_role, region_scope
from core.models import Region, Season

from . import services
from .models import Competition, Submission, SubmissionSlot


class SlotInline(TabularInline):
    """Slots that already have uploads can't be deleted (Django refuses: they're protected)."""

    model = SubmissionSlot
    extra = 0
    fields = ["name", "instructions", "required", "file_types", "max_size_mb", "order"]


@admin.register(Competition)
class CompetitionAdmin(ModelAdmin):
    list_display = ["name", "season", "kind", "status", "region_list", "deadline", "submitted"]
    list_filter = ["season", "kind", "status", "regions"]
    search_fields = ["name"]
    filter_horizontal = ["regions", "eligible_states"]
    autocomplete_fields = ["extra_teams"]
    inlines = [SlotInline]
    readonly_fields = ["submission_overview"]
    fieldsets = [
        (None, {"fields": ["name", "season", "kind", "status"]}),
        ("Who takes part", {"fields": ["regions", "extra_teams", "eligible_states"]}),
        ("Dates", {"fields": ["starts_at", "ends_at", "submissions_open_at", "deadline", "late_policy", "late_penalty"]}),
        ("For teams", {"fields": ["instructions", "require_ai_disclosure"]}),
        ("Submissions", {"fields": ["submission_overview"]}),
    ]

    def _scope(self, request):
        return region_scope(request.user, Role.ORGANIZER)

    def get_queryset(self, request):
        qs = super().get_queryset(request).select_related("season").prefetch_related("regions")
        scope = self._scope(request)
        if scope is ALL_REGIONS:
            return qs
        # Competitions entirely within the organizer's regions.
        outside = Competition.objects.filter(regions__isnull=False).exclude(regions__in=scope)
        return qs.filter(regions__in=scope).exclude(pk__in=outside.values("pk")).distinct()

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        if db_field.name == "regions":
            scope = self._scope(request)
            regions = Region.objects.filter(active=True)
            kwargs["queryset"] = regions if scope is ALL_REGIONS else regions.filter(id__in=scope)
        return super().formfield_for_manytomany(db_field, request, **kwargs)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "season" and "initial" not in kwargs:
            kwargs["initial"] = Season.current()
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def has_change_permission(self, request, obj=None):
        return super().has_change_permission(request, obj) and (obj is None or services.can_manage(request.user, obj))

    def has_delete_permission(self, request, obj=None):
        # Only drafts: once teams can see a competition, deleting it would lose submissions and history.
        allowed = super().has_delete_permission(request, obj)
        return allowed and (obj is None or (obj.status == Competition.Status.DRAFT and not obj.submissions.exists()
                                            and services.can_manage(request.user, obj)))

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        competition = form.instance
        if self._scope(request) is not ALL_REGIONS and not competition.regions.exists():
            competition.regions.set(self._scope(request))
        if not change and not competition.slots.exists():
            services.add_default_slots(competition)
            messages.info(request, "Added the default upload slots (Report, Presentation, MSA, SOW, Final invoice). "
                                   "Edit or remove the ones this competition doesn't use.")

    @display(description="Regions")
    def region_list(self, obj):
        return ", ".join(r.name for r in obj.regions.all()) or "—"

    @display(description="Teams submitted")
    def submitted(self, obj):
        teams = services.eligible_teams(obj).count()
        done = obj.submissions.filter(is_current=True).values("team").distinct().count()
        return f"{done} of {teams}"

    @display(description="Who has submitted what")
    def submission_overview(self, obj):
        if not obj.pk:
            return "Save the competition first."
        slots, rows = services.overview(obj)
        if not rows:
            return "No teams take part yet: check the regions, extra teams and team states above."
        header = format_html_join("", "<th style='padding:4px 8px;text-align:left'>{}</th>", ((s.name,) for s in slots))
        body = []
        for team, cells in rows:
            tds = []
            for cell in cells:
                if cell is None:
                    tds.append(mark_safe("<td style='padding:4px 8px'>—</td>"))
                else:
                    tds.append(format_html(
                        "<td style='padding:4px 8px'><a class='text-primary-600' href='{}'>✓ {}</a>{}</td>",
                        reverse("competitions:download", args=[cell.pk]),
                        timezone.localtime(cell.uploaded_at).strftime("%b %-d %H:%M"),
                        mark_safe(" <strong>late</strong>") if cell.is_late else "",
                    ))
            body.append(format_html(
                "<tr><td style='padding:4px 8px'><a class='text-primary-600' href='{}'>{}</a> {}</td>{}</tr>",
                reverse("admin:teams_team_change", args=[team.pk]), team.team_id, team.school_name,
                format_html_join("", "{}", ((t,) for t in tds)),
            ))
        return format_html(
            "<table><thead><tr><th style='padding:4px 8px;text-align:left'>Team</th>{}</tr></thead><tbody>{}</tbody></table>",
            header, format_html_join("", "{}", ((row,) for row in body)),
        )


@admin.register(Submission)
class SubmissionAdmin(ModelAdmin):
    """Every upload, newest first. Read-only: teams upload on their competition page."""

    list_display = ["team_link", "competition", "slot", "uploaded_at", "late_label", "ai_label", "current_label", "file_link"]
    list_filter = ["competition", "slot__name", "is_current", "is_late", "team__region"]
    search_fields = ["team__team_id", "team__school_name", "original_name", "sha256"]
    actions = ["download_zip"]
    list_per_page = 100
    readonly_fields = [
        "competition", "slot", "team", "file_link", "original_name", "size", "sha256", "uploaded_at",
        "uploaded_by", "uploaded_via", "is_current", "is_late", "ai_used", "ai_description",
    ]
    fields = readonly_fields

    def get_queryset(self, request):
        qs = super().get_queryset(request).select_related("team__region", "team__season", "competition", "slot")
        scope = region_scope(request.user, Role.ORGANIZER)
        return qs if scope is ALL_REGIONS else qs.filter(team__region_id__in=scope)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @display(description="Team", ordering="team__team_id", header=True)
    def team_link(self, obj):
        return obj.team.team_id, obj.team.school_name

    @display(description="Late", ordering="is_late", label={"Late": "danger"})
    def late_label(self, obj):
        return "Late" if obj.is_late else ""

    @display(description="AI used")
    def ai_label(self, obj):
        return {True: "Yes", False: "No", None: "—"}[obj.ai_used]

    @display(description="Current", ordering="is_current", label={"Current": "success", "Replaced": "info"})
    def current_label(self, obj):
        return "Current" if obj.is_current else "Replaced"

    @display(description="File")
    def file_link(self, obj):
        return format_html('<a href="{}" class="text-primary-600">Download</a>',
                           reverse("competitions:download", args=[obj.pk]))

    @action(description="Download selected as ZIP", icon="folder_zip")
    def download_zip(self, request, queryset):
        """e.g. filter by competition and current, select all, download for graders."""
        uploads = [s for s in queryset if has_role(request.user, Role.ORGANIZER, s.team.region)]
        if not uploads:
            messages.warning(request, "None of the selected uploads are ones you can download.")
            return None
        spool = tempfile.TemporaryFile()
        names = set()
        with zipfile.ZipFile(spool, "w", zipfile.ZIP_DEFLATED) as archive:
            for upload in uploads:
                name = f"{upload.competition.name}/{upload.team.team_id}/{upload.download_name}"
                base, n = name, 2
                while name in names:
                    name, n = base.replace(f".{upload.extension}", f" ({n}).{upload.extension}"), n + 1
                names.add(name)
                with upload.file.open("rb") as handle:
                    archive.writestr(name, handle.read())
        spool.seek(0)
        return FileResponse(spool, as_attachment=True, filename="submissions.zip", content_type="application/zip")
