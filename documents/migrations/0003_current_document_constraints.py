from django.db import migrations, models
from django.db.models.functions import RowNumber


def keep_newest_upload(apps, schema_editor):
    Document = apps.get_model("documents", "Document")
    if schema_editor.connection.vendor == "postgresql":
        # Hold writers through cleanup and index creation in this atomic migration.
        table = schema_editor.quote_name(Document._meta.db_table)
        schema_editor.execute(f"LOCK TABLE {table} IN SHARE ROW EXCLUSIVE MODE")
    documents = Document.objects.using(schema_editor.connection.alias)
    older_uploads = documents.filter(is_current=True).order_by().annotate(
        slot_rank=models.Window(
            expression=RowNumber(),
            partition_by=["team_id", "doc_type_id", "member_id", "requirement_id"],
            order_by=[models.F("uploaded_at").desc(), models.F("pk").desc()],
        )
    ).filter(slot_rank__gt=1).values("pk")
    documents.filter(pk__in=older_uploads).update(is_current=False)


class Migration(migrations.Migration):
    dependencies = [("documents", "0002_region_document_requirements")]

    operations = [
        migrations.RunPython(keep_newest_upload, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="document",
            constraint=models.UniqueConstraint(
                fields=["team", "doc_type", "member"],
                condition=models.Q(is_current=True, member__isnull=False, requirement__isnull=True),
                name="documents_one_current_per_member",
            ),
        ),
        migrations.AddConstraint(
            model_name="document",
            constraint=models.UniqueConstraint(
                fields=["team", "doc_type"],
                condition=models.Q(is_current=True, member__isnull=True, requirement__isnull=True),
                name="documents_one_current_per_team",
            ),
        ),
        migrations.AddConstraint(
            model_name="document",
            constraint=models.UniqueConstraint(
                fields=["team", "requirement", "member"],
                condition=models.Q(is_current=True, member__isnull=False, requirement__isnull=False),
                name="documents_one_current_per_member_form",
            ),
        ),
        migrations.AddConstraint(
            model_name="document",
            constraint=models.UniqueConstraint(
                fields=["team", "requirement"],
                condition=models.Q(is_current=True, member__isnull=True, requirement__isnull=False),
                name="documents_one_current_per_team_form",
            ),
        ),
    ]
