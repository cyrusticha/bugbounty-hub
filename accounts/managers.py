from django.contrib.auth.base_user import BaseUserManager
from django.core.validators import validate_email


class UserManager(BaseUserManager):
    """Creates users identified by email address instead of a username."""

    use_in_migrations = True

    @classmethod
    def normalize_email(cls, email):
        """Trim and lowercase the whole address.

        Every email is stored in lowercase so that sign-in and duplicate checks
        are case-insensitive. The database also enforces this (see User.Meta).
        """
        return (email or "").strip().lower()

    def get_by_natural_key(self, username):
        """Look a user up by email, ignoring letter case (used at sign-in)."""
        return self.get(**{self.model.USERNAME_FIELD: self.normalize_email(username)})

    def _create_user(self, email, password, **extra_fields):
        email = self.normalize_email(email)
        if not email:
            raise ValueError("An email address is required.")
        validate_email(email)

        display_name = (extra_fields.pop("display_name", "") or "").strip()
        if not display_name:
            raise ValueError("A display name is required.")

        user = self.model(email=email, display_name=display_name, **extra_fields)
        # A password of None gives an unusable password; it is never stored in plain text.
        user.set_password(password)
        user.full_clean(exclude=["password"])
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        """Used only by the first-administrator setup in Stage 1."""
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        if extra_fields.get("is_staff") is not True:
            raise ValueError("An administrator must have is_staff=True.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("An administrator must have is_superuser=True.")
        return self._create_user(email, password, **extra_fields)
