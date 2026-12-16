"""Competition rules: who takes part, who can submit, file checks and storing uploads."""

import hashlib
import zipfile
from dataclasses import dataclass

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from accounts.roles import ALL_REGIONS, Role, has_role, region_scope
from core.emails import absolute_url
from core.models import TeamState, log_event
from teams import services as team_services
from teams.models import Team

from .models import FILE_TYPES, Competition, Submission, SubmissionSlot

DEFAULT_STATES = ("registered", "playing")

# (name, instructions, required, types, max MB). The rubric's compliance section
# grades the MSA, SOW and final invoice alongside the report.
DEFAULT_SLOTS = [
    ("Report", "", True, "pdf", 25),
    ("Presentation", "Slides for the presentation, if this competition has one.", False, "pdf,pptx", 50),
    ("MSA", "Master services agreement.", True, "pdf", 10),
    ("SOW", "Statement of work.", True, "pdf", 10),
    ("Final invoice", "", True, "pdf", 10),
]

# The first bytes of each kind of file, and for Office files a folder their ZIP must contain.
_OFFICE_FOLDERS = {"pptx": "ppt/", "docx": "word/", "xlsx": "xl/"}


def add_default_slots(competition):
    for order, (name, instructions, required, types, size) in enumerate(DEFAULT_SLOTS):
        SubmissionSlot.objects.create(
            competition=competition, name=name, instructions=instructions, required=required,
            file_types=types, max_size_mb=size, order=order,
        )


# Who takes part ---------------------------------------------------------------------


def _eligible_state_ids(competition):
    ids = list(competition.eligible_states.values_list("pk", flat=True))
    return ids or list(TeamState.objects.filter(slug__in=DEFAULT_STATES).values_list("pk", flat=True))


def eligible_teams(competition):
    return (
        Team.objects.filter(season=competition.season, state_id__in=_eligible_state_ids(competition))
        .filter(Q(region__in=competition.regions.all()) | Q(pk__in=competition.extra_teams.all()))
        .select_related("region", "state")
        .distinct()
        .order_by("region__name", "school_name")
    )


def is_eligible(competition, team):
    return eligible_teams(competition).filter(pk=team.pk).exists()


def competitions_for_team(team):
    """Competitions the team can see: published or archived, and the team takes part."""
    candidates = Competition.objects.filter(
        season=team.season, status__in=[Competition.Status.PUBLISHED, Competition.Status.ARCHIVED],
    ).filter(Q(regions=team.region) | Q(extra_teams=team)).distinct()
    return [c for c in candidates if team.state_id in _eligible_state_ids(c)]


# Access ------------------------------------------------------------------------------


def can_manage(user, competition):
    """Organizers for every region the competition covers (or all regions), and Administrators."""
    scope = region_scope(user, Role.ORGANIZER)
    if scope is ALL_REGIONS:
        return True
    regions = set(competition.regions.values_list("pk", flat=True)) if competition.pk else set()
    return bool(regions) and regions <= set(scope)


def can_view_submissions(user, competition, team):
    """The team's captain and coaches, and Organizers for the team's region."""
    return bool(team_services.member_role_for(user, team)) or has_role(user, Role.ORGANIZER, team.region)


def can_submit(user, competition, team, *, now=None):
    """(allowed?, explanation). Staff may upload for a team even outside the window."""
    if has_role(user, Role.ORGANIZER, team.region):
        return True, ""
    if not team_services.member_role_for(user, team):
        return False, "Only the captain and coaches can submit."
    if not is_eligible(competition, team):
        return False, "Your team isn't taking part in this competition."
    return competition.window(now)


# Uploads ------------------------------------------------------------------------------


def validate_upload(upload, slot):
    """Check the extension, the size and that the content really is that kind of file."""
    name = upload.name or ""
    extension = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if extension not in slot.extensions or extension not in FILE_TYPES:
        raise ValidationError(f"Upload a {slot.types_label} file.")
    if upload.size == 0:
        raise ValidationError("The file is empty.")
    if upload.size > slot.max_size_mb * 1024 * 1024:
        raise ValidationError(f"The file is too large. The limit is {slot.max_size_mb} MB.")
    upload.seek(0)
    head = upload.read(1024)
    upload.seek(0)
    label = FILE_TYPES[extension][0]
    if extension == "pdf":
        ok = b"%PDF-" in head
    else:
        ok = head.startswith(b"PK\x03\x04") and zipfile.is_zipfile(upload)
        upload.seek(0)
        folder = _OFFICE_FOLDERS.get(extension)
        if ok and folder:
            with zipfile.ZipFile(upload) as archive:
                ok = any(n.startswith(folder) for n in archive.namelist())
            upload.seek(0)
    if not ok:
        raise ValidationError(f"This file isn't a real {label} file. Save or export it as {label} and try again.")
    return extension


