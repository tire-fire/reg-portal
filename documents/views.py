from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from teams import services as team_services
from teams.models import TeamMember
from teams.views import load_team

from . import services
from .models import Document, DocumentRequirement


class UploadForm(forms.Form):
    requirement = forms.IntegerField(widget=forms.HiddenInput)
    member = forms.IntegerField(required=False, widget=forms.HiddenInput)
    file = forms.FileField(error_messages={"required": "Choose a PDF file to upload."})


def pdf_response(file_field, filename):
    response = FileResponse(file_field.open("rb"), as_attachment=True, filename=filename,
                            content_type="application/pdf")
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


def _find_slot(slots, requirement_id, member_id):
    return next((s for s in slots if s.requirement.pk == requirement_id
                 and (s.member.pk if s.member else None) == member_id), None)


def _upload(request, team, slots, *, via, link_member=None):
    """Return the bound form, its requested slot, and the saved document, if any."""
    form = UploadForm(request.POST, request.FILES)
    valid = form.is_valid()
    member_id = form.cleaned_data.get("member")
    if "member" in form.errors or (link_member and member_id not in (None, link_member.pk)):
        return form, None, None
    if link_member:
        member_id = link_member.pk
    # Match only displayed requirements and people, never arbitrary POSTed IDs.
    slot = _find_slot(slots, form.cleaned_data.get("requirement"), member_id)
    if not valid or slot is None or not slot.can_upload:
        return form, slot, None
    try:
        document = services.store(team, slot.requirement, slot.member, form.cleaned_data["file"],
                                  actor=request.user, via=via)
    except ValidationError as exc:
        form.add_error("file", exc)
        return form, slot, None
    return form, slot, document


def _retry_slot(attempted, slots, *, people):
    if attempted is None:
        return None, "Choose a document from this checklist and select the PDF again."
    member = attempted.member
    if member and not any(person.pk == member.pk and person.email == member.email for person in people):
        return None, "This person was removed from the team or their email changed."
    slot = _find_slot(slots, attempted.requirement.pk, member.pk if member else None)
    if slot is None:
        return None, "That document is no longer on this checklist."
    if not slot.can_upload:
        return None, slot.upload_message
    return slot, None


# Captain, coach and staff ------------------------------------------------------------


def _team_document_access(user, team):
    staff = services.is_document_staff(user, team)
    if not user.is_authenticated or not (staff or team_services.can_view_team(user, team)):
        raise PermissionDenied
    return bool(team_services.member_role_for(user, team)), staff


def _team_slots(user, team, *, member, staff):
    if staff or member:
        return services.mark_uploadable(services.slots(team), team, staff=staff)
    return services.slots(team, types=services.visible_types(user, team))


@login_required
def team_documents(request, team_id):
    user = request.user
    team = load_team(team_id)
    is_team_member, staff = _team_document_access(user, team)
    if request.method == "POST" and not (is_team_member or staff):
        raise PermissionDenied
    slots = _team_slots(user, team, member=is_team_member, staff=staff)
    failed_form = failed_slot = upload_error = None
    if request.method == "POST":
        via = Document.Via.TEAM if is_team_member else Document.Via.STAFF
        failed_form, attempted, document = _upload(request, team, slots, via=via)
        if document:
            messages.success(request, f"Uploaded {attempted.label}: {document.original_name}.")
            return redirect("documents:team", team.team_id)

        # Re-read the roster, requirements, and user's request-cached staff scope.
        user = get_user(request)
        team = load_team(team_id)
        is_team_member, staff = _team_document_access(user, team)
        slots = _team_slots(user, team, member=is_team_member, staff=staff)
        if is_team_member or staff:
            failed_slot, upload_error = _retry_slot(attempted, slots, people=team.members.all())
        else:
            upload_error = "You no longer have permission to upload documents for this team."
    eligible = {s.member.pk for s in slots if s.can_upload and s.member and s.member.kind == TeamMember.Kind.MEMBER}
    return render(request, "documents/team.html", {
        "team": team,
        "slots": slots,
        "can_upload": any(slot.can_upload for slot in slots),
        "link_people": [m for m in team.roster if m.pk in eligible] if eligible else [],
        "failed_form": failed_form,
        "failed_slot": failed_slot,
        "upload_error": upload_error,
        "is_team_member": is_team_member,
        "link_days": settings.DOCUMENT_LINK_MAX_AGE // 86400,
    })


@login_required
@require_POST
def send_link(request, team_id, member_id):
    team = load_team(team_id)
    is_team_member, staff = _team_document_access(request.user, team)
    if not (is_team_member or staff):
        raise PermissionDenied
    member = get_object_or_404(TeamMember, team=team, pk=member_id, kind=TeamMember.Kind.MEMBER)
    try:
        services.send_upload_link(member, actor=request.user, staff=staff)
        messages.success(request, f"Sent an upload link to {member.email}.")
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect("documents:team", team.team_id)


@login_required
def download(request, pk):
    document = get_object_or_404(Document.objects.select_related(
        "team__region", "doc_type", "member", "requirement__schedule__region"), pk=pk)
    if not services.can_view_document(request.user, document):
        raise PermissionDenied
    return pdf_response(document.file, document.download_name)


def template_download(request, pk):
    """Blank forms (e.g. an unsigned media release) aren't sensitive."""
    requirement = get_object_or_404(DocumentRequirement.objects.select_related("doc_type", "schedule__region"), pk=pk)
    if not requirement.template:
        raise Http404
    return pdf_response(requirement.template, f"{requirement.schedule.region} - {requirement.doc_type} (blank).pdf")


# Students, through their upload link ------------------------------------------------------


def link_page(request, token):
    member = services.member_from_link_token(token)
    if member is None:
        return render(request, "documents/link_invalid.html", status=400)
    team = member.team
    slots = services.mark_uploadable(services.slots(team, member=member), team)
    failed_form = failed_slot = upload_error = None
    if request.method == "POST":
        failed_form, attempted, document = _upload(request, team, slots, via=Document.Via.LINK, link_member=member)
        if document:
            messages.success(request, f"Uploaded {attempted.doc_type.name}: {document.original_name}.")
            return redirect("documents:link", token)

        member = services.member_from_link_token(token)
        if member is None:
            return render(request, "documents/link_invalid.html", status=400)
        team = member.team
        slots = services.mark_uploadable(services.slots(team, member=member), team)
        failed_slot, upload_error = _retry_slot(attempted, slots, people=(member,))
    return render(request, "documents/link.html", {
        "member": member,
        "team": team,
        "token": token,
        "slots": slots,
        "failed_form": failed_form,
        "failed_slot": failed_slot,
        "upload_error": upload_error,
        "can_upload": any(slot.can_upload for slot in slots),
    })


def link_download(request, token, pk):
    member = services.member_from_link_token(token)
    if member is None:
        raise PermissionDenied
    document = get_object_or_404(Document, pk=pk, member=member)
    return pdf_response(document.file, document.download_name)
