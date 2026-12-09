"""Default configuration. Everything here can be edited in the admin UI."""

from django.db import migrations

REGIONS = [
    ("Western", "western", True),
    ("Eastern", "eastern", True),
    ("At-Large", "at-large", True),
    ("Nationals", "nationals", False),
]

# name, slug, team label, blocks_emails, roster_locked, is_initial, color, description
STATES = [
    ("Pending", "pending", "Pending review", True, False, True, "#d97706",
     "Self-registered. Not yet verified or confirmed."),
    ("Registered", "registered", "Registered", True, True, False, "#2563eb",
     "Confirmed for the season."),
    ("Playing", "playing", "Competing", True, True, False, "#16a34a",
     "Ready to play, or has played."),
    ("Withdrawn", "withdrawn", "Withdrawn", False, True, False, "#6b7280",
     "Left the season. People are free to join another team."),
    ("Rejected", "rejected", "Not accepted", False, True, False, "#dc2626",
     "Spam or ineligible. People are free to join another team."),
    ("Archived", "archived", "Archived", False, True, False, "#4b5563",
     "Season finished. People are free to join another team."),
]

# from, to, label, min_role, require_reason, check_verified, check_payment, check_roster, notify
TRANSITIONS = [
    ("pending", "registered", "Approve", "organizer", False, True, True, True, True),
    ("pending", "rejected", "Reject", "organizer", True, False, False, False, False),
    ("pending", "withdrawn", "Withdraw", "organizer", True, False, False, False, False),
    ("registered", "playing", "Mark as playing", "organizer", False, False, False, False, False),
    ("registered", "pending", "Return to pending", "organizer", True, False, False, False, True),
    ("registered", "withdrawn", "Withdraw", "organizer", True, False, False, False, True),
    ("registered", "archived", "Archive", "organizer", False, False, False, False, False),
    ("playing", "archived", "Archive", "organizer", False, False, False, False, False),
    ("playing", "withdrawn", "Withdraw", "organizer", True, False, False, False, True),
    ("withdrawn", "pending", "Reinstate", "administrator", True, False, False, False, False),
    ("rejected", "pending", "Reinstate", "administrator", True, False, False, False, False),
    ("archived", "playing", "Unarchive", "administrator", True, False, False, False, False),
]

PRESENTATION_ROLES = ["Project Manager", "Technical Analyst", "Forensic Analyst"]

ROLE_MAPPINGS = [
    ("circus-admins", "administrator"),
    ("circus-organizers", "organizer"),
    ("circus-graders", "grader"),
    ("circus-viewers", "viewer"),
]

PAYMENT_BODY = """## Registration fee

The registration fee for the {{season}} season is **{{amount}}** per team.

Pay at: [payment link coming soon](https://circus.wccomps.org)

Put your Team ID **{{team_id}}** in the payment memo so we can match it to
{{school_name}}. Staff will mark your team as paid once it arrives.
"""


def seed(apps, schema_editor):
    Region = apps.get_model("core", "Region")
    Season = apps.get_model("core", "Season")
    TeamState = apps.get_model("core", "TeamState")
    TeamTransition = apps.get_model("core", "TeamTransition")
    PresentationRole = apps.get_model("core", "PresentationRole")
    PaymentPage = apps.get_model("core", "PaymentPage")
    PortalSettings = apps.get_model("core", "PortalSettings")
    RoleMapping = apps.get_model("accounts", "RoleMapping")

    for order, (name, code, selectable) in enumerate(REGIONS):
        Region.objects.get_or_create(
            code=code,
            defaults={"name": name, "order": order, "selectable_at_registration": selectable},
        )

    states = {}
    for order, (name, slug, label, blocks, locked, initial, color, desc) in enumerate(STATES):
        states[slug], _ = TeamState.objects.get_or_create(
            slug=slug,
            defaults={
                "name": name, "team_label": label, "blocks_emails": blocks,
                "roster_locked": locked, "is_initial": initial, "color": color,
                "description": desc, "order": order * 10,
            },
        )
    for order, (src, dst, label, role, reason, verified, paid, roster, notify) in enumerate(TRANSITIONS):
        TeamTransition.objects.get_or_create(
            from_state=states[src],
            to_state=states[dst],
            defaults={
                "label": label, "min_role": role, "require_reason": reason,
                "check_verified": verified, "check_payment": paid, "check_roster": roster,
                "notify_team": notify, "order": order,
            },
        )

    for order, name in enumerate(PRESENTATION_ROLES):
        PresentationRole.objects.get_or_create(name=name, defaults={"order": order})
    for group, role in ROLE_MAPPINGS:
        RoleMapping.objects.get_or_create(
            group_name=group, role=role, defaults={"note": "Default; rename to match your IdP."}
        )

    season, _ = Season.objects.get_or_create(
        code="26",
        defaults={"name": "2026–2027", "is_current": True, "registration_open": True},
    )
    PaymentPage.objects.get_or_create(
        season=season, region=None, defaults={"amount": "TBD", "body": PAYMENT_BODY}
    )
    PortalSettings.objects.get_or_create(pk=1)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0002_initial"),
        ("accounts", "0001_initial"),
    ]

    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
