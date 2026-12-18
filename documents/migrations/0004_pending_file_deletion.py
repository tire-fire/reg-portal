from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError


def require_empty_queue(apps, schema_editor):
    PendingFileDeletion = apps.get_model("documents", "PendingFileDeletion")
    if schema_editor.connection.vendor == "postgresql":
        # Prevent inserts between the check and the table drop.
        table = schema_editor.quote_name(PendingFileDeletion._meta.db_table)
        schema_editor.execute(f"LOCK TABLE {table} IN ACCESS EXCLUSIVE MODE")
    if PendingFileDeletion.objects.using(schema_editor.connection.alias).exists():
        raise IrreversibleError(
            "Cannot reverse documents.0004_pending_file_deletion while file deletions are queued. "
            "Run manage.py retry_file_deletions with the correct private storage mounted, then retry the migration."
        )


class Migration(migrations.Migration):
    dependencies = [("documents", "0003_current_document_constraints")]

    operations = [
        migrations.CreateModel(
            name="PendingFileDeletion",
            fields=[("name", models.CharField(max_length=255, primary_key=True, serialize=False))],
        ),
        migrations.RunPython(migrations.RunPython.noop, require_empty_queue),
    ]
