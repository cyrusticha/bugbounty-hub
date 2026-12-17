from django import template

from programs.money import format_money

register = template.Library()


@register.filter
def money(value, currency):
    """{{ tier.min_amount_minor|money:tier.currency }} -> "1,500.00 USD"."""
    return format_money(value, currency)
