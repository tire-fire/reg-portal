from django.db import migrations


def normalize_team_ids(apps, schema_editor):
    Team = apps.get_model("teams", "Team")
    teams = Team.objects.using(schema_editor.connection.alias)
    max_length = Team._meta.get_field("team_id").max_length
    seen, updates = {}, []
    for pk, team_id in teams.order_by("pk").values_list("pk", "team_id").iterator():
        normalized = team_id.upper()
        if len(normalized) > max_length:
            raise RuntimeError(f"Cannot normalize Team ID for row {pk}: {normalized!r} exceeds {max_length} characters.")
        if normalized in seen:
            raise RuntimeError(
                f"Cannot normalize Team IDs: rows {seen[normalized]} and {pk} both normalize to {normalized!r}."
            )
        seen[normalized] = pk
        if normalized != team_id:
            updates.append(Team(pk=pk, team_id=normalized))
    teams.bulk_update(updates, ["team_id"], batch_size=500)


class Migration(migrations.Migration):
    dependencies = [("teams", "0004_coaches_and_join_links")]
    operations = [migrations.RunPython(normalize_team_ids, migrations.RunPython.noop)]
