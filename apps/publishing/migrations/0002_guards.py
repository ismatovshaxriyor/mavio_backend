from django.db import migrations

# What must hold whatever the code does: a published publication never changes, an uncertain one
# leaves that state only with a person's answer or a message id, a finished attempt is history,
# and a post that may be out cannot get another version or another approval.
# This creates functions and triggers and touches no row. The reverse removes only what it made.
FORWARD = """
CREATE FUNCTION publication_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status = 'published' THEN
        RAISE EXCEPTION 'a published publication never changes';
    END IF;
    IF OLD.status = 'uncertain' AND NEW.status <> 'uncertain'
        AND NOT (NEW.status = 'published' AND NEW.message_id IS NOT NULL)
        AND NEW.settled_at IS NOT DISTINCT FROM OLD.settled_at
    THEN
        RAISE EXCEPTION 'an uncertain publication is settled by a person';
    END IF;
    IF OLD.status = 'dispatching' AND NEW.status IN ('validating', 'cancelled', 'overdue')
    THEN
        RAISE EXCEPTION 'a post being sent cannot be taken back';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER publication_guard BEFORE UPDATE ON publishing_publication
    FOR EACH ROW EXECUTE FUNCTION publication_guard();

CREATE FUNCTION publication_attempt_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.finished_at IS NOT NULL THEN
        RAISE EXCEPTION 'a finished attempt never changes';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER publication_attempt_guard BEFORE UPDATE ON publishing_publicationattempt
    FOR EACH ROW EXECUTE FUNCTION publication_attempt_guard();

CREATE FUNCTION publication_content_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM publishing_publication
        WHERE content_id = NEW.id AND status IN ('dispatching', 'uncertain', 'published')
    ) THEN
        RAISE EXCEPTION 'a post that may be out cannot change';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER publication_content_guard BEFORE UPDATE ON content_content
    FOR EACH ROW
    WHEN (
        NEW.current_version IS DISTINCT FROM OLD.current_version
        OR (NEW.approval_id IS DISTINCT FROM OLD.approval_id AND NEW.approval_id IS NOT NULL)
    )
    EXECUTE FUNCTION publication_content_guard();
"""

REVERSE = """
DROP TRIGGER publication_content_guard ON content_content;
DROP FUNCTION publication_content_guard();
DROP TRIGGER publication_attempt_guard ON publishing_publicationattempt;
DROP FUNCTION publication_attempt_guard();
DROP TRIGGER publication_guard ON publishing_publication;
DROP FUNCTION publication_guard();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("publishing", "0001_initial"),
        ("content", "0005_approval_channel_id"),
    ]

    operations = [migrations.RunSQL(FORWARD, REVERSE)]
