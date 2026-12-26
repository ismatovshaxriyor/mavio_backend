from django.db import migrations


def create_states(apps, schema_editor):
    Product = apps.get_model("products", "Product")
    AgentState = apps.get_model("agent", "AgentState")
    missing = Product.objects.exclude(
        pk__in=AgentState.objects.values_list("product_id", flat=True)
    )
    AgentState.objects.bulk_create(
        (AgentState(product_id=pk) for pk in missing.values_list("pk", flat=True).iterator()),
        batch_size=1000,
        ignore_conflicts=True,
    )


class Migration(migrations.Migration):
    dependencies = [
        ("agent", "0001_initial"),
        ("products", "0004_backfill_onboarding"),
    ]

    operations = [migrations.RunPython(create_states, migrations.RunPython.noop)]
