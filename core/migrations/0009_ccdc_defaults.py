"""Switch the seeded defaults from CIRCUS to CCDC for the 2026-2027 season.

- The nine CCDC regionals, with the states each one covers (from the CCDC
  regional map). Regions that aren't CCDC regionals are turned off, not
  deleted, so existing teams keep their region.
- CCDC team rules as the portal defaults: 8 competitors, 4 alternates, at most
  2 graduate students, one team per school.
- CIRCUS presentation roles are removed (members just lose the role).
- The payment page no longer links to the CIRCUS site.
"""

from django.db import migrations

# (code, name, states). Order is the order shown at registration.
CCDC_REGIONS = [
    ("at-large", "At Large", "MT, WY, ND, SD, AK, HI"),
    ("mid-atlantic", "Mid-Atlantic", "PA, NJ, DE, MD, DC, VA, WV"),
    ("mid-west", "Mid-West", "MN, WI, IA, MO, IL, IN, MI, OH, KY"),
    ("northeast", "Northeast", "NY, VT, NH, ME, MA, RI, CT"),
    ("pacific-rim", "Pacific Rim", "WA, OR, ID"),
    ("rocky-mountain", "Rocky Mountain", "UT, CO, NE, KS"),
    ("southeast", "Southeast", "TN, NC, SC, GA, FL, AL, MS"),
    ("southwest", "Southwest", "NM, TX, OK, AR, LA"),
    ("western", "Western", "CA, NV, AZ"),
]

OLD_PAYMENT_LINK = "[payment link coming soon](https://circus.wccomps.org)"


def forwards(apps, schema_editor):
    Region = apps.get_model("core", "Region")
    PortalSettings = apps.get_model("core", "PortalSettings")
    PresentationRole = apps.get_model("core", "PresentationRole")
    PaymentPage = apps.get_model("core", "PaymentPage")

    codes = set()
    for order, (code, name, states) in enumerate(CCDC_REGIONS, start=1):
        Region.objects.update_or_create(
            code=code,
            defaults={
                "name": name,
                "states": states,
                "order": order,
                "active": True,
                "selectable_at_registration": True,
            },
        )
        codes.add(code)
    Region.objects.filter(code="nationals").update(
        name="National CCDC", order=100, selectable_at_registration=False
    )
    codes.add("nationals")
    Region.objects.exclude(code__in=codes).update(active=False, selectable_at_registration=False)

    PortalSettings.objects.get_or_create(pk=1)
    PortalSettings.objects.filter(pk=1).update(
        max_team_members=8, max_alternates=4, max_graduates=2, one_team_per_school=True
    )

    PresentationRole.objects.filter(
        name__in=["Project Manager", "Technical Analyst", "Forensic Analyst"]
    ).delete()

    for page in PaymentPage.objects.filter(body__contains=OLD_PAYMENT_LINK):
        page.body = page.body.replace(OLD_PAYMENT_LINK, "the payment link (coming soon)")
        page.save(update_fields=["body"])


class Migration(migrations.Migration):
    dependencies = [("core", "0008_ccdc_regions")]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
