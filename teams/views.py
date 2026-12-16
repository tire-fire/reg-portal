import nh3
from django import forms as django_forms
from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Prefetch
from django.core.cache import cache
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from core.emails import absolute_url
from django.views.decorators.http import require_GET, require_POST

from core.markdown import render_markdown
from core.models import PaymentPage, PortalSettings, Season

from . import services
from .forms import (
    AcceptInviteForm,
    CoachForm,
    MemberForm,
    RegistrationCoachForm,
    RegistrationForm,
    SCHOOL_REGISTERED,
    RequiredMemberForm,
    TeamDetailsForm,
    check_member_emails,
)
from accounts.roles import is_staff_member
from core import custom_fields, rules as team_rules_mod
from documents import services as document_services
from .models import Team, TeamMember
from .services import TeamRuleError


def load_team(team_id):
    queryset = Team.objects.select_related("season", "state", "region").prefetch_related(
        Prefetch("members", queryset=TeamMember.objects.select_related("presentation_role"))
    )
    return get_object_or_404(queryset, team_id=team_id.upper())


def back_to_team(request, team):
    if services.member_role_for(request.user, team):
        return redirect(f"{reverse('teams:dashboard')}?team={team.team_id}")
    return redirect("admin:teams_team_change", team.pk)


# Registration ----------------------------------------------------------------


def register(request, code=None):
    season = Season.current()
    open_regions = team_rules_mod.open_regions(season)
    if not open_regions:
        return render(request, "teams/registration_closed.html", {"season": season})

    user = request.user if request.user.is_authenticated else None
    if user is not None and (user.is_sso or is_staff_member(user)):
        messages.error(request, "Staff accounts can't register teams.")
        return redirect("home")

    all_rules = [rules for _, rules in open_regions]
    # Rows are added with the "Add team member" / "Add coach" buttons, up to the
    # largest limit of any open region; the chosen region's own limit is
    # checked on submit (and by the buttons, from region_limits).
    max_members = max(max(r.max_students for r in all_rules) - 1, 0)
    max_coaches = max(r.max_coaches for r in all_rules)
    MemberFormSet = django_forms.formset_factory(MemberForm, extra=0, max_num=max_members)
    CoachFormSet = django_forms.formset_factory(
        RegistrationCoachForm, extra=min(1, max_coaches), max_num=max_coaches
    )
    region_limits = {
        region.pk: {
            "members": max(rules.max_students - 1, 0),
            "min_coaches": rules.min_coaches,
            "max_coaches": rules.max_coaches,
            "coaches": rules.coach_summary(),
        }
        for region, rules in open_regions
    }
    # A region's registration link (/register/<code>/) picks the region in advance.
    initial = {"region": r.pk for r, _ in open_regions if code and r.registration_code == code}
    form = RegistrationForm(
        request.POST or None, season=season, user=user, open_regions=open_regions, initial=initial
    )
    members = MemberFormSet(
        request.POST or None,
        prefix="members",
        form_kwargs={
            "questions": custom_fields.person_questions("member"),
            "show_alternate": any(r.max_alternates for r in all_rules),
            "show_graduate": any(r.max_graduates is not None for r in all_rules),
        },
    )
    coaches = CoachFormSet(request.POST or None, prefix="coaches")

    coach_error = None
    if request.method == "POST" and form.is_valid() and coaches.is_valid():
        rules = form.region_rules.get(form.cleaned_data["region"])
        try:
            services.check_coaches(rules, sum(1 for c in coaches if not c.is_blank))
        except TeamRuleError as exc:
            coach_error = str(exc)

    if (
        request.method == "POST"
        and form.is_valid()
        and members.is_valid()
        and coaches.is_valid()
        and coach_error is None
        and check_member_emails(form, members, coaches)
    ):
        data = form.cleaned_data
        reg = services.Registration(
            school_name=data["school_name"],
            school_city=data["school_city"],
            school_state=data["school_state"],
            region=data["region"],
            captain_name=data["captain_name"],
            captain_email=data.get("captain_email", ""),
            coaches=tuple(
                (c.cleaned_data["full_name"], c.cleaned_data["email"]) for c in coaches if not c.is_blank
            ),
            password=data.get("password"),
            members=tuple(
                (m.cleaned_data["full_name"], m.cleaned_data["email"],
                 m.cleaned_data.get("presentation_role"), m.collected_answers,
                 m.cleaned_data.get("is_alternate", False), m.cleaned_data.get("is_graduate", False))
                for m in members
                if not m.is_blank
            ),
            team_answers=form.team_answers,
            captain_is_graduate=data.get("captain_is_graduate", False),
            captain_answers=form.captain_answers,
        )
        try:
            team = services.register_team(season, reg, user=user)
        except TeamRuleError as exc:
            form.add_error(None, str(exc))
        else:
            if user is None:
                login(request, team.captain.user, backend="accounts.backends.LocalBackend")
            messages.success(
                request,
                f"Team {team.team_id} registered. Check your email and resend missing links from Team Info.",
            )
            return redirect(f"{reverse('teams:dashboard')}?team={team.team_id}")

    return render(
        request,
        "teams/register.html",
        {
            "form": form,
            "members": members,
            "coaches": coaches,
            "coach_error": coach_error,
            "region_limits": region_limits,
            "season": season,
            "open_regions": open_regions,
        },
    )


