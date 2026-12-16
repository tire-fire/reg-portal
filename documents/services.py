"""Document rules: what each team owes, uploads, review, access and upload links."""

import hashlib
from dataclasses import dataclass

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

from .models import Document, DocumentType

LINK_SALT = "documents.upload-link"
PDF_MAGIC = b"%PDF-"


# What a team owes ----------------------------------------------------------------


@dataclass
class Slot:
    """One document a team should have: a type, for one person or for the team."""

    doc_type: DocumentType
    member: TeamMember | None
    document: Document | None

    @property
    def done(self):
        return self.document is not None and self.document.status != Document.Status.REJECTED

    @property
    def label(self):
        who = self.member.full_name if self.member else "Team"
        return f"{self.doc_type.name} ({who})"


def current_documents(team):
    docs = Document.objects.filter(team=team, is_current=True).select_related("doc_type")
    return {(d.doc_type_id, d.member_id): d for d in docs}


def slots(team, *, member=None, types=None):
    """Every (type, person) the team owes, with the current upload if any."""
    types = list(DocumentType.objects.filter(active=True)) if types is None else types
    current = current_documents(team)
    people = [member] if member else [*team.active_coaches, *team.roster]
    result = []
    for doc_type in types:
        if doc_type.applies_to == DocumentType.AppliesTo.TEAM:
            if member is None:
                result.append(Slot(doc_type, None, current.get((doc_type.id, None))))
            continue
        for person in people:
            if doc_type.applies_to_member(person):
                result.append(Slot(doc_type, person, current.get((doc_type.id, person.id))))
    return result


def missing_required(team):
    return [s for s in slots(team, types=list(DocumentType.objects.filter(active=True, required=True))) if not s.done]


# Access -----------------------------------------------------------------------------


def can_upload(user, team):
    """Captain, coaches (while the roster is open) and Organizers for the region."""
    return team_services.can_edit_roster(user, team)


def can_view_document(user, document):
    team = document.team
    if team_services.member_role_for(user, team):
        return True
    if has_role(user, Role.ORGANIZER, team.region):
        return True
    return document.doc_type.viewers_can_see and has_role(user, Role.VIEWER, team.region)


def visible_types(user, team):
    """Document types this staff user may see on a team (all for the team itself)."""
    types = DocumentType.objects.filter(active=True)
    if team_services.member_role_for(user, team) or has_role(user, Role.ORGANIZER, team.region):
        return list(types)
    return list(types.filter(viewers_can_see=True))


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
def store(team, doc_type, member, upload, *, actor=None, via=Document.Via.TEAM):
    """Save an upload as the current document for this slot; older ones become history."""
    if member is not None and (member.team_id != team.id or not doc_type.applies_to_member(member)):
        raise ValidationError("This document isn't needed for that person.")
    if member is None and doc_type.applies_to != DocumentType.AppliesTo.TEAM:
        raise ValidationError("Pick who this document is for.")
    validate_pdf(upload, doc_type)
    digest = hashlib.sha256()
    for chunk in upload.chunks():
        digest.update(chunk)
    upload.seek(0)
    if not _lock_team(team.pk):
        raise ValidationError("This team no longer exists.")
    Document.objects.filter(team=team, doc_type=doc_type, member=member, is_current=True).update(is_current=False)
    document = Document(
        team=team,
        doc_type=doc_type,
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
    log_event("document.uploaded", f"Uploaded {doc_type.name}{who}.", team=team,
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


def _send_rejection(document_id, reviewed_at, *, student=False):
    # A replacement or another review may have committed before this callback ran.
    document = Document.objects.select_related("team", "member", "doc_type").filter(
        pk=document_id, is_current=True, status=Document.Status.REJECTED, reviewed_at=reviewed_at,
    ).first()
    if document is None:
        return
    team = document.team
    subject = f"{document.doc_type.name} needs a new upload ({team.team_id})"
    context = {"document": document, "team": team}
    if student:
        member = document.member
        if not member or member.kind != TeamMember.Kind.MEMBER:
            return
        recipients = [member.email]
        context["link"] = _member_upload_url(member)
    else:
        recipients = sorted({m.email for m in team.contacts if not m.declined_at})
        context["link"] = absolute_url(reverse("documents:team", args=[team.team_id]))
    if recipients:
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


def send_upload_link(member, *, actor=None):
    if not slots(member.team, member=member):
        raise ValidationError("No documents are needed from this person.")
    link = _member_upload_url(member)
    send_system_email(
        member.email,
        f"Upload your documents for team {member.team.team_id}",
        "upload_link",
        {"member": member, "team": member.team, "link": link, "days": settings.DOCUMENT_LINK_MAX_AGE // 86400},
    )
    log_event("document.link_sent", f"Sent an upload link to {member.full_name} ({member.email}).",
              team=member.team, actor=actor)
