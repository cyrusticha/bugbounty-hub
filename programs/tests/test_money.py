"""Decision D6: amounts as whole hundredths, XAF whole units."""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.template import Context, Template
from django.test import SimpleTestCase

from programs.money import MAX_MINOR, check_minor, format_money, from_minor, to_minor


class ToMinorTests(SimpleTestCase):
    def test_usd_and_eur_keep_cents(self):
        for currency in ("USD", "EUR"):
            with self.subTest(currency=currency):
                self.assertEqual(to_minor(Decimal("10.50"), currency), 1050)
                self.assertEqual(to_minor(Decimal("0.07"), currency), 7)
                self.assertEqual(to_minor(Decimal("0.01"), currency), 1)
                self.assertEqual(to_minor(1500, currency), 150000)

    def test_xaf_whole_units(self):
        self.assertEqual(to_minor(Decimal("1500"), "XAF"), 150000)
        self.assertEqual(to_minor(Decimal("1500.00"), "XAF"), 150000)
        for bad in ("10.50", "0.01", "999.99"):
            with (
                self.subTest(amount=bad),
                self.assertRaisesMessage(ValidationError, "XAF amounts must be whole"),
            ):
                to_minor(Decimal(bad), "XAF")

    def test_more_than_two_decimals_refused(self):
        with self.assertRaisesMessage(ValidationError, "at most two decimal places"):
            to_minor(Decimal("1.005"), "USD")

    def test_range(self):
        self.assertEqual(to_minor(Decimal("9999999999.99"), "USD"), MAX_MINOR)
        self.assertEqual(to_minor(Decimal("0"), "USD"), 0)
        for bad in ("10000000000.00", "-0.01", "NaN", "Infinity", "-Infinity", "1E+999999999"):
            with self.subTest(amount=bad), self.assertRaisesMessage(ValidationError, "between 0 and"):
                to_minor(Decimal(bad), "USD")

    def test_tiny_or_long_fractions_never_rounded(self):
        for bad in (
            "1E-999999999",
            "0.001",
            "9999999999.989999999999999999999999999",
            "0.00000000000000000000000000001",
        ):
            with self.subTest(amount=bad), self.assertRaisesMessage(ValidationError, "decimal places"):
                to_minor(Decimal(bad), "USD")
        self.assertEqual(to_minor(Decimal("1.000000"), "USD"), 100)  # trailing zeros are exact

    def test_floats_and_text_refused(self):
        for bad in (10.5, "10.50", True, None):
            with self.subTest(value=bad), self.assertRaises(TypeError):
                to_minor(bad, "USD")


class CheckAndFormatTests(SimpleTestCase):
    def test_check_minor(self):
        self.assertEqual(check_minor(1050, "USD"), 1050)
        self.assertEqual(check_minor(150000, "XAF"), 150000)
        with self.assertRaises(ValidationError):
            check_minor(1050, "XAF")
        with self.assertRaises(ValidationError):
            check_minor(MAX_MINOR + 1, "USD")
        with self.assertRaises(ValidationError):
            check_minor(-1, "USD")
        for bad in (10.5, "100", False):
            with self.subTest(value=bad), self.assertRaises(TypeError):
                check_minor(bad, "USD")

    def test_round_trip_and_display(self):
        self.assertEqual(from_minor(1050, "USD"), Decimal("10.50"))
        self.assertEqual(from_minor(150000, "XAF"), Decimal("1500"))
        self.assertEqual(format_money(150000, "USD"), "1,500.00 USD")
        self.assertEqual(format_money(1050, "EUR"), "10.50 EUR")
        self.assertEqual(format_money(150000, "XAF"), "1,500 XAF")
        self.assertEqual(format_money(MAX_MINOR, "USD"), "9,999,999,999.99 USD")

    def test_template_filter(self):
        html = Template("{% load money %}{{ value|money:currency }}").render(
            Context({"value": 1050, "currency": "USD"})
        )
        self.assertEqual(html, "10.50 USD")