LIVE_CHECK_LIMIT = 60  # lookups per visitor per window
LIVE_CHECK_WINDOW = 10 * 60


@require_GET
def register_check(request):
    """Live check for one registration field, called as the user leaves it.

    Returns {"status": "ok" | "error" | "warning", "code", "message"}. It says
    nothing the form wouldn't say on submit, and is rate-limited per IP to
    make bulk lookups of who is registered impractical.
    """
    season = Season.current()
    if season is None or not season.can_register:
        return JsonResponse({"status": "ok"})

    key = "register-check:" + request.META.get("REMOTE_ADDR", "")
    count = cache.get_or_set(key, 0, LIVE_CHECK_WINDOW)
    if count >= LIVE_CHECK_LIMIT:
        return JsonResponse({"status": "ok", "code": "rate_limited"}, status=429)
    try:
        cache.incr(key)
    except ValueError:
        cache.set(key, 1, LIVE_CHECK_WINDOW)

    field, value = request.GET.get("field", ""), request.GET.get("value", "").strip()
    if field == "school_name":
        if services.school_registered(value, season):
            return JsonResponse({"status": "warning", "code": "school_registered", "message": SCHOOL_REGISTERED})
        return JsonResponse({"status": "ok"})
    if field in {"captain_email", "coach_email", "member_email"}:
        problem = services.email_problem(
            value,
            season,
            as_captain=field == "captain_email",
            user=request.user if request.user.is_authenticated else None,
        )
        if problem == services.ACCOUNT_EXISTS:
            return JsonResponse({
                "status": "error",
                "code": "account_exists",
                "message": problem,
                "login_url": f"{reverse('accounts:login')}?next={reverse('teams:register')}",
            })
        if problem:
            return JsonResponse({"status": "error", "code": "email_taken", "message": problem})
        return JsonResponse({"status": "ok"})
    return JsonResponse({"status": "ok"})


def verify(request, token):
    member = services.member_from_token(token)
    if member is None:
        return render(request, "teams/link_invalid.html", status=400)
    if member.kind == TeamMember.Kind.COACH and member.user is None:
        # A coach without an account needs to set a password first.
        return redirect("teams:invite", token)
    try:
        services.mark_verified(member, member.user)
    except TeamRuleError:
        return render(request, "teams/link_invalid.html", status=400)
    messages.success(request, f"Thanks, {member.email} is verified.")
    if request.user.is_authenticated:
        return redirect(f"{reverse('teams:dashboard')}?team={member.team.team_id}")
    return redirect("accounts:login")


