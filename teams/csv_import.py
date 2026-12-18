"""Bulk team import from a CSV file, for organizers.

One row per person. Rows with the same `team` value make up one team (blank
`team` falls back to the school name). School and region only need to be on
one of a team's rows.
"""

import csv
import io
from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Q

from accounts.roles import Role, has_role
from core.models import Region, Season
from core.us_states import CODES, STATES

from . import services
from .models import Team, TeamMember
from .services import Registration, TeamRuleError

COLUMNS = ["team", "school_name", "school_city", "school_state", "region", "role", "name", "email", "graduate"]
REQUIRED = {"role", "name", "email"}
ROLES = {"captain", "coach", "member", "alternate"}
YES = {"yes", "y", "true", "1", "x"}
STATE_BY_NAME = {name.lower(): code for code, name in STATES}
MAX_ROWS = 5000
PREVIEW_EXPIRED = "The preview does not match the current season. Check the file again before importing."
SCHOOL_NAME_LIMIT = Team._meta.get_field("school_name").max_length
SCHOOL_CITY_LIMIT = Team._meta.get_field("school_city").max_length
PERSON_NAME_LIMIT = TeamMember._meta.get_field("full_name").max_length
EMAIL_LIMIT = TeamMember._meta.get_field("email").max_length

TEMPLATE = (
    ",".join(COLUMNS) + "\n"
    "lincoln,Lincoln University,Portland,OR,Pacific Rim,captain,Robin Lee,robin@lincoln.edu,no\n"
    "lincoln,,,,,coach,Dr. Sam Park,spark@lincoln.edu,\n"
    "lincoln,,,,,member,Ana Ruiz,ana@lincoln.edu,yes\n"
    "lincoln,,,,,alternate,Ben Ito,ben@lincoln.edu,\n"
)


class ImportFileError(Exception):
    """The file as a whole can't be read."""


@dataclass
class TeamResult:
    key: str
    lines: list = field(default_factory=list)
    school: str = ""
    region: object = None
    people: int = 0
    errors: list = field(default_factory=list)
    team: object = None

    @property
    def ok(self):
        return not self.errors


def read(text):
    """CSV text -> {team key: [(line number, row dict)]}, in file order."""
    text = text.lstrip("﻿")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ImportFileError("The file is empty.")
    reader.fieldnames = [(h or "").strip().lower().replace(" ", "_") for h in reader.fieldnames]
    missing = REQUIRED - set(reader.fieldnames)
    if missing:
        raise ImportFileError(f"Missing columns: {', '.join(sorted(missing))}. Download the template for the format.")
    groups = {}
    for line, row in enumerate(reader, start=2):
        if line > MAX_ROWS + 1:
            raise ImportFileError(f"The file has more than {MAX_ROWS} rows. Split it up.")
        row = {k: (v or "").strip() for k, v in row.items() if k}
        if not any(row.values()):
            continue
        key = row.get("team") or row.get("school_name") or f"(row {line})"
        groups.setdefault(key, []).append((line, row))
    if not groups:
        raise ImportFileError("The file has no rows.")
    return groups


def _first(rows, column):
    return next((row.get(column, "") for _, row in rows if row.get(column)), "")


def _region(value):
    if not value:
        return None
    return Region.objects.filter(Q(code__iexact=value) | Q(name__iexact=value), active=True).first()


def _state(value):
    value = value.strip()
    if value.upper() in CODES:
        return value.upper()
    return STATE_BY_NAME.get(value.lower())


