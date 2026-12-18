"""Document rules: what each team owes, uploads, review, access and upload links."""

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone

from accounts.roles import Role, has_role
from core.emails import absolute_url, send_system_email
from core.models import log_event
from teams import services as team_services
from teams.models import Team, TeamMember

from .models import Document, DocumentRequirement, DocumentType

LINK_SALT = "documents.upload-link"
PDF_MAGIC = b"%PDF-"


# What a team owes ----------------------------------------------------------------


@dataclass
class Slot:
    """One document a region asks a team for: for one person, or for the team."""

    requirement: DocumentRequirement
    member: TeamMember | None
    document: Document | None
    due: datetime | None = None
    can_upload: bool = False  # set by views for the viewer
    upload_message: str = ""

    @property
    def doc_type(self):
        return self.requirement.doc_type

    @property
    def region(self):
        return self.requirement.schedule.region

    @property
    def anchor(self):
        target = self.member.pk if self.member else "team"
        return f"document-{self.requirement.pk}-{target}"

    @property
    def done(self):
        return self.document is not None and self.document.status != Document.Status.REJECTED

    @property
    def label(self):
        who = self.member.full_name if self.member else "Team"
        return f"{self.doc_type.name} ({who})"

    @property
    def status(self):
        """done, waiting (uploaded, not reviewed), rejected, overdue, missing or optional."""
        if self.document is not None:
            return {Document.Status.ACCEPTED: "done", Document.Status.REJECTED: "rejected"}.get(
                self.document.status, "waiting")
        if self.due and timezone.now() >= self.due:
            return "overdue"
        return "missing" if self.requirement.required else "optional"


def requirements_for(team):
    """What the team's region asks for this season, then the own forms of regions the team has
    left that it uploaded (e.g. Western's media release, after moving to Nationals)."""
    from django.db.models import Q

    left = Document.objects.filter(team=team, requirement__isnull=False).values("requirement")
    return list(
        DocumentRequirement.objects.filter(doc_type__active=True, schedule__season=team.season)
        .filter(Q(schedule__region=team.region) | Q(pk__in=left))
        .select_related("doc_type", "schedule__region")
        .order_by("schedule__region__order", "schedule__region__name", "doc_type__order", "doc_type__name")
        .distinct()
    )


def is_current_region(requirement, team):
    return requirement.schedule.region_id == team.region_id


def current_documents(team):
    docs = Document.objects.filter(team=team, is_current=True).select_related("doc_type")
    return {(d.requirement_id, d.doc_type_id, d.member_id): d for d in docs}


def _key(requirement, member):
    """Uploads for a competition's own form belong to that requirement; others are shared."""
    return (requirement.pk if requirement.has_own_form else None, requirement.doc_type_id,
            member.pk if member else None)


def slots(team, *, member=None, requirements=None, types=None):
    """Every (requirement, person) the team owes, with the current upload if any.

    types limits it to some document types (e.g. those a Viewer may see).
    """
    requirements = requirements_for(team) if requirements is None else requirements
    if types is not None:
        allowed = {t.pk for t in types}
        requirements = [r for r in requirements if r.doc_type_id in allowed]
    current = current_documents(team)
    people = [member] if member else [*team.active_coaches, *team.roster]
    result = []
    for requirement in requirements:
        due = requirement.due_for(team)
        if requirement.doc_type.applies_to == DocumentType.AppliesTo.TEAM:
            if member is None:
                result.append(Slot(requirement, None, current.get(_key(requirement, None)), due))
            continue
        for person in people:
            if requirement.doc_type.applies_to_member(person):
                result.append(Slot(requirement, person, current.get(_key(requirement, person)), due))
    return result


def missing_required(team, *, registration=True):
    """Required documents not uploaded (or rejected). registration=True: only those due by
    registration close, which make up the team's registration checklist."""
    requirements = [r for r in requirements_for(team) if r.required and is_current_region(r, team)
                    and (r.due_by_registration or not registration)]
    return [s for s in slots(team, requirements=requirements) if not s.done]