class TeamDeleted(ValidationError):
    """The team disappeared while the request was being processed."""


def _validate_submission_actor(actor, competition, team, now, ai_used, ai_description):
    allowed, message = can_submit(actor, competition, team, now=now)
    if not allowed:
        raise PermissionDenied(message)
    staff = has_role(actor, Role.ORGANIZER, team.region) and not team_services.member_role_for(actor, team)
    if competition.require_ai_disclosure and not staff:
        if ai_used is None:
            raise ValidationError("Say whether you used AI tools.")
        if ai_used and not ai_description.strip():
            raise ValidationError("Describe how you used AI tools.")
    return staff


def submit(competition, team, slot, upload, *, actor, ai_used=None, ai_description="", now=None):
    """Store an upload as the team's current submission for the slot."""
    now = timezone.now() if now is None else now
    if slot.competition_id != competition.pk:
        raise ValidationError("That upload slot belongs to another competition.")
    _validate_submission_actor(actor, competition, team, now, ai_used, ai_description)
    extension = validate_upload(upload, slot)
    digest = hashlib.sha256()
    for chunk in upload.chunks():
        digest.update(chunk)
    upload.seek(0)
    late = competition.is_late(now)
    with transaction.atomic():
        team_services.lock_seasons([team.season_id])
        # The team may have changed or been deleted while the file was hashed.
        try:
            team.refresh_from_db()
        except Team.DoesNotExist as exc:
            raise TeamDeleted("This team no longer exists.") from exc
        staff = _validate_submission_actor(actor, competition, team, now, ai_used, ai_description)
        # Admission order, not hashing speed, decides which version counts.
        # For equal timestamps the new row wins, matching Submission's -id tie-break.
        current = Submission.objects.filter(competition=competition, team=team, slot=slot, is_current=True)
        is_current = not current.filter(uploaded_at__gt=now).exists()
        if is_current:
            current.update(is_current=False)
        submission = Submission(
            competition=competition, slot=slot, team=team, original_name=upload.name[:255], extension=extension,
            size=upload.size, sha256=digest.hexdigest(), is_late=late, uploaded_at=now, is_current=is_current,
            ai_used=ai_used, ai_description=ai_description.strip() if ai_used else "",
            uploaded_by=actor, uploaded_via=Submission.Via.STAFF if staff else Submission.Via.TEAM,
        )
        submission.file.save(f"upload.{extension}", upload, save=False)
        submission.save()
        log_event(
            "submission.uploaded",
            f"{competition.name}: uploaded {slot.name}{' (late)' if late else ''}{' for the team' if staff else ''}.",
            team=team, actor=actor, competition=competition.pk, submission=submission.pk, sha256=submission.sha256,
        )
        recipients = sorted({m.email for m in team.contacts if not m.declined_at})
        if recipients:
            team_services.notify(
                recipients,
                f"{slot.name} received for {competition.name} ({team.team_id})",
                "submission_received",
                {
                    "team": team, "competition": competition, "slot": slot, "submission": submission,
                    "link": absolute_url(reverse("competitions:team_detail", args=[team.team_id, competition.pk])),
                },
            )
    return submission


# What the team has handed in -------------------------------------------------------------


@dataclass
class SlotStatus:
    slot: SubmissionSlot
    current: Submission | None
    history: list

    @property
    def done(self):
        return self.current is not None


def slot_status(competition, team):
    uploads = list(
        Submission.objects.filter(competition=competition, team=team).select_related("uploaded_by", "slot")
    )
    result = []
    for slot in competition.slots.all():
        mine = [s for s in uploads if s.slot_id == slot.pk]
        result.append(SlotStatus(slot, next((s for s in mine if s.is_current), None), mine))
    return result


def missing_required(competition, team):
    return [s.slot for s in slot_status(competition, team) if s.slot.required and not s.done]


def overview(competition):
    """[(team, [current submission or None per slot])] for every eligible team."""
    slots = list(competition.slots.all())
    current = {
        (s.team_id, s.slot_id): s
        for s in Submission.objects.filter(competition=competition, is_current=True)
    }
    return slots, [(team, [current.get((team.pk, slot.pk)) for slot in slots]) for team in eligible_teams(competition)]
