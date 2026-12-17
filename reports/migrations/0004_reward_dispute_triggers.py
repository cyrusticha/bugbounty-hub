"""SQLite triggers for reward decisions and disputes.

  * A reward decision can never be deleted, and cannot change once its report
    is Closed ("editable until Closed", Revision 4 section 2.6).
  * A dispute can never be deleted, and a resolved dispute cannot change.
The services enforce the same rules; the triggers also stop direct SQL.
SQLite only: a move to PostgreSQL needs equivalent triggers.
"""

from django.db import migrations

TRIGGERS = {
    "reports_reward_no_delete": """
        CREATE TRIGGER reports_reward_no_delete BEFORE DELETE ON reports_rewarddecision
        BEGIN SELECT RAISE(ABORT, 'Reward decisions cannot be deleted.'); END
    """,
    "reports_reward_closed_frozen": """
        CREATE TRIGGER reports_reward_closed_frozen BEFORE UPDATE ON reports_rewarddecision
        FOR EACH ROW WHEN (SELECT status FROM reports_report WHERE id = OLD.report_id) = 'closed'
            OR NEW.report_id IS NOT OLD.report_id
        BEGIN SELECT RAISE(ABORT, 'Reward decisions cannot change once the report is closed.'); END
    """,
    "reports_dispute_no_delete": """
        CREATE TRIGGER reports_dispute_no_delete BEFORE DELETE ON reports_dispute
        BEGIN SELECT RAISE(ABORT, 'Disputes cannot be deleted.'); END
    """,
    "reports_dispute_resolved_frozen": """
        CREATE TRIGGER reports_dispute_resolved_frozen BEFORE UPDATE ON reports_dispute
        FOR EACH ROW WHEN OLD.status = 'resolved'
            OR NEW.report_id IS NOT OLD.report_id
            OR NEW.raised_by_id IS NOT OLD.raised_by_id
            OR NEW.reason IS NOT OLD.reason
            OR NEW.created_at IS NOT OLD.created_at
        BEGIN SELECT RAISE(ABORT, 'Resolved disputes cannot be changed.'); END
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
        ("reports", "0003_rewards_disputes"),
    ]

    operations = [
        migrations.RunPython(create_triggers, drop_triggers),
    ]
