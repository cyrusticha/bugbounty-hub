"""Record reviewed practice content in published.lock.json.

Run this only after the owner has approved the content (decision D5). It adds
fingerprints for new case versions and the requirements of new milestones.
It never changes anything already locked: changing a locked case needs a new
version number, and a locked milestone's requirements never change.
It writes only the lock files (published.lock.json, and writeups/published.lock.json
for the Phase 3 write-up challenges); it never touches the database.
"""

import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from journey import writeups as writeup_content
from journey.content import ContentError, build_lock, load_content


class Command(BaseCommand):
    # This command is how unlocked content gets locked, so the content system
    # check must not stop it; it validates the content itself below.
    requires_system_checks = []
    help = "Add reviewed practice content to the Journey lock file (writes only published.lock.json)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--content-dir", default=None, help="Content folder (default: JOURNEY_CONTENT_DIR)."
        )
        parser.add_argument("--check", action="store_true", help="Only report what would change.")

    def handle(self, *args, content_dir=None, check=False, **options):
        root = Path(content_dir or settings.JOURNEY_CONTENT_DIR)
        try:
            content = load_content(root)
            lock = build_lock(content)
        except ContentError as error:
            raise CommandError("Content problems:\n- " + "\n- ".join(error.problems)) from error
        if content.is_empty:
            raise CommandError(f"No content found in {root}.")
        writeup_dir = root / "writeups"
        try:
            writeups = writeup_content.load_writeups(writeup_dir)
            writeup_lock = writeup_content.build_lock(writeups)
        except ContentError as error:
            raise CommandError("Write-up problems:\n- " + "\n- ".join(error.problems)) from error
        writeups_changed = bool(writeups.writeups) and writeup_lock["writeups"] != writeups.lock
        if lock == content.lock and not writeups_changed:
            self.stdout.write("The lock file is up to date.")
            return
        added_cases = sum(len(v) for v in lock["cases"].values()) - sum(
            len(v) for v in content.lock.get("cases", {}).values()
        )
        added_milestones = len(lock["milestones"]) - len(content.lock.get("milestones", {}))
        added_writeups = sum(len(v) for v in writeup_lock["writeups"].values()) - sum(
            len(v) for v in writeups.lock.values()
        )
        summary = (
            f"{added_cases} case version(s), {added_milestones} milestone(s) "
            f"and {added_writeups} write-up version(s)"
        )
        if check:
            self.stdout.write(f"Would lock {summary}.")
            return
        if lock != content.lock:
            (root / "published.lock.json").write_text(
                json.dumps(lock, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
        if writeups_changed:
            writeup_content.write_lock(writeup_dir, writeup_lock)
        self.stdout.write(self.style.SUCCESS(f"Locked {summary}."))
