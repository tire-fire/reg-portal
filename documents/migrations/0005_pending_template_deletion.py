from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError


def require_empty_candidates(apps, schema_editor):
    Candidate = apps.get_model("documents", "PendingTemplateDeletion")
    if schema_editor.connection.vendor == "postgresql":
        table = schema_editor.quote_name(Candidate._meta.db_table)
        schema_editor.execute(f"LOCK TABLE {table} IN ACCESS EXCLUSIVE MODE")
    if Candidate.objects.using(schema_editor.connection.alias).exists():
        raise IrreversibleError(
            "Cannot reverse documents.0005_pending_template_deletion while template deletions are queued. "
            "Run manage.py retry_file_deletions before retrying the migration."
        )


class Migration(migrations.Migration):
    dependencies = [("documents", "0004_pending_file_deletion")]

    operations = [
        migrations.CreateModel(
            name="PendingTemplateDeletion",
            fields=[
                ("requirement_id", models.BigIntegerField(primary_key=True, serialize=False)),
                ("name", models.CharField(db_index=True, max_length=255)),
            ],
        ),
        migrations.RunPython(migrations.RunPython.noop, require_empty_candidates),
    ]
