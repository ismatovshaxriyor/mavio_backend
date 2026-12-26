from django.conf import settings
from django.db import migrations

# The one change that must stay possible is ON DELETE SET NULL of the product. Everything else
# about a record is frozen. Row triggers do not fire on TRUNCATE, which the tests use.
# No reverse step on purpose: rolling a release back must not remove the protection.
FORWARD = """
CREATE FUNCTION usage_record_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF to_jsonb(NEW) - 'product_id' = to_jsonb(OLD) - 'product_id'
            AND NEW.product_id IS NULL AND OLD.product_id IS NOT NULL
        THEN
            RETURN NEW;
        END IF;
    END IF;
    RAISE EXCEPTION 'usage records are append-only';
END
$$;
CREATE TRIGGER usage_record_append_only
    BEFORE UPDATE OR DELETE ON usage_usagerecord
    FOR EACH ROW EXECUTE FUNCTION usage_record_append_only();
"""


def add_budgets(apps, schema_editor):
    Workspace = apps.get_model("workspaces", "Workspace")
    Budget = apps.get_model("usage", "Budget")
    Budget.objects.bulk_create(
        [
            Budget(workspace_id=pk, monthly_limit=settings.AI_DEFAULT_MONTHLY_BUDGET_USD)
            for pk in Workspace.objects.filter(budget=None).values_list("pk", flat=True)
        ],
        ignore_conflicts=True,
    )


class Migration(migrations.Migration):
    dependencies = [("usage", "0001_initial")]

    operations = [
        migrations.RunSQL(FORWARD),
        migrations.RunPython(add_budgets, migrations.RunPython.noop),
    ]
