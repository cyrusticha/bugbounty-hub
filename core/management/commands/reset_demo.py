"""Rebuild a separate demo database from scratch (NFR-06: "a command resets
local demo data").

    $env:SQLITE_FILENAME = "demo.sqlite3"
    python manage.py reset_demo --yes
    python manage.py runserver        # in the same window, to use the demo data

Safety:
  * development only: refuses unless DEBUG is on;
  * works only on a SQLite file whose name ends with "demo.sqlite3", so the
    real development database (db.sqlite3) can never be reset by it;
  * needs --yes, because the demo file is deleted and created again.
It then applies every migration and runs seed_demo, which prints the new
demo password.
"""

from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connections

DEMO_SUFFIX = "demo.sqlite3"


def demo_database_path():
    """The demo database file, or a CommandError explaining why there is none."""
    database = settings.DATABASES["default"]
    path = Path(str(database["NAME"]))
    if database["ENGINE"] != "django.db.backends.sqlite3" or not path.name.endswith(DEMO_SUFFIX):
        raise CommandError(
            f"reset_demo only resets a separate demo database whose file name ends with "
            f"'{DEMO_SUFFIX}'. Current database: {path.name}. "
            f'In PowerShell first run: $env:SQLITE_FILENAME = "demo.sqlite3"'
        )
    return path


class Command(BaseCommand):
    help = "Delete and rebuild the separate demo database (development only)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--yes", action="store_true", help="Confirm deleting and rebuilding the demo database."
        )

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("reset_demo only runs with DEBUG on (development settings).")
        path = demo_database_path()
        if not options["yes"]:
            raise CommandError(f"This deletes {path.name} and builds it again. Run it with --yes to confirm.")
        connections.close_all()
        for suffix in ("", "-journal", "-wal", "-shm"):
            Path(f"{path}{suffix}").unlink(missing_ok=True)
        self.stdout.write(f"Deleted {path.name}. Applying migrations...")
        call_command("migrate", verbosity=0, interactive=False)
        call_command("seed_demo", stdout=self.stdout)
        self.stdout.write(self.style.SUCCESS(f"{path.name} is ready with fresh demo data."))
