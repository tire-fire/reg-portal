import tempfile
import zipfile

from django.contrib import admin, messages
from django.http import FileResponse
from django.urls import reverse
from django.utils.html import format_html
from unfold.admin import ModelAdmin
from unfold.decorators import action, display

from accounts.roles import ALL_REGIONS, Role, has_role, region_scope

from . import services
from .models import Document, DocumentType


@admin.register(DocumentType)
class DocumentTypeAdmin(ModelAdmin):
    list_display = ["name", "applies_to", "required", "viewers_can_see", "max_size_mb", "active", "order"]
    list_editable = ["required", "active", "order"]
    fieldsets = [
        (None, {"fields": ["name", "instructions", "template"]}),
        ("Who uploads", {"fields": ["applies_to", "ask_coach", "include_alternates", "required"]}),
        ("Limits and visibility", {"fields": ["max_size_mb", "viewers_can_see", "active", "order"]}),
    ]


STATUS_LABELS = {"Submitted": "info", "Accepted": "success", "Needs a new upload": "danger"}


@admin.register(Document)
class DocumentAdmin(ModelAdmin):
    """Review and export uploads. Region leaders see their regions; Viewers only shared types."""

    list_display = ["team_link", "person", "doc_type", "status_label", "uploaded_at", "download"]
    list_filter = ["doc_type", "status", "is_current", "team__region", "team__season"]
    search_fields = ["team__team_id", "team__school_name", "member__full_name", "member__email"]
    actions = ["download_zip", "mark_accepted"]
    list_per_page = 100
    fields = [
        "team", "member", "doc_type", "download", "original_name", "size", "uploaded_at",
        "uploaded_via", "uploaded_by", "is_current", "status", "review_note", "reviewed_by", "reviewed_at",
    ]
    readonly_fields = [f for f in fields if f not in ("status", "review_note")]

    def get_queryset(self, request):
        qs = super().get_queryset(request).select_related("team__region", "team__season", "member", "doc_type")
        organizer = region_scope(request.user, Role.ORGANIZER)
        viewer = region_scope(request.user, Role.VIEWER)
        if organizer is ALL_REGIONS:
            return qs
        # Organizers: everything in their regions. Viewers: shared types in theirs.
        from django.db.models import Q

        shared = Q(doc_type__viewers_can_see=True) & (
            Q() if viewer is ALL_REGIONS else Q(team__region_id__in=viewer)
        )
        return qs.filter(Q(team__region_id__in=organizer) | shared)

    def has_add_permission(self, request):
        return False  # uploads go through the documents page

    def has_change_permission(self, request, obj=None):
        allowed = super().has_change_permission(request, obj)
        return allowed and (obj is None or has_role(request.user, Role.ORGANIZER, obj.team.region))

    @display(description="Team", ordering="team__team_id", header=True)
    def team_link(self, obj):
        return obj.team.team_id, obj.team.school_name

    @display(description="Person", ordering="member__full_name")
    def person(self, obj):
        return obj.member.full_name if obj.member else "Team"

    @display(description="Status", ordering="status", label=STATUS_LABELS)
    def status_label(self, obj):
        return obj.get_status_display() if obj.is_current else "Replaced"

    @display(description="File")
    def download(self, obj):
        return format_html('<a href="{}" class="text-primary-600">Download</a>',
                           reverse("documents:download", args=[obj.pk]))

    def save_model(self, request, obj, form, change):
        # All other fields are read-only. A no-op save must not overwrite a concurrent upload or review.
        if change and {"status", "review_note"} & set(form.changed_data):
            services.review(obj, obj.status, note=obj.review_note, actor=request.user)

    @action(description="Download selected as ZIP", icon="folder_zip")
    def download_zip(self, request, queryset):
        """e.g. filter by Resume and region, select all, download: a resume book."""
        docs = [d for d in queryset.filter(is_current=True) if services.can_view_document(request.user, d)]
        if not docs:
            messages.warning(request, "None of the selected documents are current uploads you can download.")
            return None
        spool = tempfile.TemporaryFile()
        names = set()
        with zipfile.ZipFile(spool, "w", zipfile.ZIP_DEFLATED) as archive:
            for doc in docs:
                name = f"{doc.team.region.name}/{doc.download_name}"
                base, n = name, 2
                while name in names:
                    name, n = base.replace(".pdf", f" ({n}).pdf"), n + 1
                names.add(name)
                with doc.file.open("rb") as handle:
                    archive.writestr(name, handle.read())
        spool.seek(0)
        return FileResponse(spool, as_attachment=True, filename="documents.zip", content_type="application/zip")

    @action(description="Mark selected as accepted", icon="check")
    def mark_accepted(self, request, queryset):
        count = 0
        for doc in queryset.filter(is_current=True):
            if has_role(request.user, Role.ORGANIZER, doc.team.region) and doc.status != Document.Status.ACCEPTED:
                services.review(doc, Document.Status.ACCEPTED, actor=request.user)
                count += 1
        messages.success(request, f"Accepted {count} document(s).")
