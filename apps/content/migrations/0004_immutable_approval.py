from django.db import migrations

# An approval never changes and goes only with its post. It names a version of its own post, and
# a post points only at an approval of its current version: an edit that does not end the approval
# is refused, whatever the code does.
# This creates functions and triggers and touches no row. The reverse removes only what it made.
FORWARD = """
CREATE TRIGGER content_approval_frozen BEFORE UPDATE ON content_approval
    FOR EACH ROW EXECUTE FUNCTION content_row_frozen();

CREATE FUNCTION content_approval_kept() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM content_content WHERE id = OLD.content_id) THEN
        RAISE EXCEPTION 'an approval goes only with its post';
    END IF;
    RETURN NULL;
END
$$;
CREATE CONSTRAINT TRIGGER content_approval_kept AFTER DELETE ON content_approval
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION content_approval_kept();

CREATE FUNCTION content_approval_own_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.content_id IS DISTINCT FROM
            (SELECT content_id FROM content_contentversion WHERE id = NEW.version_id)
    THEN
        RAISE EXCEPTION 'an approval names a version of its own post';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER content_approval_own_version BEFORE INSERT ON content_approval
    FOR EACH ROW EXECUTE FUNCTION content_approval_own_version();

CREATE FUNCTION content_approval_current() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.approval_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM content_approval a
        JOIN content_contentversion v ON v.id = a.version_id
        WHERE a.id = NEW.approval_id AND a.content_id = NEW.id
            AND v.number = NEW.current_version
    )
    THEN
        RAISE EXCEPTION 'a post holds only an approval of its current version';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER content_approval_current BEFORE INSERT OR UPDATE ON content_content
    FOR EACH ROW EXECUTE FUNCTION content_approval_current();
"""

REVERSE = """
DROP TRIGGER content_approval_current ON content_content;
DROP TRIGGER content_approval_own_version ON content_approval;
DROP TRIGGER content_approval_kept ON content_approval;
DROP TRIGGER content_approval_frozen ON content_approval;
DROP FUNCTION content_approval_current();
DROP FUNCTION content_approval_own_version();
DROP FUNCTION content_approval_kept();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("content", "0003_content_changes_by_name_content_changes_note_and_more"),
    ]

    operations = [migrations.RunSQL(FORWARD, REVERSE)]
