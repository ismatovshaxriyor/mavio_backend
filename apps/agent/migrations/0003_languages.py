from django.db import migrations, models

_CHOICES = [("uz", "Uzbek (Latin)"), ("ru", "Russian"), ("en-US", "English (US)")]


def drop_spanish(apps, schema_editor):
    states = apps.get_model("agent", "AgentState").objects
    states.filter(content_language="es").update(content_language="en-US")


class Migration(migrations.Migration):
    dependencies = [("agent", "0002_backfill_state")]

    operations = [
        migrations.AlterField(
            "agentstate",
            "content_language",
            models.CharField(blank=True, choices=_CHOICES, max_length=5),
        ),
        migrations.RunPython(drop_spanish, migrations.RunPython.noop),
    ]
