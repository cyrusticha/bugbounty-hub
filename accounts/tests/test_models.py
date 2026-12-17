from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.hashers import identify_hasher
from django.contrib.auth.models import PermissionsMixin
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import RequestFactory, TestCase

PASSWORD = "correct-horse-battery-staple"


class UserModelTests(TestCase):
    def setUp(self):
        self.User = get_user_model()

    def make(self, email="alice@example.com", display_name="Alice", password=PASSWORD, **extra):
        return self.User.objects.create_user(
            email=email, password=password, display_name=display_name, **extra
        )

    def test_custom_user_model_is_active(self):
        self.assertEqual(self.User._meta.label, "accounts.User")
        self.assertEqual(self.User.USERNAME_FIELD, "email")
        self.assertEqual(self.User.REQUIRED_FIELDS, ["display_name"])
        self.assertTrue(issubclass(self.User, PermissionsMixin))
        self.assertFalse(hasattr(self.User, "username"))

    def test_create_user_defaults(self):
        user = self.make()
        self.assertTrue(user.is_active)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertEqual(str(user), "Alice")
        self.assertEqual(user.get_full_name(), "Alice")
        self.assertEqual(user.get_short_name(), "Alice")

    def test_email_is_trimmed_and_lowercased(self):
        user = self.make(email="  Alice.Smith@Example.COM ")
        self.assertEqual(user.email, "alice.smith@example.com")

    def test_display_name_is_trimmed(self):
        self.assertEqual(self.make(display_name="  Alice  ").display_name, "Alice")

    def test_password_hashed_with_argon2(self):
        user = self.make()
        self.assertNotIn(PASSWORD, user.password)
        self.assertEqual(identify_hasher(user.password).algorithm, "argon2")
        self.assertTrue(user.check_password(PASSWORD))

    def test_no_password_gives_unusable_password(self):
        self.assertFalse(self.make(password=None).has_usable_password())

    def test_missing_email_or_display_name_rejected(self):
        with self.assertRaises(ValueError):
            self.make(email="   ")
        with self.assertRaises(ValueError):
            self.make(display_name="  ")

    def test_invalid_email_rejected(self):
        with self.assertRaises(ValidationError):
            self.make(email="not-an-email")

    def test_duplicate_email_rejected_case_insensitively_by_manager(self):
        self.make(email="alice@example.com")
        with self.assertRaises(ValidationError):
            self.make(email="ALICE@example.com", display_name="Other")

    def test_case_insensitive_uniqueness_enforced_by_database(self):
        """Bypass the model's normalisation with a raw UPDATE; the database must still refuse."""
        self.make(email="alice@example.com")
        other = self.make(email="bob@example.com", display_name="Bob")
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.User.objects.filter(pk=other.pk).update(email="Alice@Example.com")

    def test_database_rejects_uppercase_email(self):
        user = self.make()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.User.objects.filter(pk=user.pk).update(email="Alice@example.com")

    def test_database_rejects_empty_email_and_display_name(self):
        user = self.make()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.User.objects.filter(pk=user.pk).update(email="")
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.User.objects.filter(pk=user.pk).update(display_name="")

    def test_natural_key_lookup_ignores_case(self):
        user = self.make()
        self.assertEqual(self.User.objects.get_by_natural_key(" ALICE@example.com "), user)

    def test_authenticate_with_any_email_case(self):
        user = self.make()
        self.assertEqual(
            authenticate(RequestFactory().post("/"), username="Alice@Example.com", password=PASSWORD), user
        )
        self.assertIsNone(
            authenticate(
                RequestFactory().post("/"), username="alice@example.com", password="wrong-password-123"
            )
        )

    def test_inactive_user_cannot_authenticate(self):
        self.make(is_active=False)
        self.assertIsNone(
            authenticate(RequestFactory().post("/"), username="alice@example.com", password=PASSWORD)
        )

    def test_create_superuser_sets_flags(self):
        admin = self.User.objects.create_superuser(
            email="Admin@Example.com", password=PASSWORD, display_name="Admin"
        )
        self.assertTrue(admin.is_staff)
        self.assertTrue(admin.is_superuser)
        self.assertEqual(admin.email, "admin@example.com")

    def test_create_superuser_refuses_false_flags(self):
        with self.assertRaises(ValueError):
            self.User.objects.create_superuser(
                email="a@example.com", password=PASSWORD, display_name="A", is_staff=False
            )
        with self.assertRaises(ValueError):
            self.User.objects.create_superuser(
                email="b@example.com", password=PASSWORD, display_name="B", is_superuser=False
            )

    def test_save_normalises_email_outside_manager(self):
        user = self.User(email=" Carol@Example.com ", display_name="Carol")
        user.set_unusable_password()
        user.save()
        self.assertEqual(user.email, "carol@example.com")

    def test_clean_normalises(self):
        user = self.User(email=" Dan@Example.com ", display_name=" Dan ")
        user.clean()
        self.assertEqual((user.email, user.display_name), ("dan@example.com", "Dan"))
