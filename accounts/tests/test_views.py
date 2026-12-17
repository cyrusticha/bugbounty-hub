from io import StringIO

from django.contrib.auth import SESSION_KEY, get_user_model
from django.contrib.auth.hashers import identify_hasher
from django.test import TestCase
from django.urls import reverse

from audit.models import AuditLog

from .helpers import PASSWORD, make_user

User = get_user_model()
NEW_PASSWORD = "a-brand-new-long-passphrase"


def actions():
    return list(AuditLog.objects.order_by("id").values_list("action", flat=True))


class RegistrationTests(TestCase):
    url = reverse("accounts:register")

    def post(self, **overrides):
        data = {
            "display_name": "Bob",
            "email": "Bob@Example.com",
            "password1": PASSWORD,
            "password2": PASSWORD,
        }
        data.update(overrides)
        return self.client.post(self.url, data)

    def test_page_renders(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Create an account")

    def test_successful_registration_creates_researcher_and_signs_in(self):
        response = self.post()
        self.assertRedirects(response, reverse("core:home"))
        user = User.objects.get()
        self.assertEqual(user.email, "bob@example.com")
        self.assertEqual(user.display_name, "Bob")
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertEqual(identify_hasher(user.password).algorithm, "argon2")
        self.assertEqual(int(self.client.session[SESSION_KEY]), user.pk)
        self.assertEqual(actions(), ["account.registered", "auth.login"])

    def test_role_fields_in_post_are_ignored(self):
        self.post(is_staff="on", is_superuser="on")
        user = User.objects.get()
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)

    def test_duplicate_email_rejected_in_any_case(self):
        make_user(email="bob@example.com", display_name="Original")
        response = self.post(email="BOB@EXAMPLE.COM")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "already exists")
        self.assertEqual(User.objects.count(), 1)

    def test_short_password_rejected(self):
        response = self.post(password1="Short1!", password2="Short1!")
        self.assertContains(response, "at least 12 characters")
        self.assertFalse(User.objects.exists())

    def test_common_password_rejected(self):
        response = self.post(password1="password1234", password2="password1234")
        self.assertContains(response, "too common")
        self.assertFalse(User.objects.exists())

    def test_mismatched_passwords_rejected(self):
        response = self.post(password2="something-else-entirely")
        self.assertContains(response, "do not match")
        self.assertFalse(User.objects.exists())

    def test_blank_display_name_rejected(self):
        response = self.post(display_name="   ")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.exists())

    def test_signed_in_user_is_redirected(self):
        self.client.force_login(make_user())
        self.assertRedirects(self.client.get(self.url), reverse("core:home"))


class SignInTests(TestCase):
    url = reverse("accounts:login")

    def setUp(self):
        self.user = make_user()

    def test_page_renders(self):
        response = self.client.get(self.url)
        self.assertContains(response, "Email address")

    def test_sign_in_ignores_email_case(self):
        response = self.client.post(self.url, {"username": " ALICE@Example.com", "password": PASSWORD})
        self.assertRedirects(response, reverse("accounts:profile"))
        self.assertEqual(int(self.client.session[SESSION_KEY]), self.user.pk)
        self.assertIn("auth.login", actions())

    def test_wrong_password_and_unknown_email_give_same_message(self):
        wrong = self.client.post(self.url, {"username": "alice@example.com", "password": "not-the-password"})
        unknown = self.client.post(
            self.url, {"username": "nobody@example.com", "password": "not-the-password"}
        )
        message = "The email address or password is incorrect."
        self.assertContains(wrong, message)
        self.assertContains(unknown, message)
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_suspended_user_cannot_sign_in_and_gets_generic_message(self):
        self.user.is_active = False
        self.user.save()
        response = self.client.post(self.url, {"username": "alice@example.com", "password": PASSWORD})
        self.assertContains(response, "The email address or password is incorrect.")
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_external_next_url_is_ignored(self):
        response = self.client.post(
            self.url + "?next=https://evil.example/steal",
            {"username": "alice@example.com", "password": PASSWORD},
        )
        self.assertRedirects(response, reverse("accounts:profile"))

    def test_unsafe_next_destinations_are_rejected(self):
        unsafe = [
            "https://evil.example/steal",
            "http://evil.example/",
            "//evil.example/",
            "///evil.example/",
            "https:evil.example",
            "javascript:alert(1)",
            "\\\\evil.example",
            "http://testserver@evil.example/",
        ]
        for destination in unsafe:
            for in_query in (True, False):
                with self.subTest(destination=destination, in_query=in_query):
                    self.client.logout()
                    data = {"username": "alice@example.com", "password": PASSWORD}
                    if in_query:
                        response = self.client.post(self.url, data, query_params={"next": destination})
                    else:
                        response = self.client.post(self.url, {**data, "next": destination})
                    self.assertEqual(response.status_code, 302)
                    self.assertEqual(response["Location"], reverse("accounts:profile"))

    def test_safe_requested_destination_takes_priority(self):
        destination = reverse("accounts:password_change")
        response = self.client.post(
            self.url,
            {"username": "alice@example.com", "password": PASSWORD},
            query_params={"next": destination},
        )
        self.assertRedirects(response, destination)
        self.client.logout()
        response = self.client.post(
            self.url, {"username": "alice@example.com", "password": PASSWORD, "next": destination}
        )
        self.assertRedirects(response, destination)

    def test_protected_page_returns_user_there_after_sign_in(self):
        destination = reverse("accounts:password_change")
        login_page = self.client.get(destination)
        self.assertRedirects(login_page, f"{self.url}?next={destination}", fetch_redirect_response=False)
        response = self.client.post(
            login_page["Location"], {"username": "alice@example.com", "password": PASSWORD}
        )
        self.assertRedirects(response, destination)

    def test_signed_in_user_is_redirected_away_from_sign_in(self):
        self.client.force_login(self.user)
        self.assertRedirects(self.client.get(self.url), reverse("accounts:profile"))

    def test_session_key_changes_on_sign_in(self):
        self.client.get(self.url)
        self.client.cookies.load({"sessionid": "fixation-attempt"})
        self.client.post(self.url, {"username": "alice@example.com", "password": PASSWORD})
        self.assertNotEqual(self.client.session.session_key, "fixation-attempt")


