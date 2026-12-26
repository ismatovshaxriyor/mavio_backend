from django.db import migrations, models

_CHOICES = [("uz", "Uzbek (Latin)"), ("ru", "Russian"), ("en-US", "English (US)")]


def drop_spanish(apps, schema_editor):
    apps.get_model("accounts", "User").objects.filter(lang_id="es").update(lang_id="en-US")


class Migration(migrations.Migration):
    dependencies = [("accounts", "0002_user_password_changed_at_user_theme_user_timezone_and_more")]

    operations = [
        # A rename keeps every stored value.
        migrations.RenameField("user", "ui_language", "lang_id"),
        migrations.AlterField(
            "user", "lang_id", models.CharField(choices=_CHOICES, default="en-US", max_length=5)
        ),
        migrations.RunPython(drop_spanish, migrations.RunPython.noop),
    ]
