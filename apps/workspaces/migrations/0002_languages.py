from django.db import migrations, models

_CHOICES = [("uz", "Uzbek (Latin)"), ("ru", "Russian"), ("en-US", "English (US)")]


def drop_spanish(apps, schema_editor):
    workspaces = apps.get_model("workspaces", "Workspace").objects
    workspaces.filter(default_language="es").update(default_language="en-US")


class Migration(migrations.Migration):
    dependencies = [("workspaces", "0001_initial")]

    operations = [
        migrations.AlterField(
            "workspace",
            "default_language",
            models.CharField(choices=_CHOICES, default="en-US", max_length=5),
        ),
        migrations.RunPython(drop_spanish, migrations.RunPython.noop),
    ]
