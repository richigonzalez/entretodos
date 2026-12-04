"""Template filters for money and progress widths."""

from __future__ import annotations

from django import template
from django.utils import timezone
from django.utils.formats import date_format

from .. import domain

register = template.Library()


@register.filter
def mxn(cents: int | None) -> str:
    """Integer cents → "$1,234.50"."""
    return domain.format_mxn(int(cents or 0))


@register.filter
def mxn_short(cents: int | None) -> str:
    """Drops ".00" for whole pesos: "$24,000"."""
    text = domain.format_mxn(int(cents or 0))
    return text[:-3] if text.endswith(".00") else text


@register.filter
def pct_of(part: int | None, whole: int | None) -> int:
    """Whole-number percentage clamped to 0–100, used for width classes (CSP forbids inline styles)."""
    part, whole = int(part or 0), int(whole or 0)
    if whole <= 0:
        return 0
    return max(0, min(100, part * 100 // whole))


@register.simple_tag
def first_name(name: str) -> str:
    return (name or "").split()[0] if name else ""


@register.filter
def phone(value: str | None) -> str:
    """10-digit Mexican number → "55 1234 5678"; anything else is returned unchanged."""
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    if len(digits) != 10:
        return value or ""
    split = 2 if digits[:2] in {"55", "33", "81"} else 3
    return f"{digits[:split]} {digits[split:6]} {digits[6:]}"


@register.filter
def when(value) -> str:
    """ "a las 18:30 h" for today, "el 9 de diciembre a las 18:30 h" otherwise (local time)."""
    if not value:
        return ""
    local = timezone.localtime(value)
    hour = local.strftime("%H:%M")
    if local.date() == timezone.localdate():
        return f"a las {hour}\u00a0h"  # the "h" never wraps alone onto the next line
    return f"el {date_format(local, 'j \\d\\e F').lower()} a las {hour}\u00a0h"
