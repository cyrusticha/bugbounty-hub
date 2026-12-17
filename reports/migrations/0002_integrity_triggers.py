"""SQLite triggers protecting submitted reports and their history.

  * Status changes, severity changes and messages are append-only: any UPDATE
    or DELETE aborts (section 3.7, "history is append-only").
  * A submitted report's content, reference, snapshots, program revision,
    researcher and submission time can never change (FR-REPORT-09, FR-REPORT-12),
    it can never return to Draft, and its set-once timestamps stay set.
  * Only drafts can be deleted (section 3.1 deletion policy).
The services and models enforce the same rules; the triggers also stop direct
SQL. SQLite only: a move to PostgreSQL needs equivalent triggers.
"""

from django.db import migrations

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
HISTORY = "Report history cannot be changed or deleted."


def _append_only(table):
    return {
        f"{table}_no_update": f"""
            CREATE TRIGGER {table}_no_update BEFORE UPDATE ON {table}
            BEGIN SELECT RAISE(ABORT, '{HISTORY}'); END
        """,
        f"{table}_no_delete": f"""
            CREATE TRIGGER {table}_no_delete BEFORE DELETE ON {table}
            BEGIN SELECT RAISE(ABORT, '{HISTORY}'); END
        """,
    }


changed = " OR ".join(f"NEW.{column} IS NOT OLD.{column}" for column in FROZEN_AFTER_SUBMIT)
reset = " OR ".join(f"(OLD.{column} IS NOT NULL AND NEW.{column} IS NOT OLD.{column})" for column in SET_ONCE)

TRIGGERS = {
    **_append_only("reports_statuschange"),
    **_append_only("reports_severitychange"),
    **_append_only("reports_message"),
    "reports_report_submitted_frozen": f"""
        CREATE TRIGGER reports_report_submitted_frozen BEFORE UPDATE ON reports_report
        FOR EACH ROW WHEN OLD.status <> 'draft' AND ({changed} OR NEW.status = 'draft' OR {reset})
        BEGIN SELECT RAISE(ABORT, 'Submitted reports cannot be edited.'); END
    """,
    "reports_report_submitted_no_delete": """
        CREATE TRIGGER reports_report_submitted_no_delete BEFORE DELETE ON reports_report
        FOR EACH ROW WHEN OLD.status <> 'draft'
        BEGIN SELECT RAISE(ABORT, 'Only drafts can be deleted.'); END
    """,
}


def create_triggers(apps, schema_editor):
    if schema_editor.connection.vendor == "sqlite":
        for sql in TRIGGERS.values():
            schema_editor.execute(sql)


def drop_triggers(apps, schema_editor):
    if schema_editor.connection.vendor == "sqlite":
        for name in TRIGGERS:
            schema_editor.execute(f"DROP TRIGGER IF EXISTS {name}")


class Migration(migrations.Migration):
    dependencies = [
        ("reports", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(create_triggers, drop_triggers),
    ]
