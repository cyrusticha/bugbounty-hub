"""Reward amounts are stored as whole numbers of hundredths (decision D6, option A).

One scale for every currency: 1,500.00 USD is stored as 150000, and 1,500 XAF
is also stored as 150000. XAF has no subunit, so its stored values must be
multiples of 100. Floats are never accepted: they cannot represent most
decimal amounts exactly.
"""

from decimal import Decimal, Inexact, localcontext

from django.core.exceptions import ValidationError

MINOR_PER_UNIT = 100
MAX_MINOR = 999_999_999_999  # 9,999,999,999.99
MAX_AMOUNT = Decimal(MAX_MINOR) / MINOR_PER_UNIT
WHOLE_UNIT_CURRENCIES = frozenset({"XAF"})

XAF_WHOLE = "XAF amounts must be whole numbers."
TOO_PRECISE = "Use at most two decimal places."
OUT_OF_RANGE = "Amounts must be between 0 and 9,999,999,999.99."


def to_minor(amount, currency):
    """Convert a Decimal or int amount to stored hundredths, validating it.

    Nothing is ever rounded: the range is checked with exact comparisons, then
    the conversion runs in a context where any lost digit raises an error.
    """
    if isinstance(amount, bool) or not isinstance(amount, (Decimal, int)):
        raise TypeError("Amounts must be Decimal or int, never float or text.")
    amount = Decimal(amount)
    if not amount.is_finite() or not 0 <= amount <= MAX_AMOUNT:
        raise ValidationError(OUT_OF_RANGE)
    with localcontext() as context:
        context.traps[Inexact] = True
        try:
            scaled = amount * MINOR_PER_UNIT
        except Inexact as error:
            raise ValidationError(TOO_PRECISE) from error
    if scaled != scaled.to_integral_value():
        raise ValidationError(TOO_PRECISE)
    if currency in WHOLE_UNIT_CURRENCIES and amount != amount.to_integral_value():
        raise ValidationError(XAF_WHOLE)
    return int(scaled)


def check_minor(value, currency):
    """Validate an already-stored whole number of hundredths."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("Stored amounts must be int.")
    if not 0 <= value <= MAX_MINOR:
        raise ValidationError(OUT_OF_RANGE)
    if currency in WHOLE_UNIT_CURRENCIES and value % MINOR_PER_UNIT:
        raise ValidationError(XAF_WHOLE)
    return value


def from_minor(value, currency):
    """Stored hundredths back to a Decimal amount for forms and display."""
    amount = Decimal(value) / MINOR_PER_UNIT
    places = Decimal("1") if currency in WHOLE_UNIT_CURRENCIES else Decimal("0.01")
    return amount.quantize(places)


def format_money(value, currency):
    """1,500 XAF or 1,500.00 USD."""
    amount = from_minor(value, currency)
    pattern = ",.0f" if currency in WHOLE_UNIT_CURRENCIES else ",.2f"
    return f"{format(amount, pattern)} {currency}"
