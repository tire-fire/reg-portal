from django.conf import settings
from django.db import models
from django.db.models import Q


class AnswersMixin:
    """`obj.cf_<key>` reads an answer for display (used by read-only admin pages)."""

    def __getattr__(self, name):
        if name.startswith("cf_"):
            from core.custom_fields import display_value

            return display_value(self.__dict__.get("answers") or {}, name[3:])
        raise AttributeError(name)


class Team(AnswersMixin, models.Model):
    class Payment(models.TextChoices):
        UNPAID = "unpaid", "Unpaid"
        INVOICED = "invoiced", "Invoiced"
        PAID = "paid", "Paid"
        WAIVED = "waived", "Waived"
        REFUNDED = "refunded", "Refunded"

    season = models.ForeignKey("core.Season", on_delete=models.PROTECT, related_name="teams")
    team_id = models.CharField("Team ID", max_length=20, unique=True)
    school_name = models.CharField(max_length=200)
    school_city = models.CharField(max_length=100, blank=True)
    school_state = models.CharField("State / province", max_length=100, blank=True)
    region = models.ForeignKey("core.Region", on_delete=models.PROTECT, related_name="teams")
    state = models.ForeignKey("core.TeamState", on_delete=models.PROTECT, related_name="teams")

    payment_status = models.CharField(
        max_length=20, choices=Payment.choices, default=Payment.UNPAID
    )
    payment_amount = models.CharField(max_length=50, blank=True)
    payment_reference = models.CharField(max_length=200, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    ready_notified_at = models.DateTimeField(null=True, blank=True)

    class RosterOverride(models.TextChoices):
        NONE = "", "Follow the deadline"
        OPEN = "open", "Reopened"
        LOCKED = "locked", "Locked"

    # Set by region leaders; wins over the roster deadline and the state's lock.
    roster_override = models.CharField(max_length=10, choices=RosterOverride.choices, blank=True, default="")
    roster_open_until = models.DateTimeField(null=True, blank=True)
    # Answers to team registration questions (core.CustomField), keyed by key.
    answers = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.team_id} – {self.school_name}"

    @property
    def coach(self):
        return self._member_of_kind(TeamMember.Kind.COACH)

    @property
    def captain(self):
        return self._member_of_kind(TeamMember.Kind.CAPTAIN)

    def _member_of_kind(self, kind):
        for member in self.members.all():
            if member.kind == kind:
                return member
        return None

    @property
    def roster(self):
        """Students (captain first, alternates last), excluding the coach."""
        students = [m for m in self.members.all() if m.kind != TeamMember.Kind.COACH]
        return sorted(
            students, key=lambda m: (m.kind != TeamMember.Kind.CAPTAIN, m.is_alternate, m.id)
        )

    @property
    def is_paid(self):
        return self.payment_status in {self.Payment.PAID, self.Payment.WAIVED}


class TeamMember(AnswersMixin, models.Model):
    class Kind(models.TextChoices):
        COACH = "coach", "Coach"
        CAPTAIN = "captain", "Captain"
        MEMBER = "member", "Member"

    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="members")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    full_name = models.CharField(max_length=200)
    email = models.EmailField()
    is_alternate = models.BooleanField("Alternate", default=False)
    is_graduate = models.BooleanField("Graduate student", default=False)
    presentation_role = models.ForeignKey(
        "core.PresentationRole", on_delete=models.SET_NULL, null=True, blank=True
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="team_memberships",
    )
    email_verified_at = models.DateTimeField(null=True, blank=True)
    invited_at = models.DateTimeField(null=True, blank=True)
    declined_at = models.DateTimeField(null=True, blank=True)
    # Answers to person registration questions (core.CustomField), keyed by key.
    answers = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["team", "kind", "id"]
        constraints = [
            models.UniqueConstraint(fields=["team", "email"], name="unique_team_member_email"),
            models.UniqueConstraint(
                fields=["team"], condition=Q(kind="coach"), name="one_coach_per_team"
            ),
            models.UniqueConstraint(
                fields=["team"], condition=Q(kind="captain"), name="one_captain_per_team"
            ),
        ]

    def __str__(self):
        return f"{self.full_name} ({self.get_kind_display()}, {self.team.team_id})"

    def save(self, *args, **kwargs):
        self.email = self.email.strip().lower()
        super().save(*args, **kwargs)

    @property
    def is_verified(self):
        return self.email_verified_at is not None

    @property
    def can_log_in(self):
        return self.kind in {self.Kind.COACH, self.Kind.CAPTAIN}
