"""Documents teams upload: resumes, media releases and the like (PDF only)."""

import uuid
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.db import models, transaction
from django.utils.functional import LazyObject


class PrivateStorage(LazyObject):
    """Local disk outside the web root. Files are only served by documents.views."""

    def _setup(self):
        self._wrapped = FileSystemStorage(location=settings.PRIVATE_MEDIA_ROOT, base_url=None)


private_storage = PrivateStorage()


def get_private_storage():
    """Passed to FileFields as a callable, so migrations record this function
    rather than the storage's absolute path (which differs per machine)."""
    return private_storage


class PendingFileDeletion(models.Model):
    """Private upload paths are unique and never reused. Retain until unlink succeeds."""

    name = models.CharField(max_length=255, primary_key=True)

    @classmethod
    def schedule(cls, file, using):
        if file:
            pending, created = cls.objects.using(using).get_or_create(name=file.name)
            if created:
                transaction.on_commit(pending.remove_file, using=using, robust=True)

    def remove_file(self):
        # FileSystemStorage treats ENOENT as success even if the volume is offline.
        # These uploads create their parent directories; deletion never removes them.
        Path(private_storage.path(self.name)).parent.stat()
        private_storage.delete(self.name)
        self.delete()


def document_path(instance, filename):
    team = instance.team
    return f"documents/{team.season.code}/{team.team_id}/{uuid.uuid4().hex}.pdf"


def template_path(instance, filename):
    return f"templates/{uuid.uuid4().hex}.pdf"


class DocumentType(models.Model):
    class AppliesTo(models.TextChoices):
        PERSON = "person", "Each person"
        TEAM = "team", "Once per team"

    name = models.CharField(max_length=100, help_text="e.g. Resume, Media release.")
    instructions = models.TextField(blank=True, help_text="Shown above the upload button.")
    applies_to = models.CharField(max_length=10, choices=AppliesTo.choices, default=AppliesTo.PERSON)
    ask_coach = models.BooleanField(
        default=False, help_text="Person documents are for every student; tick to ask the coach too."
    )
    include_alternates = models.BooleanField(default=True, help_text="Ask alternates too.")
    required = models.BooleanField(
        default=False, help_text="Missing or rejected documents show on the team's checklist."
    )
    template = models.FileField(
        storage=get_private_storage,
        upload_to=template_path,
        blank=True,
        help_text="Optional blank form to download, fill in or sign, and upload (PDF).",
    )
    max_size_mb = models.PositiveIntegerField("Max size (MB)", default=10)
    viewers_can_see = models.BooleanField(
        default=False,
        help_text="Viewers can open these. Otherwise only Organizers for the region and Administrators.",
    )
    active = models.BooleanField(default=True, help_text="Turn off to stop asking. Uploads are kept.")
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["order", "id"]

    def __str__(self):
        return self.name

    def clean(self):
        if self.applies_to == self.AppliesTo.TEAM and self.ask_coach:
            raise ValidationError({"ask_coach": "Only applies to person documents."})

    def applies_to_member(self, member):
        if self.applies_to != self.AppliesTo.PERSON:
            return False
        if member.kind == "coach":
            return self.ask_coach
        return self.include_alternates or not member.is_alternate


class Document(models.Model):
    class Status(models.TextChoices):
        SUBMITTED = "submitted", "Submitted"
        ACCEPTED = "accepted", "Accepted"
        REJECTED = "rejected", "Needs a new upload"

    class Via(models.TextChoices):
        TEAM = "team", "Captain or coach"
        LINK = "link", "Upload link"
        STAFF = "staff", "Staff"

    doc_type = models.ForeignKey(DocumentType, on_delete=models.PROTECT, related_name="documents", verbose_name="type")
    team = models.ForeignKey("teams.Team", on_delete=models.CASCADE, related_name="documents")
    member = models.ForeignKey(
        "teams.TeamMember", on_delete=models.CASCADE, null=True, blank=True, related_name="documents",
        verbose_name="person",
    )
    file = models.FileField(storage=get_private_storage, upload_to=document_path)
    original_name = models.CharField(max_length=255)
    size = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    is_current = models.BooleanField(default=True, help_text="False once a newer upload replaces it.")
    uploaded_at = models.DateTimeField(auto_now_add=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    uploaded_via = models.CharField(max_length=10, choices=Via.choices)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.SUBMITTED)
    review_note = models.TextField(blank=True, help_text="Sent to the team when a document is rejected.")
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-uploaded_at"]
        indexes = [models.Index(fields=["team", "doc_type", "member", "is_current"])]
        constraints = [
            models.UniqueConstraint(
                fields=["team", "doc_type", "member"],
                condition=models.Q(is_current=True, member__isnull=False),
                name="documents_one_current_per_member",
            ),
            models.UniqueConstraint(
                fields=["team", "doc_type"],
                condition=models.Q(is_current=True, member__isnull=True),
                name="documents_one_current_per_team",
            ),
        ]

    def __str__(self):
        who = self.member.full_name if self.member else self.team.team_id
        return f"{self.doc_type} · {who}"

    @property
    def download_name(self):
        """A readable filename for downloads, e.g. 'C26-ABCDE - Ana Ruiz - Resume.pdf'."""
        who = self.member.full_name if self.member else self.team.school_name
        name = f"{self.team.team_id} - {who} - {self.doc_type.name}.pdf"
        return "".join(c for c in name if c.isalnum() or c in " .-_,()").strip()