def has_registration_documents(team):
    return any(r.required and r.due_by_registration and is_current_region(r, team) for r in requirements_for(team))


def upload_window(requirement, team, now=None):
    """(open to the team?, explanation) for one requirement. Staff can always upload."""
    if not is_current_region(requirement, team):
        return False, f"This was for {requirement.schedule.region}. Contact its organizers to change it."
    if requirement.due_by_registration:
        return team_services.roster_status(team, now)
    now = now or timezone.now()
    if team.roster_override == team.RosterOverride.LOCKED:
        return False, "The organizers have locked your team's documents. Contact them to change it."
    if team.roster_override == team.RosterOverride.OPEN and (
        team.roster_open_until is None or now < team.roster_open_until
    ):
        return True, "The organizers have reopened your team's documents."
    if requirement.due_at and now >= requirement.due_at:
        return False, f"This was due {_when(requirement.due_at)}. Contact the organizers to change it."
    return True, ""


def _when(dt):
    return timezone.localtime(dt).strftime("%b %-d, %Y %-I:%M %p")


# Access -----------------------------------------------------------------------------


def is_document_staff(user, team):
    """Organizers for the team's region, and whoever manages a competition the team is entered in
    (so a Regionals' organizers still see a team that advanced to Nationals)."""
    if has_role(user, Role.ORGANIZER, team.region):
        return True
    from competitions.services import can_manage

    return any(can_manage(user, entry.competition)
               for entry in team.competition_entries.select_related("competition"))


def can_review(user, document):
    """Document staff for the team, and organizers of the region whose own form it is."""
    if is_document_staff(user, document.team):
        return True
    return bool(document.requirement_id) and has_role(user, Role.ORGANIZER, document.requirement.schedule.region)


def can_view_document(user, document):
    team = document.team
    if team_services.member_role_for(user, team) or is_document_staff(user, team):
        return True
    if document.requirement_id and has_role(user, Role.ORGANIZER, document.requirement.schedule.region):
        return True  # the region's own form, after the team moved away
    return document.doc_type.viewers_can_see and has_role(user, Role.VIEWER, team.region)


def visible_types(user, team):
    """Document types this user may see on a team (all for the team itself and document staff)."""
    types = DocumentType.objects.filter(active=True)
    if team_services.member_role_for(user, team) or is_document_staff(user, team):
        return list(types)
    return list(types.filter(viewers_can_see=True))


def mark_uploadable(slot_list, team, *, staff=False):
    """Set each slot's upload window for an authorized team member, link holder, or staff viewer."""
    windows = {}
    now = timezone.now()
    for slot in slot_list:
        if staff:
            slot.can_upload = True
        else:
            key = slot.requirement.pk
            if key not in windows:
                windows[key] = upload_window(slot.requirement, team, now)
            slot.can_upload, slot.upload_message = windows[key]
    return slot_list


# Uploads ------------------------------------------------------------------------------


def validate_pdf(upload, doc_type):
    if not upload.name.lower().endswith(".pdf"):
        raise ValidationError("Upload a PDF file.")
    limit = doc_type.max_size_mb * 1024 * 1024
    if upload.size > limit:
        raise ValidationError(f"The file is too large. The limit is {doc_type.max_size_mb} MB.")
    if upload.size == 0:
        raise ValidationError("The file is empty.")
    upload.seek(0)
    head = upload.read(1024)
    upload.seek(0)
    # The PDF header must appear near the start; checks the content, not the name.
    if PDF_MAGIC not in head:
        raise ValidationError("This file isn't a PDF. Save or export it as PDF and try again.")


def _lock_team(team_id):
    # A slot may not yet have a document. Lock its parent before touching the slot.
    return Team.objects.select_for_update(no_key=True).filter(pk=team_id).exists()