def invite(request, token):
    """Coach invitation, or a captain's for a team the organizers created."""
    coach = services.member_from_token(token)
    is_captain = coach is not None and coach.kind == TeamMember.Kind.CAPTAIN
    if coach is None or coach.kind not in (TeamMember.Kind.COACH, TeamMember.Kind.CAPTAIN):
        return render(request, "teams/link_invalid.html", status=400)
    role = "captain" if is_captain else "coach"
    team = coach.team
    if coach.is_verified:
        messages.info(request, "You've already accepted this invitation.")
        return redirect("teams:dashboard" if request.user.is_authenticated else "accounts:login")

    existing = get_user_model().objects.filter(email=coach.email).first()
    form = AcceptInviteForm(
        request.POST or None,
        needs_password=existing is None,
        initial={"full_name": coach.full_name},
        answers=coach.answers,
        kind="member" if is_captain else "coach",
    )
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "decline" and not is_captain:
                services.decline_coach_invite(coach)
                return render(request, "teams/invite_declined.html", {"team": team})
            if action == "accept" and form.is_valid():
                user, created = services.accept_invite(
                    coach,
                    full_name=form.cleaned_data["full_name"],
                    password=form.cleaned_data.get("password"),
                    answers=form.collected_answers,
                )
                if created:
                    login(request, user, backend="accounts.backends.LocalBackend")
                    messages.success(request, f"Welcome! You're now the {role} for {team.team_id}.")
                    return redirect(f"{reverse('teams:dashboard')}?team={team.team_id}")
                messages.success(
                    request, f"You're now the {role} for {team.team_id}. Log in to see the team."
                )
                return redirect("accounts:login")
        except TeamRuleError as exc:
            form.add_error(None, str(exc))

    return render(
        request,
        "teams/invite.html",
        {"coach": coach, "team": team, "form": form, "existing": existing, "is_captain": is_captain},
    )


# Team dashboard --------------------------------------------------------------


@login_required
def dashboard(request):
    teams = list(services.teams_for_user(request.user))
    if not teams:
        if request.user.is_sso or is_staff_member(request.user):
            return redirect("staff:home")
        return render(request, "teams/no_team.html")
    wanted = request.GET.get("team", "").upper()
    team = next((t for t in teams if t.team_id == wanted), teams[0])
    team = load_team(team.team_id)
    team_qs = custom_fields.team_questions()
    attach_answers(team)
    slots = document_services.slots(team)
    return render(
        request,
        "teams/dashboard.html",
        {
            "team": team,
            "teams": teams,
            "my_role": services.member_role_for(request.user, team),
            "checklist": services.checklist(team),
            "can_edit_roster": services.can_edit_roster(request.user, team),
            **roster_context(request, team),
            "rules": team_rules_mod.team_rules(team),
            "roster_open": services.roster_status(team),
            "has_payment_page": PaymentPage.for_team(team) is not None,
            "team_questions": team_qs,
            "document_slots": slots,
            "documents_done": sum(1 for s in slots if s.done),
            "team_answers": custom_fields.answer_rows(team_qs, team.answers),
            "competitions": competition_rows(team),
        },
    )


def competition_rows(team):
    """[(competition, uploaded, slots)] for the Team Info competitions card."""
    from competitions import services as competition_services

    rows = []
    for competition in competition_services.competitions_for_team(team):
        statuses = competition_services.slot_status(competition, team)
        rows.append((competition, sum(s.done for s in statuses), len(statuses)))
    return rows


def roster_context(request, team):
    """Coach rows, coach buttons and the join link, for teams/_roster.html."""
    can_edit = services.can_edit_roster(request.user, team)
    return {
        "coach_rows": services.coach_rows(request.user, team),
        "can_add_coach": services.can_add_coach(request.user, team),
        "join_url": (
            # The configured Base URL, like every emailed link, whichever hostname the coach is using.
            absolute_url(reverse("teams:join", args=[team.join_code]))
            if can_edit and team.join_code else None
        ),
    }


