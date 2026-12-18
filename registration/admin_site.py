from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.db.models import Count
from django.shortcuts import render
from django.urls import reverse
from unfold.sites import UnfoldAdminSite

from accounts.roles import Role, has_role


class RegistrationAdminSite(UnfoldAdminSite):
    """The admin portal: team management for staff, configuration for administrators.

    Access comes from SSO groups (or the break-glass superuser), not the
    is_staff flag, so it follows the role mapping table. Viewers and
    Organizers get in for team pages only (see accounts.backends). A grading
    role alone does not grant access, so grading stays blind.
    """

    index_title = "Dashboard"

    def has_permission(self, request):
        return request.user.is_active and has_role(request.user, Role.VIEWER)

    def get_sidebar_list(self, request):
        """Drop links the user can't open, and groups left empty, from the sidebar."""
        groups = []
        for group in super().get_sidebar_list(request):
            items = [item for item in group["items"] if item.get("has_permission")]
            if items:
                groups.append({**group, "items": items})
        return groups

    def login(self, request, extra_context=None):
        next_url = request.GET.get("next", reverse("admin:index"))
        if request.user.is_authenticated:
            # Logged in but without a role that opens the portal.
            return render(request, "staff/no_access.html", status=403)
        return redirect_to_login(next_url, reverse("accounts:staff_login"))


def is_administrator(request):
    """Sidebar permission callback for configuration pages."""
    return has_role(request.user, Role.ADMINISTRATOR)


def is_organizer(request):
    """Sidebar permission callback for region leader pages (any region)."""
    return has_role(request.user, Role.ORGANIZER)


def environment_label(request):
    """Unfold's environment badge, so nobody mistakes a dev copy for production."""
    if settings.DEBUG:
        return ["Development", "warning"]
    return None


def dashboard(request, context):
    """Counts and navigation for the portal index (templates/admin/index.html)."""
    from django.contrib import admin

    from core.models import Event, Season, TeamState
    from teams.services import teams_visible_to

    season = Season.current()
    teams = teams_visible_to(request.user)
    if season:
        teams = teams.filter(season=season)
    counts = dict(teams.values_list("state__slug").annotate(n=Count("id")))
    states = {s.slug: s for s in TeamState.objects.filter(slug__in=["pending", "registered", "playing"])}
    team_list = reverse("admin:teams_team_changelist")
    season_filter = f"season__id__exact={season.id}&" if season else ""

    def team_stat(slug, label):
        state = states.get(slug)
        return {
            "label": label,
            "value": counts.get(slug, 0),
            "href": f"{team_list}?{season_filter}state__id__exact={state.id}" if state else team_list,
        }

    stats = [
        team_stat("pending", "Teams pending review"),
        team_stat("registered", "Teams registered"),
        team_stat("playing", "Teams playing"),
    ]
    if has_role(request.user, Role.ADMINISTRATOR):
        stats.append({
            "label": "Upcoming events",
            "value": Event.objects.published().upcoming().count(),
            "href": reverse("admin:core_event_changelist"),
        })
    context["stats"] = stats
    context["no_teams"] = not counts
    if season and not counts:
        from teams.models import Team

        context["can_add_teams"] = admin.site.get_model_admin(Team).has_add_permission(request)
    context["season"] = season

    # Use the same role-filtered groups as the sidebar.
    context["sections"] = admin.site.get_sidebar_list(request)
    return context
