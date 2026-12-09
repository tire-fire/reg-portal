import csv

from django.http import HttpResponse

from core import custom_fields


def _csv_response(filename):
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response, csv.writer(response)


def teams_csv(teams, questions=()):
    """One row per team, with a column per team registration question."""
    response, writer = _csv_response("teams.csv")
    writer.writerow([
        "Team ID", "Season", "School", "City", "State/Province", "Region", "Status",
        "Payment", "Coach", "Coach email", "Coach verified", "Captain", "Captain email",
        "Captain verified", "Members", "Registered at", *(q.label for q in questions),
    ])
    for team in teams:
        coach, captain = team.coach, team.captain
        writer.writerow([
            team.team_id, team.season.name, team.school_name, team.school_city,
            team.school_state, team.region.name, team.state.name,
            team.get_payment_status_display(),
            coach.full_name if coach else "", coach.email if coach else "",
            "yes" if coach and coach.is_verified else "no",
            captain.full_name if captain else "", captain.email if captain else "",
            "yes" if captain and captain.is_verified else "no",
            "; ".join(f"{m.full_name} <{m.email}>" for m in team.roster),
            team.created_at.isoformat(timespec="minutes"),
            *(custom_fields.format_answer(q, team.answers) for q in questions),
        ])
    return response


def people_csv(teams, questions=()):
    """One row per person (coach and players), with a column per person question.

    For catering lists, badges and the like.
    """
    response, writer = _csv_response("people.csv")
    writer.writerow([
        "Team ID", "School", "Region", "Status", "Name", "Role", "Email",
        "Presentation role", *(q.label for q in questions),
    ])
    for team in teams:
        people = [team.coach, *team.roster] if team.coach else team.roster
        for person in people:
            writer.writerow([
                team.team_id, team.school_name, team.region.name, team.state.name,
                person.full_name, person.get_kind_display(), person.email,
                person.presentation_role or "",
                *(
                    custom_fields.format_answer(q, person.answers)
                    if custom_fields.applies_to_member(q, person) else ""
                    for q in questions
                ),
            ])
    return response
