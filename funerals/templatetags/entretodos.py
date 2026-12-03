"""Template filters for money and progress widths."""

from __future__ import annotations

from django import template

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
