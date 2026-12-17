"""PostgreSQL versions of the SQLite triggers in 0002 and 0004 (append-only
history, frozen submitted reports, only drafts deleted, rewards frozen once
Closed, disputes kept). Runs only on PostgreSQL; on SQLite it does nothing.

Every refusal raises SQLSTATE 23000 (integrity_constraint_violation), which
Django reports as IntegrityError, like SQLite's RAISE(ABORT). The reward rule
looks at the report table, which a WHEN clause cannot, so it is a function.
"""

from django.db import migrations

ABORT = "integrity_constraint_violation"
HISTORY = "Report history cannot be changed or deleted."

FROZEN_AFTER_SUBMIT = (
    "reference",
    "program_id",
    "researcher_id",
    "asset_id",
    "asset_type_snapshot",
    "asset_identifier_snapshot",
    "asset_notes_snapshot",
    "asset_in_scope_snapshot",
    "program_revision_id",
    "category_id",
    "title",
    "affected_location",
    "summary",
    "steps_to_reproduce",
    "expected_vs_actual",
    "impact",
    "proof_of_concept",
    "remediation",
    "suggested_severity",
    "rules_acknowledged_at",
    "submitted_at",
    "created_at",
)
SET_ONCE = ("first_response_at", "triaged_at", "resolved_at", "closed_at")

FUNCTIONS = [
    f"""
    CREATE OR REPLACE FUNCTION reports_refuse() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        RAISE EXCEPTION USING MESSAGE = TG_ARGV[0], ERRCODE = '{ABORT}';
    END $$
    """,
    f"""
    CREATE OR REPLACE FUNCTION reports_reward_closed_frozen() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF NEW.report_id IS DISTINCT FROM OLD.report_id
           OR (SELECT status FROM reports_report WHERE id = OLD.report_id) = 'closed' THEN
            RAISE EXCEPTION USING
                MESSAGE = 'Reward decisions cannot change once the report is closed.',
                ERRCODE = '{ABORT}';
        END IF;
        RETURN NEW;
    END $$
    """,
]

_changed = " OR ".join(f"NEW.{c} IS DISTINCT FROM OLD.{c}" for c in FROZEN_AFTER_SUBMIT)
_reset = " OR ".join(f"(OLD.{c} IS NOT NULL AND NEW.{c} IS DISTINCT FROM OLD.{c})" for c in SET_ONCE)

TRIGGERS = [
    *[
        (f"{table}_no_{verb.lower()}", table, f"BEFORE {verb}", "", f"reports_refuse('{HISTORY}')")
        for table in ("reports_statuschange", "reports_severitychange", "reports_message")
        for verb in ("UPDATE", "DELETE")
    ],
    (
        "reports_report_submitted_frozen",
        "reports_report",
        "BEFORE UPDATE",
        f"WHEN (OLD.status <> 'draft' AND ({_changed} OR NEW.status = 'draft' OR {_reset}))",
        "reports_refuse('Submitted reports cannot be edited.')",
    ),
    (
        "reports_report_submitted_no_delete",
        "reports_report",
        "BEFORE DELETE",
        "WHEN (OLD.status <> 'draft')",
        "reports_refuse('Only drafts can be deleted.')",
    ),
    (
        "reports_reward_no_delete",
        "reports_rewarddecision",
        "BEFORE DELETE",
        "",
        "reports_refuse('Reward decisions cannot be deleted.')",
    ),
    ("reports_reward_closed_frozen", "reports_rewarddecision", "BEFORE UPDATE", "", "reports_reward_closed_frozen()"),
    (
        "reports_dispute_no_delete",
        "reports_dispute",
        "BEFORE DELETE",
        "",
        "reports_refuse('Disputes cannot be deleted.')",
    ),
    (
        "reports_dispute_resolved_frozen",
        "reports_dispute",
        "BEFORE UPDATE",
        "WHEN (OLD.status = 'resolved' OR NEW.report_id IS DISTINCT FROM OLD.report_id "
        "OR NEW.raised_by_id IS DISTINCT FROM OLD.raised_by_id OR NEW.reason IS DISTINCT FROM OLD.reason "
        "OR NEW.created_at IS DISTINCT FROM OLD.created_at)",
        "reports_refuse('Resolved disputes cannot be changed.')",
    ),
]


def create_sql():
    statements = [sql.strip() for sql in FUNCTIONS]
    for name, table, timing, condition, call in TRIGGERS:
        statements.append(f"CREATE TRIGGER {name} {timing} ON {table} FOR EACH ROW {condition} EXECUTE FUNCTION {call}")
    return statements


def drop_sql():
    statements = [f"DROP TRIGGER IF EXISTS {name} ON {table}" for name, table, *_ in TRIGGERS]
    return [*statements, "DROP FUNCTION IF EXISTS reports_reward_closed_frozen()", "DROP FUNCTION IF EXISTS reports_refuse()"]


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
        ("reports", "0004_reward_dispute_triggers"),
        ("programs", "0005_postgresql_triggers"),
    ]

    operations = [
        migrations.RunPython(create_triggers, drop_triggers),
    ]
