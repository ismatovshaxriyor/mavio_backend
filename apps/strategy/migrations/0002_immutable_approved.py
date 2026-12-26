from django.db import migrations

# An approved version keeps its content and its approval for good: only its status moves on
# (active to superseded, superseded to archived), and ON DELETE SET NULL may drop the approver.
# Deleting one is refused unless the product goes with it, which is checked at commit, after the
# cascade. Row triggers do not fire on TRUNCATE, which the tests use.
# No reverse step on purpose: rolling a release back must not remove the protection.
FORWARD = """
CREATE FUNCTION strategy_version_frozen() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF to_jsonb(NEW) - 'status' - 'updated_at' - 'approved_by_id'
            = to_jsonb(OLD) - 'status' - 'updated_at' - 'approved_by_id'
        AND (NEW.approved_by_id IS NULL
             OR NEW.approved_by_id IS NOT DISTINCT FROM OLD.approved_by_id)
        AND (NEW.status = OLD.status
             OR (OLD.status = 'active' AND NEW.status = 'superseded')
             OR (OLD.status = 'superseded' AND NEW.status = 'archived'))
    THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'an approved strategy version is immutable';
END
$$;
CREATE TRIGGER strategy_version_frozen
    BEFORE UPDATE ON strategy_strategyversion
    FOR EACH ROW WHEN (OLD.approved_at IS NOT NULL)
    EXECUTE FUNCTION strategy_version_frozen();

CREATE FUNCTION strategy_version_kept() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM products_product WHERE id = OLD.product_id) THEN
        RAISE EXCEPTION 'an approved strategy version cannot be deleted';
    END IF;
    RETURN NULL;
END
$$;
CREATE CONSTRAINT TRIGGER strategy_version_kept
    AFTER DELETE ON strategy_strategyversion
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW WHEN (OLD.approved_at IS NOT NULL)
    EXECUTE FUNCTION strategy_version_kept();
"""


class Migration(migrations.Migration):
    dependencies = [("strategy", "0001_initial")]

    operations = [migrations.RunSQL(FORWARD)]
