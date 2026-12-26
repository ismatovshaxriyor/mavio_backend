from django.db import migrations

# As for strategy versions (0002): an approved plan keeps its content and its approval for good.
# Only pausing and resuming move it, and ON DELETE SET NULL may drop the approver. No reverse
# step on purpose.
FORWARD = """
CREATE FUNCTION weekly_plan_frozen() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF to_jsonb(NEW) - 'status' - 'paused_at' - 'updated_at' - 'approved_by_id'
            = to_jsonb(OLD) - 'status' - 'paused_at' - 'updated_at' - 'approved_by_id'
        AND (NEW.approved_by_id IS NULL
             OR NEW.approved_by_id IS NOT DISTINCT FROM OLD.approved_by_id)
        AND NEW.status IN ('active', 'paused')
    THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'an approved weekly plan is immutable';
END
$$;
CREATE TRIGGER weekly_plan_frozen
    BEFORE UPDATE ON strategy_weeklyplan
    FOR EACH ROW WHEN (OLD.approved_at IS NOT NULL)
    EXECUTE FUNCTION weekly_plan_frozen();

CREATE FUNCTION weekly_plan_kept() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM products_product WHERE id = OLD.product_id) THEN
        RAISE EXCEPTION 'an approved weekly plan cannot be deleted';
    END IF;
    RETURN NULL;
END
$$;
CREATE CONSTRAINT TRIGGER weekly_plan_kept
    AFTER DELETE ON strategy_weeklyplan
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW WHEN (OLD.approved_at IS NOT NULL)
    EXECUTE FUNCTION weekly_plan_kept();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("strategy", "0003_weeklyplan_planbrief_weeklyplan_plan_number_and_more")
    ]

    operations = [migrations.RunSQL(FORWARD)]
