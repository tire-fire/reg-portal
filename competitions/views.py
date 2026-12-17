from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from accounts.roles import Role, has_role
from core.markdown import render_markdown
from teams import services as team_services
from teams.views import load_team

from . import services
from .models import Competition, Submission, SubmissionSlot

AI_CHOICES = [("no", "No, we didn't use AI tools"), ("yes", "Yes, we used AI tools")]


class SubmissionForm(forms.Form):
    slot = forms.ModelChoiceField(queryset=SubmissionSlot.objects.filter(retired=False), widget=forms.HiddenInput)
    file = forms.FileField()
    ai_used = forms.ChoiceField(label="Did you use AI tools for this?", choices=AI_CHOICES,
                                widget=forms.RadioSelect, required=False)
    ai_description = forms.CharField(label="How did you use them?", widget=forms.Textarea(attrs={"rows": 3}),
                                     required=False)
    confirm = forms.BooleanField(
        label="This is our team's own work, it follows the competition rules, and any AI use is disclosed.",
        required=False,
    )


def _competition_for(team, pk):
    competition = get_object_or_404(Competition.objects.select_related("season"), pk=pk)
    if competition not in services.competitions_for_team(team):
        raise PermissionDenied
    return competition


def still_to_do(team):
    """What the team still owes before it's ready: the Team Info checklist items not done yet."""
    return [label for label, done in team_services.checklist(team) if not done]


@login_required
def team_list(request, team_id):
    team = load_team(team_id)
    if not team_services.can_view_team(request.user, team):
        raise PermissionDenied
    rows = []
    for competition in services.competitions_for_team(team):
        statuses = services.slot_status(competition, team)
        rows.append((competition, competition.window(), sum(s.done for s in statuses), len(statuses)))
    return render(request, "competitions/team_list.html", {"team": team, "rows": rows,
                                                           "still_to_do": still_to_do(team)})


@login_required
def team_detail(request, team_id, pk):
    team = load_team(team_id)
    if not services.can_view_submissions(request.user, None, team):
        raise PermissionDenied
    competition = _competition_for(team, pk)
    now = timezone.now()
    can_submit, window_message = services.can_submit(request.user, competition, team, now=now)
    is_team = bool(team_services.member_role_for(request.user, team))
    if request.method == "POST":
        if not can_submit:
            raise PermissionDenied
        form = SubmissionForm(request.POST, request.FILES)
        error = None
        if not form.is_valid():
            error = "Choose a file to upload."
        elif is_team and not form.cleaned_data["confirm"]:
            error = "Tick the box to confirm the upload follows the rules."
        else:
            data = form.cleaned_data
            ai_used = {"yes": True, "no": False}.get(data["ai_used"])
            try:
                services.submit(competition, team, data["slot"], data["file"], actor=request.user,
                                ai_used=ai_used, ai_description=data["ai_description"], now=now)
            except services.TeamDeleted as exc:
                messages.error(request, exc.messages[0])
                return redirect("home")
            except (ValidationError, PermissionDenied) as exc:
                error = " ".join(getattr(exc, "messages", None) or [str(exc)])
        if error:
            messages.error(request, error)
        else:
            messages.success(request, f"Uploaded {form.cleaned_data['slot'].name}. The newest upload is the one that counts.")
        return redirect("competitions:team_detail", team.team_id, competition.pk)
    return render(request, "competitions/team_detail.html", {
        "team": team,
        "competition": competition,
        "instructions": render_markdown(competition.instructions),
        "statuses": services.slot_status(competition, team),
        "can_submit": can_submit,
        "window_message": window_message,
        "is_team": is_team,
        "still_to_do": still_to_do(team),
        "form": SubmissionForm(),
    })


@login_required
def grading(request):
    """Graders: the competitions they grade."""
    competitions = services.grading_competitions(request.user)
    if not competitions and not has_role(request.user, Role.GRADER):
        raise PermissionDenied
    return render(request, "competitions/grading.html", {"competitions": competitions})


@login_required
def grading_detail(request, pk):
    """One competition's current submissions by team ID: no schools, people or team documents."""
    competition = get_object_or_404(Competition, pk=pk)
    if not services.can_grade(request.user, competition):
        raise PermissionDenied
    slots, rows = services.grading_overview(competition)
    return render(request, "competitions/grading_detail.html", {
        "competition": competition, "slots": slots, "rows": rows,
    })


@login_required
def download(request, pk):
    submission = get_object_or_404(
        Submission.objects.select_related("team__region", "team__season", "competition", "slot"), pk=pk
    )
    grader_only = False
    if not services.can_view_submissions(request.user, submission.competition, submission.team):
        if not (submission.is_current and services.can_grade(request.user, submission.competition)
                and services.is_eligible(submission.competition, submission.team)):
            raise PermissionDenied
        grader_only = True
    name = submission.grading_name if grader_only else submission.download_name
    response = FileResponse(submission.file.open("rb"), as_attachment=True, filename=name,
                            content_type=submission.content_type)
    response["X-Content-Type-Options"] = "nosniff"
    return response
