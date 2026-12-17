"""PostgreSQL versions of the SQLite triggers in 0003 and 0004 (D12, D14, D15,
F1-F3). Runs only on PostgreSQL; on SQLite this migration does nothing.

Every refusal raises SQLSTATE 23000 (integrity_constraint_violation), which
Django reports as IntegrityError, exactly like SQLite's RAISE(ABORT).
PostgreSQL does not allow subqueries in a trigger's WHEN clause, so the rule
that looks at the program table is a small function instead.
"""

from django.db import migrations

ABORT = "integrity_constraint_violation"

FUNCTIONS = [
    f"""
    CREATE OR REPLACE FUNCTION programs_refuse() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        RAISE EXCEPTION USING MESSAGE = TG_ARGV[0], ERRCODE = '{ABORT}';
    END $$
    """,
    f"""
    CREATE OR REPLACE FUNCTION programs_asset_published_no_delete() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF EXISTS (SELECT 1 FROM programs_program WHERE id = OLD.program_id AND published_at IS NOT NULL) THEN
            RAISE EXCEPTION USING
                MESSAGE = 'Assets of published programs cannot be deleted; retire them instead.',
                ERRCODE = '{ABORT}';
        END IF;
        RETURN OLD;
    END $$
    """,
]

# (name, table, timing and condition, function call)
TRIGGERS = [
    (
        "programs_scopeasset_retired_no_update",
        "programs_scopeasset",
        "BEFORE UPDATE",
        "WHEN (OLD.is_retired)",
        "programs_refuse('Retired scope assets cannot be changed or deleted.')",
    ),
    (
        "programs_scopeasset_retired_no_delete",
        "programs_scopeasset",
        "BEFORE DELETE",
        "WHEN (OLD.is_retired)",
        "programs_refuse('Retired scope assets cannot be changed or deleted.')",
    ),
    (
        "programs_scopeasset_published_no_delete",
        "programs_scopeasset",
        "BEFORE DELETE",
        "",
        "programs_asset_published_no_delete()",
    ),
    (
        "programs_scopeasset_program_fixed",
        "programs_scopeasset",
        "BEFORE UPDATE OF program_id",
        "WHEN (NEW.program_id IS DISTINCT FROM OLD.program_id)",
        "programs_refuse('Scope assets cannot be moved to another program.')",
    ),
    (
        "programs_program_publication_permanent",
        "programs_program",
        "BEFORE UPDATE OF published_at, status",
        "WHEN (OLD.published_at IS NOT NULL AND "
        "(NEW.published_at IS DISTINCT FROM OLD.published_at OR NEW.status = 'draft'))",
        "programs_refuse('Published programs cannot return to Draft or change their publication date.')",
    ),
    (
        "programs_program_published_no_delete",
        "programs_program",
        "BEFORE DELETE",
        "WHEN (OLD.published_at IS NOT NULL)",
        "programs_refuse('Programs that have been published cannot be deleted.')",
    ),
    (
        "programs_revision_no_update",
        "programs_programrevision",
        "BEFORE UPDATE",
        "",
        "programs_refuse('Program revisions cannot be changed or deleted.')",
    ),
    (
        "programs_revision_no_delete",
        "programs_programrevision",
        "BEFORE DELETE",
        "",
        "programs_refuse('Program revisions cannot be changed or deleted.')",
    ),
]


def create_sql():
    statements = [sql.strip() for sql in FUNCTIONS]
    for name, table, timing, condition, call in TRIGGERS:
        statements.append(f"CREATE TRIGGER {name} {timing} ON {table} FOR EACH ROW {condition} EXECUTE FUNCTION {call}")
    return statements


def drop_sql():
    statements = [f"DROP TRIGGER IF EXISTS {name} ON {table}" for name, table, *_ in TRIGGERS]
    return [*statements, "DROP FUNCTION IF EXISTS programs_asset_published_no_delete()", "DROP FUNCTION IF EXISTS programs_refuse()"]


def create_triggers(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        for sql in create_sql():
            schema_editor.execute(sql)


def drop_triggers(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        for sql in drop_sql():
            schema_editor.execute(sql)


class Migration(migrations.Migration):
    dependencies = [
        ("programs", "0004_programrevision"),
    ]

    operations = [
        migrations.RunPython(create_triggers, drop_triggers),
    ]
