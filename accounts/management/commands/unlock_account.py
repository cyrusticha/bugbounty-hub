from axes.utils import reset
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from accounts.managers import UserManager
from audit.services import record_event


class Command(BaseCommand):
    help = (
        "Clear sign-in lockouts for an email address (from every IP address) and record it in the audit log."
    )

    def add_arguments(self, parser):
        parser.add_argument("email", help="Email address to unlock (letter case does not matter).")

    def handle(self, *args, **options):
        email = UserManager.normalize_email(options["email"])
        if not email:
            raise CommandError("Give an email address.")
        removed = reset(username=email)
        account = get_user_model().objects.filter(email=email).first()
        record_event(
            "auth.lockout_reset",
            target=account,
            summary="Lockout cleared with the unlock_account command",
        )
        self.stdout.write(self.style.SUCCESS(f"Cleared {removed} lockout record(s) for {email}."))
