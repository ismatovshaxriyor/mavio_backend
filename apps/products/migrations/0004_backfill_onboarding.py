from django.db import migrations


def backfill(apps, schema_editor):
    """Every product has an onboarding row; those made before this release get one here."""
    Product = apps.get_model("products", "Product")
    Onboarding = apps.get_model("products", "Onboarding")
    Onboarding.objects.bulk_create(
        [
            Onboarding(product=product, mode="website" if product.website_url else "manual")
            for product in Product.objects.filter(onboarding=None).iterator()
        ]
    )


class Migration(migrations.Migration):
    dependencies = [("products", "0003_product_archived_at_product_business_model_and_more")]

    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
