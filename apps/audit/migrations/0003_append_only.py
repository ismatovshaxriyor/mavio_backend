from django.db import migrations

# The one change that must stay possible is ON DELETE SET NULL: Django nulls actor_id or
# product_id when that row is deleted. Everything else about an event is frozen.
# Row triggers do not fire on TRUNCATE, which the test suite uses to clean up.
# No reverse step on purpose: rolling a release back must not remove the protection.
FORWARD = """
CREATE FUNCTION audit_event_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF to_jsonb(NEW) - 'actor_id' - 'product_id'
                = to_jsonb(OLD) - 'actor_id' - 'product_id'
            AND (NEW.actor_id IS NULL OR NEW.actor_id IS NOT DISTINCT FROM OLD.actor_id)
            AND (NEW.product_id IS NULL OR NEW.product_id IS NOT DISTINCT FROM OLD.product_id)
            AND (NEW.actor_id IS DISTINCT FROM OLD.actor_id
                 OR NEW.product_id IS DISTINCT FROM OLD.product_id)
        THEN
            RETURN NEW;
        END IF;
    END IF;
    RAISE EXCEPTION 'audit events are append-only';
END
$$;
CREATE TRIGGER audit_event_append_only
    BEFORE UPDATE OR DELETE ON audit_auditevent
    FOR EACH ROW EXECUTE FUNCTION audit_event_append_only();
"""


class Migration(migrations.Migration):
    dependencies = [("audit", "0002_initial")]

    operations = [migrations.RunSQL(FORWARD)]
