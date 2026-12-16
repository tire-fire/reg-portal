"""Competitions (regionals, nationals, practice rounds) and what teams submit for them.

A competition lists submission slots (Report, Presentation, MSA, ...). Teams
upload into a slot as often as they like until the deadline; every upload is
kept and the newest is the one that counts.
"""

import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from documents.models import get_private_storage

# Extension -> (label, content type). The content is checked too (competitions.services).
FILE_TYPES = {
    "pdf": ("PDF", "application/pdf"),
    "pptx": ("PowerPoint", "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
    "docx": ("Word", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "xlsx": ("Excel", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "zip": ("ZIP", "application/zip"),
}


def submission_path(instance, filename):
    team = instance.team
    return f"submissions/{team.season.code}/{team.team_id}/{uuid.uuid4().hex}.{instance.extension}"


class Competition(models.Model):
    class Kind(models.TextChoices):
        REGIONAL = "regional", "Regional"
        NATIONAL = "national", "National"
        PRACTICE = "practice", "Practice"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft (staff only)"
        PUBLISHED = "published", "Published"
        ARCHIVED = "archived", "Archived"

    class LatePolicy(models.TextChoices):
        BLOCK = "block", "Don't accept late submissions"
        FLAG = "flag", "Accept and flag as late"
        PENALTY = "penalty", "Accept with a penalty"

    name = models.CharField(max_length=200)
    season = models.ForeignKey("core.Season", on_delete=models.PROTECT, related_name="competitions")
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.REGIONAL)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.DRAFT,
        help_text="Teams see Published and Archived competitions. Only drafts can be deleted.",
    )
    regions = models.ManyToManyField(
        "core.Region", blank=True, related_name="competitions",
        help_text="Teams from these regions take part.",
    )
    extra_teams = models.ManyToManyField(
        "teams.Team", blank=True, related_name="extra_competitions", verbose_name="also these teams",
        help_text="Teams from other regions, e.g. those that advanced to Nationals.",
    )
    eligible_states = models.ManyToManyField(
        "core.TeamState", blank=True, related_name="+",
        help_text="Team states that take part. Leave empty for Registered and Playing.",
    )
    starts_at = models.DateTimeField("Competition starts", null=True, blank=True)
    ends_at = models.DateTimeField("Competition ends", null=True, blank=True)
    submissions_open_at = models.DateTimeField(
        null=True, blank=True, help_text="Blank: teams can submit as soon as it's published.",
    )
    deadline = models.DateTimeField("Submission deadline", null=True, blank=True)
    late_policy = models.CharField(max_length=10, choices=LatePolicy.choices, default=LatePolicy.BLOCK)
    late_penalty = models.CharField(
        max_length=200, blank=True, help_text="Shown to teams, e.g. \"10% of the report score per hour\".",
    )
    instructions = models.TextField(blank=True, help_text="Markdown, shown to teams above the uploads.")
    require_ai_disclosure = models.BooleanField(
        "Ask about AI use", default=True,
        help_text="Each upload asks whether AI tools were used, and how (Rulebook Art. VII).",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-season__name", "deadline", "name"]

    def __str__(self):
        return self.name

    def clean(self):
        if self.starts_at and self.ends_at and self.ends_at < self.starts_at:
            raise ValidationError({"ends_at": "The competition can't end before it starts."})
        if self.submissions_open_at and self.deadline and self.deadline <= self.submissions_open_at:
            raise ValidationError({"deadline": "The deadline must be after submissions open."})
        if self.late_policy == self.LatePolicy.PENALTY and not self.late_penalty:
            raise ValidationError({"late_penalty": "Describe the penalty so teams know it."})

    @property
    def visible_to_teams(self):
        return self.status in (self.Status.PUBLISHED, self.Status.ARCHIVED)

    def is_late(self, now=None):
        return bool(self.deadline and (now or timezone.now()) >= self.deadline)

    def window(self, now=None):
        """(teams can submit now?, explanation)."""
        now = now or timezone.now()
        if self.status != self.Status.PUBLISHED:
            return False, "Submissions are closed."
        if self.submissions_open_at and now < self.submissions_open_at:
            return False, "Submissions haven't opened yet."
        if self.is_late(now):
            if self.late_policy == self.LatePolicy.BLOCK:
                return False, "The deadline has passed."
            penalty = f" {self.late_penalty}" if self.late_policy == self.LatePolicy.PENALTY else ""
            return True, f"The deadline has passed. Uploads now are marked late.{penalty}"
        return True, ""


class SubmissionSlot(models.Model):
    competition = models.ForeignKey(Competition, on_delete=models.CASCADE, related_name="slots")
    name = models.CharField(max_length=100, help_text="e.g. Report, Presentation, MSA.")
    instructions = models.TextField(blank=True, help_text="Shown above the upload button.")
    required = models.BooleanField(default=True)
    file_types = models.CharField(
        max_length=100, default="pdf",
        help_text="Allowed types, comma-separated: " + ", ".join(FILE_TYPES) + ".",
    )
    max_size_mb = models.PositiveIntegerField("Max size (MB)", default=25)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["order", "id"]

    def __str__(self):
        return self.name

    @property
    def extensions(self):
        return [t.strip().lower().lstrip(".") for t in self.file_types.split(",") if t.strip()]

    @property
    def types_label(self):
        return " or ".join(FILE_TYPES[e][0] for e in self.extensions if e in FILE_TYPES)

    @property
    def accept(self):
        return ",".join(f".{e}" for e in self.extensions)

    def clean(self):
        unknown = [e for e in self.extensions if e not in FILE_TYPES]
        if unknown or not self.extensions:
            raise ValidationError({"file_types": "Use some of: " + ", ".join(FILE_TYPES) + "."})
        self.file_types = ",".join(dict.fromkeys(self.extensions))


class Submission(models.Model):
    """One upload into a slot. The newest per team and slot is current; older ones are kept."""

    class Via(models.TextChoices):
        TEAM = "team", "Team"
        STAFF = "staff", "Staff"

    competition = models.ForeignKey(Competition, on_delete=models.CASCADE, related_name="submissions")
    slot = models.ForeignKey(SubmissionSlot, on_delete=models.PROTECT, related_name="submissions")
    team = models.ForeignKey("teams.Team", on_delete=models.CASCADE, related_name="submissions")
    file = models.FileField(storage=get_private_storage, upload_to=submission_path)
    original_name = models.CharField(max_length=255)
    extension = models.CharField(max_length=10)
    size = models.PositiveBigIntegerField()
    sha256 = models.CharField(max_length=64)
    is_current = models.BooleanField(default=True, help_text="False once a newer upload replaces it.")
    is_late = models.BooleanField(default=False)
    ai_used = models.BooleanField("AI tools used", null=True, blank=True)
    ai_description = models.TextField("How AI tools were used", blank=True)
    uploaded_at = models.DateTimeField(default=timezone.now)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    uploaded_via = models.CharField(max_length=10, choices=Via.choices, default=Via.TEAM)

    class Meta:
        ordering = ["-uploaded_at", "-id"]
        indexes = [models.Index(fields=["competition", "team", "slot", "is_current"])]

    def __str__(self):
        return f"{self.team.team_id} · {self.slot.name}"

    @property
    def content_type(self):
        return FILE_TYPES.get(self.extension, ("", "application/octet-stream"))[1]

    @property
    def download_name(self):
        """e.g. 'CCD27-ABCDE - Western Regional - Report.pdf'."""
        stamp = timezone.localtime(self.uploaded_at).strftime("%Y-%m-%d %H%M")
        name = f"{self.team.team_id} - {self.competition.name} - {self.slot.name}"
        if not self.is_current:
            name += f" ({stamp})"
        return "".join(c for c in name if c not in '\\/:*?"<>|') + f".{self.extension}"
