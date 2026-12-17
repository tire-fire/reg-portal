from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("documents", "0003_current_document_constraints")]

    operations = [
        migrations.CreateModel(
            name="PendingFileDeletion",
            fields=[("name", models.CharField(max_length=255, primary_key=True, serialize=False))],
        ),
    ]