@transaction.atomic
def store(team, requirement, member, upload, *, actor=None, via=Document.Via.TEAM):
    """Save an upload as the current document for this requirement and person; older ones become history."""
    validate_pdf(upload, requirement.doc_type)
    digest = hashlib.sha256()
    for chunk in upload.chunks():
        digest.update(chunk)
    upload.seek(0)
    # The team row also serializes the first upload in a slot, when no document exists to lock.
    live_team = Team.objects.select_for_update(no_key=True).only("region", "season").filter(pk=team.pk).first()
    if live_team is None:
        raise ValidationError("This team no longer exists.")
    live_requirement = (DocumentRequirement.objects.select_related("doc_type", "schedule__region")
                        .filter(pk=requirement.pk, doc_type__active=True, schedule__season_id=live_team.season_id)
                        .first())
    if live_requirement is None or not (
        is_current_region(live_requirement, live_team) or live_requirement.documents.filter(team=team).exists()
    ):
        raise ValidationError("This team isn't asked for that document.")
    if live_requirement.template != requirement.template:
        raise ValidationError("The blank form changed. Check the current instructions and select your PDF again.")
    requirement = live_requirement
    doc_type = requirement.doc_type
    if member is not None:
        # The roster or a privacy erasure may have changed this slot while we hashed the file.
        live_member = TeamMember.objects.filter(team=team, pk=member.pk).first()
        if live_member is None or live_member.email != member.email:
            raise ValidationError("This person was removed from the team or their email changed.")
        if not doc_type.applies_to_member(live_member) or (
            live_member.kind == TeamMember.Kind.COACH and live_member.declined_at
        ):
            raise ValidationError("This document isn't needed for that person.")
        member = live_member
    elif doc_type.applies_to != DocumentType.AppliesTo.TEAM:
        raise ValidationError("Pick who this document is for.")
    own = requirement if requirement.has_own_form else None
    Document.objects.filter(team=team, doc_type=doc_type, member=member, requirement=own,
                            is_current=True).update(is_current=False)
    document = Document(
        team=team,
        doc_type=doc_type,
        requirement=own,
        member=member,
        original_name=upload.name[:255],
        size=upload.size,
        sha256=digest.hexdigest(),
        uploaded_by=actor if getattr(actor, "is_authenticated", False) else None,
        uploaded_via=via,
    )
    document.file.save("upload.pdf", upload, save=False)
    document.save()
    who = f" for {member.full_name}" if member else ""
    where = f" ({requirement.schedule.region}'s form)" if own else ""
    log_event("document.uploaded", f"Uploaded {doc_type.name}{who}{where}.", team=team,
              actor=document.uploaded_by)
    return document


@transaction.atomic
def review(document, status, *, note="", actor=None):
    if not _lock_team(document.team_id):
        raise Http404("This team no longer exists.")
    document = get_object_or_404(Document.objects.select_related("team", "member", "doc_type"), pk=document.pk)
    document.status = status
    document.review_note = note
    document.reviewed_by = actor
    document.reviewed_at = timezone.now()
    document.save(update_fields=["status", "review_note", "reviewed_by", "reviewed_at"])
    who = f" for {document.member.full_name}" if document.member else ""
    log_event(
        "document.reviewed",
        f"{document.doc_type.name}{who}: {document.get_status_display()}.",
        team=document.team,
        actor=actor,
    )
    if document.is_current and status == Document.Status.REJECTED:
        transaction.on_commit(lambda: _send_rejection(document.pk, document.reviewed_at), robust=True)
        if document.member and document.member.kind == TeamMember.Kind.MEMBER:
            transaction.on_commit(
                lambda: _send_rejection(document.pk, document.reviewed_at, student=True), robust=True
            )


def _rejection_requirement(document):
    doc_type, member = document.doc_type, document.member
    if member is None:
        if doc_type.applies_to != DocumentType.AppliesTo.TEAM:
            return None
    elif (member.team_id != document.team_id or not doc_type.applies_to_member(member)
          or (member.kind == TeamMember.Kind.COACH and member.declined_at)):
        return None
    key = (document.requirement_id, document.doc_type_id, document.member_id)
    return next((r for r in requirements_for(document.team) if _key(r, member) == key), None)


