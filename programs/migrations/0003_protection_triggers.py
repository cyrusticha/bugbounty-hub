"""Database triggers protecting programs and scope assets.

They refuse, at the database itself, changes made outside the application
(raw SQL, the sqlite3 tool, dbshell):
  * any UPDATE of an asset that is already retired, whatever the columns (D14);
  * any DELETE of an asset that is already retired (D14);
  * any DELETE of an asset whose program has been published (D15);
  * moving an asset to another program (fix F1);
  * a published program returning to Draft, or its publication date being
    cleared or changed (fix F2);
  * deleting a program that has been published (fix F3).
Retiring an active asset is still allowed: that UPDATE starts from a row that
is not yet retired. Publishing a Draft is still allowed: its publication date
starts empty.

Created only on SQLite. A move to PostgreSQL needs equivalent triggers
(recorded in DEVELOPMENT_STATUS.md). Someone with direct file access can still
drop a trigger on purpose; this stops accidental or casual changes.
"""

from django.db import migrations

TRIGGERS = {
    "programs_scopeasset_retired_no_update": """
        CREATE TRIGGER programs_scopeasset_retired_no_update
        BEFORE UPDATE ON programs_scopeasset
        FOR EACH ROW WHEN OLD.is_retired
        BEGIN
            SELECT RAISE(ABORT, 'Retired scope assets cannot be changed or deleted.');
        END
    """,
    "programs_scopeasset_retired_no_delete": """
        CREATE TRIGGER programs_scopeasset_retired_no_delete
        BEFORE DELETE ON programs_scopeasset
        FOR EACH ROW WHEN OLD.is_retired
        BEGIN
            SELECT RAISE(ABORT, 'Retired scope assets cannot be changed or deleted.');
        END
    """,
    "programs_scopeasset_published_no_delete": """
        CREATE TRIGGER programs_scopeasset_published_no_delete
        BEFORE DELETE ON programs_scopeasset
        FOR EACH ROW WHEN (
            SELECT published_at FROM programs_program WHERE id = OLD.program_id
        ) IS NOT NULL
        BEGIN
            SELECT RAISE(ABORT, 'Assets of published programs cannot be deleted; retire them instead.');
        END
    """,
    "programs_scopeasset_program_fixed": """
        CREATE TRIGGER programs_scopeasset_program_fixed
        BEFORE UPDATE OF program_id ON programs_scopeasset
        FOR EACH ROW WHEN NEW.program_id IS NOT OLD.program_id
        BEGIN
            SELECT RAISE(ABORT, 'Scope assets cannot be moved to another program.');
        END
    """,
    "programs_program_publication_permanent": """
        CREATE TRIGGER programs_program_publication_permanent
        BEFORE UPDATE OF published_at, status ON programs_program
        FOR EACH ROW WHEN OLD.published_at IS NOT NULL AND (
            NEW.published_at IS NOT OLD.published_at OR NEW.status = 'draft'
        )
        BEGIN
            SELECT RAISE(
                ABORT, 'Published programs cannot return to Draft or change their publication date.'
            );
        END
    """,
    "programs_program_published_no_delete": """
        CREATE TRIGGER programs_program_published_no_delete
        BEFORE DELETE ON programs_program
        FOR EACH ROW WHEN OLD.published_at IS NOT NULL
        BEGIN
            SELECT RAISE(ABORT, 'Programs that have been published cannot be deleted.');
        END
    """,
}


def create_triggers(apps, schema_editor):
    if schema_editor.connection.vendor != "sqlite":
        return
    for sql in TRIGGERS.values():
        schema_editor.execute(sql)


def drop_triggers(apps, schema_editor):
    if schema_editor.connection.vendor != "sqlite":
        return
    for name in TRIGGERS:
        schema_editor.execute(f"DROP TRIGGER IF EXISTS {name}")


class Migration(migrations.Migration):
    dependencies = [
        ("programs", "0002_load_categories"),
    ]

    operations = [
        migrations.RunPython(create_triggers, drop_triggers),
    ]