class SignOutTests(TestCase):
    url = reverse("accounts:logout")

    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)

    def test_get_is_refused(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.assertIn(SESSION_KEY, self.client.session)

    def test_post_signs_out(self):
        response = self.client.post(self.url)
        self.assertRedirects(response, reverse("core:home"))
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertIn("auth.logout", actions())

    def test_post_without_csrf_token_is_refused(self):
        from django.test import Client

        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        self.assertEqual(client.post(self.url).status_code, 403)


class ProfileTests(TestCase):
    url = reverse("accounts:profile")

    def setUp(self):
        self.user = make_user()

    def test_requires_sign_in(self):
        response = self.client.get(self.url)
        self.assertRedirects(response, f"{reverse('accounts:login')}?next={self.url}")

    def test_shows_own_details(self):
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        self.assertContains(response, "alice@example.com")

    def test_update_display_name_and_bio(self):
        self.client.force_login(self.user)
        response = self.client.post(self.url, {"display_name": " Alice B ", "bio": "Web security"})
        self.assertRedirects(response, self.url)
        self.user.refresh_from_db()
        self.assertEqual((self.user.display_name, self.user.bio), ("Alice B", "Web security"))
        self.assertIn("account.profile_updated", actions())

    def test_email_and_roles_cannot_be_changed(self):
        self.client.force_login(self.user)
        self.client.post(
            self.url,
            {
                "display_name": "Alice",
                "bio": "",
                "email": "mallory@example.com",
                "is_staff": "on",
                "is_superuser": "on",
                "is_active": "",
            },
        )
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "alice@example.com")
        self.assertFalse(self.user.is_staff)
        self.assertFalse(self.user.is_superuser)
        self.assertTrue(self.user.is_active)

    def test_only_own_profile_is_changed(self):
        other = make_user(email="bob@example.com", display_name="Bob")
        self.client.force_login(self.user)
        self.client.post(self.url + f"?pk={other.pk}", {"display_name": "Changed", "bio": ""})
        other.refresh_from_db()
        self.assertEqual(other.display_name, "Bob")

    def test_blank_display_name_rejected(self):
        self.client.force_login(self.user)
        response = self.client.post(self.url, {"display_name": "  ", "bio": ""})
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.display_name, "Alice")


class PasswordChangeTests(TestCase):
    url = reverse("accounts:password_change")

    def setUp(self):
        self.user = make_user()

    def test_requires_sign_in(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_wrong_current_password_rejected(self):
        self.client.force_login(self.user)
        response = self.client.post(
            self.url,
            {
                "old_password": "wrong-password-here",
                "new_password1": NEW_PASSWORD,
                "new_password2": NEW_PASSWORD,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))

    def test_change_keeps_session_and_new_password_works(self):
        self.client.force_login(self.user)
        response = self.client.post(
            self.url,
            {"old_password": PASSWORD, "new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD},
        )
        self.assertRedirects(response, reverse("accounts:profile"))
        self.assertEqual(self.client.get(reverse("accounts:profile")).status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW_PASSWORD))
        self.assertIn("auth.password_changed", actions())

    def test_weak_new_password_rejected(self):
        self.client.force_login(self.user)
        response = self.client.post(
            self.url, {"old_password": PASSWORD, "new_password1": "short", "new_password2": "short"}
        )
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))