def _send_rejection(document_id, reviewed_at, *, student=False):
    # A replacement or another review may have committed before this callback ran.
    document = Document.objects.select_related(
        "team__season", "team__region", "team__state", "member", "doc_type", "requirement__schedule__region",
    ).filter(pk=document_id, is_current=True, status=Document.Status.REJECTED, reviewed_at=reviewed_at).first()
    if document is None:
        return
    team, member = document.team, document.member
    if student:
        if member is None or member.kind != TeamMember.Kind.MEMBER or member.team_id != team.pk:
            return
        recipients = [member.email]
    else:
        recipients = sorted({m.email for m in team.contacts if not m.declined_at})
    if not recipients:
        return

    requirement = _rejection_requirement(document)
    uploads_open, upload_message = upload_window(requirement, team) if requirement else (False, "")
    context = {
        "document": document, "team": team, "student": student,
        "slot_available": requirement is not None, "uploads_open": uploads_open, "upload_message": upload_message,
    }
    if student and uploads_open:
        context["link"] = _member_upload_url(member)
    elif not student and requirement:
        context["link"] = absolute_url(reverse("documents:team", args=[team.team_id]))
    subject = f"{document.doc_type.name} needs a new upload ({team.team_id})"
    send_system_email(recipients, subject, "document_rejected", context)


# Upload links -------------------------------------------------------------------------


def make_link_token(member):
    # The email is in the token, so a link stops working if the email changes.
    return signing.dumps({"m": member.id, "e": member.email}, salt=LINK_SALT, compress=True)


def member_from_link_token(token):
    try:
        data = signing.loads(token, salt=LINK_SALT, max_age=settings.DOCUMENT_LINK_MAX_AGE)
    except signing.BadSignature:
        return None
    member = TeamMember.objects.select_related("team__season", "team__region", "team__state").filter(
        pk=data.get("m")
    ).first()
    if member is None or member.email != data.get("e"):
        return None
    return member


def _member_upload_url(member):
    return absolute_url(reverse("documents:link", args=[make_link_token(member)]))


