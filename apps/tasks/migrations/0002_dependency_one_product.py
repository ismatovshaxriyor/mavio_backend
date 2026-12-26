from django.db import migrations

# A dependency never crosses products, whatever the code does.
FORWARD = """
CREATE FUNCTION task_dependency_one_product() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (SELECT product_id FROM tasks_task WHERE id = NEW.task_id)
            IS DISTINCT FROM (SELECT product_id FROM tasks_task WHERE id = NEW.depends_on_id)
    THEN
        RAISE EXCEPTION 'a task depends only on tasks of its own product';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER task_dependency_one_product
    BEFORE INSERT OR UPDATE ON tasks_taskdependency
    FOR EACH ROW EXECUTE FUNCTION task_dependency_one_product();
"""


class Migration(migrations.Migration):
    dependencies = [("tasks", "0001_initial")]

    operations = [migrations.RunSQL(FORWARD)]