class NavigationTests(TestCase):
    def test_visitor_sees_sign_in_and_register(self):
        response = self.client.get(reverse("core:home"))
        self.assertContains(response, reverse("accounts:login"))
        self.assertContains(response, reverse("accounts:register"))
        self.assertNotContains(response, reverse("accounts:logout"))

    def test_signed_in_user_sees_profile_and_sign_out(self):
        self.client.force_login(make_user())
        response = self.client.get(reverse("core:home"))
        self.assertContains(response, reverse("accounts:profile"))
        self.assertContains(response, f'action="{reverse("accounts:logout")}"')
        self.assertContains(response, "Alice")
        self.assertNotContains(response, f'href="{reverse("accounts:register")}"')


class NewPageSecurityHeaderTests(TestCase):
    def test_every_account_page_sends_headers_and_nonce(self):
        user = make_user()
        pages = [
            (reverse("accounts:register"), False),
            (reverse("accounts:login"), False),
            (reverse("accounts:profile"), True),
            (reverse("accounts:password_change"), True),
        ]
        for url, needs_login in pages:
            with self.subTest(url=url):
                self.client.logout()
                if needs_login:
                    self.client.force_login(user)
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response["X-Frame-Options"], "DENY")
                self.assertEqual(response["X-Content-Type-Options"], "nosniff")
                policy = response["Content-Security-Policy"]  # enforced since G5
                self.assertIn("'nonce-", policy)
                self.assertNotIn("Content-Security-Policy-Report-Only", response)
                self.assertContains(response, 'name="csrfmiddlewaretoken"')


class FirstAdministratorTests(TestCase):
    def test_createsuperuser_non_interactive(self):
        from unittest import mock

        from django.core.management import call_command

        with mock.patch.dict("os.environ", {"DJANGO_SUPERUSER_PASSWORD": PASSWORD}):
            call_command(
                "createsuperuser",
                interactive=False,
                email="Admin@Example.com",
                display_name="Platform Admin",
                verbosity=0,
            )
        admin = User.objects.get()
        self.assertEqual(admin.email, "admin@example.com")
        self.assertTrue(admin.is_staff)
        self.assertTrue(admin.is_superuser)
        self.assertTrue(admin.check_password(PASSWORD))
        self.assert_single_admin_event(admin)

    def test_createsuperuser_interactive_is_audited(self):
        """The prompt-driven path an administrator uses at setup."""
        from unittest import mock

        from django.core.management import call_command

        class TTY:
            def isatty(self):
                return True

        answers = iter(["Root@Example.com", "Root Admin"])
        with (
            mock.patch("builtins.input", lambda prompt="": next(answers)),
            mock.patch("getpass.getpass", return_value=PASSWORD),
        ):
            call_command(
                "createsuperuser", interactive=True, stdin=TTY(), stdout=StringIO(), stderr=StringIO()
            )
        admin = User.objects.get()
        self.assertEqual(admin.email, "root@example.com")
        self.assertTrue(admin.is_superuser)
        self.assert_single_admin_event(admin)

    def test_built_in_command_is_used(self):
        from django.core.management import get_commands

        self.assertEqual(get_commands()["createsuperuser"], "django.contrib.auth")

    def test_no_public_admin_registration_page(self):
        from django.urls import Resolver404, resolve

        for path in ("/accounts/register/admin/", "/admin/register/", "/accounts/admin/"):
            with self.assertRaises(Resolver404):
                resolve(path)

    def test_ordinary_accounts_do_not_create_admin_event(self):
        make_user()
        self.client.post(
            reverse("accounts:register"),
            {"display_name": "Bob", "email": "bob@example.com", "password1": PASSWORD, "password2": PASSWORD},
        )
        self.assertEqual(User.objects.count(), 2)
        self.assertFalse(AuditLog.objects.filter(action="account.admin_created").exists())

    def test_saving_existing_admin_does_not_repeat_event(self):
        admin = User.objects.create_superuser(email="a@example.com", password=PASSWORD, display_name="A")
        admin.bio = "Platform administrator"
        admin.save()
        self.assertEqual(AuditLog.objects.filter(action="account.admin_created").count(), 1)

    def assert_single_admin_event(self, admin):
        entry = AuditLog.objects.get(action="account.admin_created")
        self.assertEqual(entry.target_type, "accounts.user")
        self.assertEqual(entry.target_id, str(admin.pk))
        self.assertIsNone(entry.actor)
        self.assertEqual(entry.summary, "Administrator account created")
        self.assertNotIn(PASSWORD, entry.summary)
