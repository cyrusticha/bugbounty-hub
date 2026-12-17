from django.contrib.auth.base_user import AbstractBaseUser
from django.contrib.auth.models import PermissionsMixin
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone

from .managers import UserManager


class User(AbstractBaseUser, PermissionsMixin):
    """Platform account. Signs in with email; there is no username.

    Roles are derived, never chosen in a form: an administrator has is_staff,
    an organization owner has an owner membership (Stage 2), and every other
    active account is a researcher.
    """

    email = models.EmailField("email address", max_length=254, unique=True)
    display_name = models.CharField(max_length=60, help_text="Shown to others instead of the email address.")
    bio = models.TextField(max_length=500, blank=True)
    is_active = models.BooleanField(
        default=True, help_text="False when the account is suspended or deactivated."
    )
    is_staff = models.BooleanField(default=False, help_text="True only for platform administrators.")
    suspended_reason = models.TextField(blank=True)
    # Set when an administrator gives a temporary password (Revision 4 Part 7):
    # the user must choose a new password before doing anything else.
    must_change_password = models.BooleanField(default=False, editable=False)
    date_joined = models.DateTimeField(default=timezone.now)

    objects = UserManager()

    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS = ["display_name"]

    class Meta:
        verbose_name = "user"
        verbose_name_plural = "users"
        constraints = [
            # Case-insensitive uniqueness, enforced by the database itself.
            models.UniqueConstraint(Lower("email"), name="accounts_user_email_ci_unique"),
            # Emails are always stored in lowercase.
            models.CheckConstraint(condition=Q(email=Lower("email")), name="accounts_user_email_lowercase"),
            models.CheckConstraint(condition=~Q(email=""), name="accounts_user_email_not_empty"),
            models.CheckConstraint(
                condition=~Q(display_name=""), name="accounts_user_display_name_not_empty"
            ),
        ]

    def __str__(self):
        return self.display_name

    def clean(self):
        super().clean()
        self.email = self.__class__.objects.normalize_email(self.email)
        self.display_name = (self.display_name or "").strip()

    def save(self, *args, **kwargs):
        # Normalise on every save, not only through forms, so no code path can
        # store a mixed-case or padded email.
        self.email = self.__class__.objects.normalize_email(self.email)
        self.display_name = (self.display_name or "").strip()
        super().save(*args, **kwargs)

    def get_full_name(self):
        return self.display_name

    def get_short_name(self):
        return self.display_name
