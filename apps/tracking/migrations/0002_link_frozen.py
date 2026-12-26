from django.db import migrations

# A person approves a post on the strength of where its short links lead, and the post then stays
# in a channel. So a link's slug, destination and written address never change, whatever the code
# does. Turning a link off and losing its post or product stay possible.
# This creates a function and a trigger and touches no row. The reverse removes both.
FORWARD = """
CREATE FUNCTION tracking_link_frozen() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.slug IS DISTINCT FROM OLD.slug
        OR NEW.destination IS DISTINCT FROM OLD.destination
        OR NEW.source_url IS DISTINCT FROM OLD.source_url
    THEN
        RAISE EXCEPTION 'the address of a tracked link never changes';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER tracking_link_frozen BEFORE UPDATE ON tracking_trackedlink
    FOR EACH ROW EXECUTE FUNCTION tracking_link_frozen();
"""

REVERSE = """
DROP TRIGGER tracking_link_frozen ON tracking_trackedlink;
DROP FUNCTION tracking_link_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("tracking", "0001_initial")]

    operations = [migrations.RunSQL(FORWARD, REVERSE)]