def build(key, rows, season=None):
    """One team's rows -> (TeamResult, Registration or None)."""
    result = TeamResult(key=key, lines=[line for line, _ in rows], people=len(rows))
    errors = result.errors
    result.school = _first(rows, "school_name")
    if not result.school:
        errors.append("No school_name.")
    elif len(result.school) > SCHOOL_NAME_LIMIT:
        errors.append(f"School name must be at most {SCHOOL_NAME_LIMIT} characters.")
    city = _first(rows, "school_city")
    if len(city) > SCHOOL_CITY_LIMIT:
        errors.append(f"School city must be at most {SCHOOL_CITY_LIMIT} characters.")
    state_value = _first(rows, "school_state")
    state = _state(state_value) if state_value else ""
    if state is None:
        errors.append(f"Unknown state {state_value!r}; use a two-letter code like OR.")
    region_value = _first(rows, "region")
    result.region = _region(region_value)
    if result.region is None:
        errors.append(f"Unknown region {region_value!r}." if region_value else "No region.")

    captain = None
    coaches, members = [], []
    for line, row in rows:
        role = row.get("role", "").lower()
        name, email = row.get("name", ""), row.get("email", "").lower()
        if role not in ROLES:
            errors.append(f"Row {line}: role must be captain, coach, member or alternate.")
            continue
        if not name:
            errors.append(f"Row {line}: no name.")
        elif len(name) > PERSON_NAME_LIMIT:
            errors.append(f"Row {line}: name must be at most {PERSON_NAME_LIMIT} characters.")
        if len(email) > EMAIL_LIMIT:
            errors.append(f"Row {line}: email must be at most {EMAIL_LIMIT} characters.")
        else:
            try:
                validate_email(email)
            except ValidationError:
                errors.append(f"Row {line}: {email or 'blank'} isn't an email address.")
        graduate = row.get("graduate", "").lower() in YES
        if role == "captain":
            if captain:
                errors.append(f"Row {line}: a second captain.")
            captain = (name, email, graduate)
        elif role == "coach":
            coaches.append((name, email))
        else:
            members.append((name, email, None, {}, role == "alternate", graduate))
    if captain is None:
        errors.append("No captain.")
    if result.region is not None and season is not None:
        from core import rules as team_rules
        from teams.services import TeamRuleError, check_coaches

        try:
            check_coaches(team_rules.rules_for(season, result.region), len(coaches))
        except TeamRuleError as exc:
            errors.append(str(exc))
    if errors:
        return result, None
    return result, Registration(
        school_name=result.school,
        school_city=city,
        school_state=state or "",
        region=result.region,
        captain_name=captain[0],
        captain_email=captain[1],
        captain_is_graduate=captain[2],
        coaches=tuple(coaches),
        members=tuple(members),
    )


class _Preview(Exception):
    pass


def run(season, text, *, staff, commit=False, send_invites=True):
    """Check (and with `commit`, create) every team in the file.

    Teams with errors are skipped; the others are created. A preview runs the
    same checks, including clashes between teams in the file, then rolls back.
    """
    try:
        groups = read(text)
    except csv.Error as exc:
        raise ImportFileError(f"Could not read CSV. Check field sizes and quoting: {exc}") from exc
    results = []
    candidates = []
    for key, rows in groups.items():
        result, reg = build(key, rows, season)
        results.append(result)
        if result.region and not has_role(staff, Role.ORGANIZER, result.region):
            result.errors.insert(0, f"You can't add teams to {result.region}.")
        elif reg is not None:
            candidates.append((result, reg))

    current = Season.objects.filter(pk=season.pk, is_current=True)
    if not candidates:
        if not current.exists():
            raise TeamRuleError(PREVIEW_EXPIRED)
        return results

    try:
        with transaction.atomic():
            # Recheck after screening and protect the batch, including preview writes.
            season = current.select_for_update().first()
            if season is None:
                raise TeamRuleError(PREVIEW_EXPIRED)
            # Regions may have closed during screening or while we waited for the season.
            region_ids = {reg.region.pk for _, reg in candidates}
            active_regions = set(
                Region.objects.select_for_update(no_key=True).filter(pk__in=region_ids, active=True)
                .order_by("pk").values_list("pk", flat=True)
            )
            for result, reg in candidates:
                if reg.region.pk not in active_regions:
                    result.errors.append(f"{reg.region} is no longer available. Choose an active region.")
                    continue
                try:
                    with transaction.atomic():
                        result.team = services.register_team(
                            season, reg, staff=staff, send_invites=commit and send_invites
                        )
                except TeamRuleError as exc:
                    result.errors.append(str(exc))
            if not commit:
                raise _Preview
    except _Preview:
        for result in results:
            result.team = None
    return results