def attach_answers(team, *, hide_sensitive=False):
    """Give each member `answer_rows` for the roster table."""
    person_qs = custom_fields.person_questions(hide_sensitive=hide_sensitive)
    for member in team.members.all():
        member.answer_rows = custom_fields.answer_rows(
            [q for q in person_qs if custom_fields.applies_to_member(q, member)], member.answers
        )
    team.has_coach_questions = any(q.ask_coach for q in person_qs)


@login_required
def team_details(request, team_id):
    team = _roster_team(request, team_id)
    form = TeamDetailsForm(request.POST or None, team=team)
    if not form.questions:
        return back_to_team(request, team)
    if request.method == "POST" and form.is_valid():
        services.update_team_answers(team, form.collected_answers, actor=request.user)
        messages.success(request, "Team details saved.")
        return back_to_team(request, team)
    return render(
        request, "teams/member_form.html", {"team": team, "form": form, "title": "Team details"}
    )


@login_required
def payment(request, team_id):
    team = load_team(team_id)
    if not services.can_view_team(request.user, team):
        raise PermissionDenied
    page = PaymentPage.for_team(team)
    if page is None:
        raise Http404("No payment page has been set up yet.")
    return render(request, "teams/payment.html", {"team": team, "body": render_payment(page, team)})


def render_payment(page, team):
    fields = {
        "team_id": team.team_id,
        "school_name": team.school_name,
        "amount": page.amount,
        "region": team.region.name,
        "season": team.season.name,
    }
    text = page.body
    for key, value in fields.items():
        # Escape merge values so a school name can't inject markup.
        text = text.replace("{{" + key + "}}", nh3.clean_text(value))
    return render_markdown(text)


# Roster ------------------------------------------------------------------------


def _roster_team(request, team_id):
    team = load_team(team_id)
    if not services.can_edit_roster(request.user, team):
        raise PermissionDenied
    return team


@login_required
def member_add(request, team_id):
    team = _roster_team(request, team_id)
    form = RequiredMemberForm(request.POST or None, **flag_kwargs(team))
    if request.method == "POST" and form.is_valid():
        try:
            services.add_member(
                team, actor=request.user, answers=form.collected_answers, **form.details
            )
        except TeamRuleError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "Member added.")
            return back_to_team(request, team)
    return render(request, "teams/member_form.html", {"team": team, "form": form, "title": "Add member"})


def flag_kwargs(team, member=None):
    """Which roster checkboxes (alternate, graduate) a member form shows for this team."""
    rules = team_rules_mod.team_rules(team)
    if member is not None and member.kind == TeamMember.Kind.COACH:
        return {}
    captain = member is not None and member.kind == TeamMember.Kind.CAPTAIN
    return {
        "show_alternate": bool(rules.max_alternates) and not captain,
        "show_graduate": rules.max_graduates is not None,
    }


@login_required
def member_edit(request, team_id, member_id):
    team = _roster_team(request, team_id)
    member = get_object_or_404(TeamMember, team=team, pk=member_id)
    initial = {
        "full_name": member.full_name,
        "email": member.email,
        "presentation_role": member.presentation_role,
        "is_alternate": member.is_alternate,
        "is_graduate": member.is_graduate,
    }
    form = RequiredMemberForm(
        request.POST or None,
        initial=initial,
        questions=custom_fields.person_questions(member.kind),
        answers=member.answers,
        **flag_kwargs(team, member),
    )
    if member.can_log_in:
        form.fields["email"].disabled = True
    if member.kind == TeamMember.Kind.COACH:
        # The coach row only edits the coach's answers; Change coach replaces them.
        for name in ("full_name", "email", "presentation_role"):
            form.fields[name].disabled = True
    if request.method == "POST" and form.is_valid():
        try:
            services.update_member(
                member, actor=request.user, answers=form.collected_answers, **form.details
            )
        except TeamRuleError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "Member updated.")
            return back_to_team(request, team)
    return render(
        request,
        "teams/member_form.html",
        {"team": team, "form": form, "member": member, "title": f"Edit {member.full_name}"},
    )


