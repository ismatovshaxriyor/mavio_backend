from django.db import migrations

# As for usage records (0002), with nothing that may change. No reverse step on purpose.
FORWARD = """
CREATE FUNCTION platform_record_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'platform records are append-only';
END
$$;
CREATE TRIGGER platform_record_append_only
    BEFORE UPDATE OR DELETE ON usage_platformrecord
    FOR EACH ROW EXECUTE FUNCTION platform_record_append_only();
"""


class Migration(migrations.Migration):
    dependencies = [("usage", "0004_cost_ledger")]

    operations = [migrations.RunSQL(FORWARD)]
