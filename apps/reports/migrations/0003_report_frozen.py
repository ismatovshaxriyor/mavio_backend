from django.db import migrations

# A weekly report never changes, whatever the code does: making a week again adds a version. It
# goes only with its product (a delete is allowed). This creates a function and a trigger and
# touches no row; the reverse removes only what it made.
FORWARD = """
CREATE FUNCTION reports_weekly_frozen() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'a weekly report is immutable';
END
$$;
CREATE TRIGGER reports_weekly_frozen BEFORE UPDATE ON reports_weeklyreport
    FOR EACH ROW EXECUTE FUNCTION reports_weekly_frozen();
"""
REVERSE = """
DROP TRIGGER reports_weekly_frozen ON reports_weeklyreport;
DROP FUNCTION reports_weekly_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("reports", "0002_kpientry_weeklyreport")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
