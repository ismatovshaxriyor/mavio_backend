from django.db import migrations

# A version, an image and an acknowledgement never change, whatever the code does. A version is
# deleted only together with its post. A post points only at its own product's task and plan, a
# version only at its own post's image, and the current version never moves back. As the strategy
# app does (0002, 0004), the database holds these, not only the code.
# This creates functions and triggers and touches no row. The reverse removes only what it made.
FORWARD = """
CREATE FUNCTION content_row_frozen() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'this content row is immutable';
END
$$;
CREATE TRIGGER content_version_frozen BEFORE UPDATE ON content_contentversion
    FOR EACH ROW EXECUTE FUNCTION content_row_frozen();
CREATE TRIGGER content_image_frozen BEFORE UPDATE ON content_contentimage
    FOR EACH ROW EXECUTE FUNCTION content_row_frozen();
CREATE TRIGGER content_acknowledgement_frozen BEFORE UPDATE ON content_acknowledgement
    FOR EACH ROW EXECUTE FUNCTION content_row_frozen();

CREATE FUNCTION content_version_kept() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM content_content WHERE id = OLD.content_id) THEN
        RAISE EXCEPTION 'a content version goes only with its post';
    END IF;
    RETURN NULL;
END
$$;
CREATE CONSTRAINT TRIGGER content_version_kept AFTER DELETE ON content_contentversion
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION content_version_kept();

CREATE FUNCTION content_version_own_image() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.image_id IS NOT NULL AND NEW.content_id IS DISTINCT FROM
            (SELECT content_id FROM content_contentimage WHERE id = NEW.image_id)
    THEN
        RAISE EXCEPTION 'a version shows only an image of its own post';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER content_version_own_image BEFORE INSERT ON content_contentversion
    FOR EACH ROW EXECUTE FUNCTION content_version_own_image();

CREATE FUNCTION content_one_product() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.task_id IS NOT NULL AND NEW.product_id IS DISTINCT FROM
            (SELECT product_id FROM tasks_task WHERE id = NEW.task_id))
        OR (NEW.plan_id IS NOT NULL AND NEW.product_id IS DISTINCT FROM
            (SELECT product_id FROM strategy_weeklyplan WHERE id = NEW.plan_id))
    THEN
        RAISE EXCEPTION 'a post belongs to the task and plan of its own product';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER content_one_product BEFORE INSERT OR UPDATE ON content_content
    FOR EACH ROW EXECUTE FUNCTION content_one_product();

CREATE FUNCTION content_version_forward() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.current_version < OLD.current_version THEN
        RAISE EXCEPTION 'the current version of a post never moves back';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER content_version_forward BEFORE UPDATE ON content_content
    FOR EACH ROW EXECUTE FUNCTION content_version_forward();
"""

REVERSE = """
DROP TRIGGER content_version_forward ON content_content;
DROP TRIGGER content_one_product ON content_content;
DROP TRIGGER content_version_own_image ON content_contentversion;
DROP TRIGGER content_version_kept ON content_contentversion;
DROP TRIGGER content_version_frozen ON content_contentversion;
DROP TRIGGER content_image_frozen ON content_contentimage;
DROP TRIGGER content_acknowledgement_frozen ON content_acknowledgement;
DROP FUNCTION content_version_forward();
DROP FUNCTION content_one_product();
DROP FUNCTION content_version_own_image();
DROP FUNCTION content_version_kept();
DROP FUNCTION content_row_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("content", "0001_initial"),
        ("strategy", "0005_sectionsuggestion_notes"),
        ("tasks", "0002_dependency_one_product"),
    ]

    operations = [migrations.RunSQL(FORWARD, REVERSE)]
