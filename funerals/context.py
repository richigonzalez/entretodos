"""Template context shared by the staff panel."""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.http import HttpRequest


def staff_context(request: HttpRequest) -> dict[str, Any]:
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {}
    membership = getattr(user, "membership", None)
    if membership is None:
        return {}
    return {"membership": membership, "home": membership.home}


def environment(request: HttpRequest) -> dict[str, Any]:
    """Which copy this is, so pages can say when charges are simulated."""
    return {"pey_live": settings.PEY_LIVE, "env_label": settings.ENV_LABEL}
