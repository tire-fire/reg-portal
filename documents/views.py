from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from teams import services as team_services
from teams.models import TeamMember
from teams.views import load_team

from . import services
from .models import Document, DocumentType


class UploadForm(forms.Form):
    doc_type = forms.ModelChoiceField(queryset=DocumentType.objects.filter(active=True), widget=forms.HiddenInput)
    member = forms.ModelChoiceField(queryset=TeamMember.objects.all(), required=False, widget=forms.HiddenInput)
    file = forms.FileField(widget=forms.ClearableFileInput(attrs={"accept": "application/pdf,.pdf"}))


def pdf_response(file_field, filename):
    response = FileResponse(file_field.open("rb"), as_attachment=True, filename=filename,
                            content_type="application/pdf")
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


def _upload(request, team, *, member=None, via):
    """Handle an UploadForm POST; returns an error message or None."""
    form = UploadForm(request.POST, request.FILES)
    if not form.is_valid():
        return "Choose a PDF file to upload."
    target = member if member is not None else form.cleaned_data["member"]
    try:
        services.store(team, form.cleaned_data["doc_type"], target, form.cleaned_data["file"],
                       actor=request.user, via=via)
    except ValidationError as exc:
        return " ".join(exc.messages)
    return None


# Captain, coach and staff ------------------------------------------------------------


@login_required
def team_documents(request, team_id):
    team = load_team(team_id)
    if not team_services.can_view_team(request.user, team):
        raise PermissionDenied
    can_upload = services.can_upload(request.user, team)
    if request.method == "POST":
        if not can_upload:
            raise PermissionDenied
        via = Document.Via.TEAM if team_services.member_role_for(request.user, team) else Document.Via.STAFF
        error = _upload(request, team, via=via)
        if error:
            messages.error(request, error)
        else:
            messages.success(request, "Uploaded.")
        return redirect("documents:team", team.team_id)
    slots = services.slots(team, types=services.visible_types(request.user, team))
    is_team_member = bool(team_services.member_role_for(request.user, team))
    return render(request, "documents/team.html", {
        "team": team,
        "slots": slots,
        "can_upload": can_upload,
        "roster_open": team_services.roster_status(team, for_staff=not is_team_member),
        "link_people": [m for m in team.roster if m.kind == TeamMember.Kind.MEMBER],
        "is_team_member": is_team_member,
        "link_days": settings.DOCUMENT_LINK_MAX_AGE // 86400,
    })


@login_required
@require_POST
def send_link(request, team_id, member_id):
    team = load_team(team_id)
    if not services.can_upload(request.user, team):
        raise PermissionDenied
    member = get_object_or_404(TeamMember, team=team, pk=member_id)
    try:
        services.send_upload_link(member, actor=request.user)
        messages.success(request, f"Sent an upload link to {member.email}.")
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect("documents:team", team.team_id)


@login_required
def download(request, pk):
    document = get_object_or_404(Document.objects.select_related("team__region", "doc_type", "member"), pk=pk)
    if not services.can_view_document(request.user, document):
        raise PermissionDenied
    return pdf_response(document.file, document.download_name)


def template_download(request, pk):
    """Blank forms (e.g. an unsigned media release) aren't sensitive."""
    doc_type = get_object_or_404(DocumentType, pk=pk, active=True)
    if not doc_type.template:
        raise Http404
    return pdf_response(doc_type.template, f"{doc_type.name} (blank).pdf")


# Students, through their upload link ------------------------------------------------------


def link_page(request, token):
    member = services.member_from_link_token(token)
    if member is None:
        return render(request, "documents/link_invalid.html", status=400)
    team = member.team
    open_, status_message = team_services.roster_status(team)
    if request.method == "POST":
        if not open_:
            messages.error(request, status_message)
        else:
            error = _upload(request, team, member=member, via=Document.Via.LINK)
            if error:
                messages.error(request, error)
            else:
                messages.success(request, "Uploaded. Thank you!")
        return redirect("documents:link", token)
    return render(request, "documents/link.html", {
        "member": member,
        "team": team,
        "token": token,
        "slots": services.slots(team, member=member),
        "can_upload": open_,
        "roster_message": status_message,
    })


def link_download(request, token, pk):
    member = services.member_from_link_token(token)
    if member is None:
        raise PermissionDenied
    document = get_object_or_404(Document, pk=pk, member=member)
    return pdf_response(document.file, document.download_name)