def send_upload_link(member, *, actor=None, staff=False):
    slot_list = mark_uploadable(slots(member.team, member=member), member.team, staff=staff)
    if not slot_list:
        raise ValidationError("No documents are needed from this person.")
    if not any(slot.can_upload for slot in slot_list):
        raise ValidationError("Uploads are closed for this student's documents.")
    link = _member_upload_url(member)
    send_system_email(
        member.email,
        f"Upload your documents for team {member.team.team_id}",
        "upload_link",
        {"member": member, "team": member.team, "link": link, "days": settings.DOCUMENT_LINK_MAX_AGE // 86400},
    )
    log_event("document.link_sent", f"Sent an upload link to {member.full_name} ({member.email}).",
              team=member.team, actor=actor)


# What's due: documents and submissions together -----------------------------------------


@dataclass
class DueItem:
    group: object  # the region (documents) or competition (submissions) it's for
    name: str
    who: str  # a person's name, or "" for the team
    due: datetime | None
    status: str  # done, waiting, rejected, overdue, missing, optional
    url: str
    note: str = ""  # e.g. the rejection note, or how late uploads are treated
    member: TeamMember | None = None
    kind: str = "document"  # or "submission"
    key: str = ""  # "doc:<requirement id>" or "slot:<slot id>", for reminders

    @property
    def outstanding(self):
        return self.status in ("missing", "overdue", "rejected")

    @property
    def status_label(self):
        return {
            "done": "Done", "waiting": "Waiting for review", "rejected": "Needs a new upload",
            "overdue": "Overdue", "missing": "Missing", "optional": "Optional",
        }[self.status]


def document_items(team, requirements=None, *, document_slots=None):
    link = reverse("documents:team", args=[team.team_id])
    items = []
    if document_slots is None:
        document_slots = slots(team, requirements=requirements)
    for slot in document_slots:
        status = slot.status
        note = slot.document.review_note if status == "rejected" else ""
        items.append(DueItem(slot.region, slot.doc_type.name, slot.member.full_name if slot.member else "",
                             slot.due, status, f"{link}#{slot.anchor}", note, slot.member, "document",
                             f"doc:{slot.requirement.pk}"))
    return items


def submission_items(team, competitions=None, slot_ids=None):
    from competitions import services as competition_services

    items = []
    competitions = competition_services.competitions_for_team(team) if competitions is None else competitions
    now = timezone.now()
    for competition in competitions:
        link = reverse("competitions:team_detail", args=[team.team_id, competition.pk])
        for status in competition_services.slot_status(competition, team):
            if slot_ids is not None and status.slot.pk not in slot_ids:
                continue
            note = ""
            if status.done:
                state = "done"
            elif competition.is_late(now):
                state = "overdue"
                note = competition.window(now)[1]
            else:
                state = "missing" if status.slot.required else "optional"
            items.append(DueItem(competition, status.slot.name, "", competition.deadline, state, link, note,
                                 None, "submission", f"slot:{status.slot.pk}"))
    return items


def whats_due(team, *, document_slots=None):
    """[(region or competition, [DueItem])]: documents and submissions, soonest first."""
    items = document_items(team, document_slots=document_slots) + submission_items(team)
    far = timezone.now() + timedelta(days=36500)
    items.sort(key=lambda i: (i.due or far, i.kind, i.name, i.who))
    groups = {}
    for item in items:
        groups.setdefault((item.kind, item.group.pk), (item.group, []))[1].append(item)
    return list(groups.values())


# Reminders --------------------------------------------------------------------------------


@dataclass
class Reminder:
    team: object
    items: list  # DueItems to list in the email
    people: list  # [(member, [DueItem])]: students who owe documents, each sent their upload link

    @property
    def recipients(self):
        return sorted({m.email for m in self.team.contacts if not m.declined_at})


def plan_reminders(teams, *, keys=None, missing_only=True):
    """Who gets what. keys limits it to some "doc:<id>" / "slot:<id>" items (all of the team's if None)."""
    plans = []
    for team in teams:
        items = document_items(team) + submission_items(team)
        if keys is not None:
            items = [i for i in items if i.key in keys]
        if keys is None or missing_only:
            items = [i for i in items if i.outstanding]
        if not items:
            continue
        contact_ids = {m.pk for m in team.contacts}
        people = {}
        for item in items:
            if item.member is not None and item.outstanding and item.member.pk not in contact_ids:
                people.setdefault(item.member.pk, (item.member, []))[1].append(item)
        plans.append(Reminder(team, items, list(people.values())))
    return plans


def send_reminders(plans, *, message, actor, subject="Reminder: documents and submissions"):
    """Email each team's captain and coaches its list, and students their own upload link.
    Returns the number of emails sent."""
    sent = 0
    message = message.strip()
    for plan in plans:
        team = plan.team
        if plan.recipients:
            send_system_email(plan.recipients, f"{subject} ({team.team_id})", "reminder", {
                "team": team, "items": plan.items, "message": message,
                "link": absolute_url(f"{reverse('teams:dashboard')}?team={team.team_id}"),
            })
            sent += 1
        for member, items in plan.people:
            send_system_email(member.email, f"{subject} ({team.team_id})", "reminder_member", {
                "team": team, "member": member, "items": items, "message": message,
                "link": absolute_url(reverse("documents:link", args=[make_link_token(member)])),
                "days": settings.DOCUMENT_LINK_MAX_AGE // 86400,
            })
            sent += 1
        names = ", ".join(sorted({f"{i.name}" + (f" ({i.who})" if i.who else "") for i in plan.items}))
        log_event("team.reminded", f"Reminder sent about {names}." + (f" Message: {message}" if message else ""),
                  team=team, actor=actor)
    return sent