@login_required
@require_POST
def member_remove(request, team_id, member_id):
    team = _roster_team(request, team_id)
    member = get_object_or_404(TeamMember, team=team, pk=member_id)
    try:
        services.remove_member(member, actor=request.user)
        messages.success(request, f"Removed {member.full_name}.")
    except TeamRuleError as exc:
        messages.error(request, str(exc))
    return back_to_team(request, team)


@login_required
@require_POST
def member_resend(request, team_id, member_id):
    team = load_team(team_id)
    member = get_object_or_404(TeamMember, team=team, pk=member_id)
    if not (services.can_manage_team(request.user, team) or services.member_role_for(request.user, team)):
        raise PermissionDenied
    try:
        services.resend(member, actor=request.user)
        messages.success(request, f"Requested a new link for {member.email}.")
    except TeamRuleError as exc:
        messages.error(request, str(exc))
    return back_to_team(request, team)


@login_required
def coach_change(request, team_id, member_id):
    team = load_team(team_id)
    old = get_object_or_404(TeamMember, team=team, pk=member_id, kind=TeamMember.Kind.COACH)
    if not services.can_change_coach(request.user, team, old):
        raise PermissionDenied
    form = CoachForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            services.change_coach(team, actor=request.user, old=old, **form.cleaned_data)
        except TeamRuleError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "Coach changed. An invitation was requested.")
            return back_to_team(request, team)
    return render(
        request, "teams/coach_form.html",
        {"team": team, "form": form, "old": old, "title": f"Change coach {old.full_name}"},
    )


@login_required
def coach_add(request, team_id):
    team = load_team(team_id)
    if not services.can_add_coach(request.user, team):
        raise PermissionDenied
    form = CoachForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            services.add_coach(team, actor=request.user, **form.cleaned_data)
        except TeamRuleError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "Coach added. An invitation was requested.")
            return back_to_team(request, team)
    return render(request, "teams/coach_form.html", {"team": team, "form": form, "title": "Add coach"})


@login_required
@require_POST
def coach_remove(request, team_id, member_id):
    team = load_team(team_id)
    coach = get_object_or_404(TeamMember, team=team, pk=member_id, kind=TeamMember.Kind.COACH)
    if not services.can_remove_coach(request.user, team, coach):
        raise PermissionDenied
    try:
        services.remove_coach(coach, actor=request.user)
        messages.success(request, f"Removed coach {coach.full_name}.")
    except TeamRuleError as exc:
        messages.error(request, str(exc))
    return back_to_team(request, team)


# Join links --------------------------------------------------------------------


@login_required
@require_POST
def join_link(request, team_id):
    """Create a new join link (replacing any old one) or turn it off."""
    team = _roster_team(request, team_id)
    enabled = request.POST.get("action") != "disable"
    services.set_join_link(team, enabled=enabled, actor=request.user)
    if enabled:
        messages.success(request, "New join link created. Any older link no longer works.")
    else:
        messages.success(request, "Join link turned off.")
    return back_to_team(request, team)


def join(request, code):
    """Public page behind a team's private join link: a member adds themselves."""
    team = services.team_for_join_code(code)
    if team is None:
        return render(request, "teams/link_invalid.html", {"join": True}, status=404)
    roster_open = services.roster_status(team)[0]
    rules = team_rules_mod.team_rules(team)
    full = len(team.roster) >= rules.max_students
    form = RequiredMemberForm(request.POST or None, **flag_kwargs(team))
    if request.method == "POST" and roster_open and not full and form.is_valid():
        try:
            member = services.add_member(team, via_join_link=True, answers=form.collected_answers, **form.details)
        except TeamRuleError as exc:
            form.add_error(None, str(exc))
        else:
            return render(request, "teams/join_done.html", {"team": team, "member": member})
    return render(
        request,
        "teams/join.html",
        {"team": team, "form": form, "roster_open": roster_open, "full": full, "rules": rules},
    )
