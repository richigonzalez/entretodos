"""Helpers shared by the views."""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import Any

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect

from .. import services
from ..models import FuneralService

REFRESH_EVERY_SECONDS = 15


def staff_required(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    """Logged-in member of a funeral home. Sets request.home and request.actor."""

    @wraps(view)
    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        membership = getattr(request.user, "membership", None)
        if membership is None:
            return redirect("signup")
        request.home = membership.home  # type: ignore[attr-defined]
        request.actor = request.user.get_full_name() or request.user.get_username()  # type: ignore[attr-defined]
        return view(request, *args, **kwargs)

    return login_required(wrapper)


def maybe_refresh(service: FuneralService) -> None:
    """Throttled lazy maintenance (resync + expiry); serverless has no background worker."""
    if service.is_open and cache.add(f"refresh:{service.pk}", 1, REFRESH_EVERY_SECONDS):
        services.refresh_service(service)


def is_htmx(request: HttpRequest) -> bool:
    return request.headers.get("HX-Request") == "true"


def client_ip(request: HttpRequest) -> str:
    """The visitor's address. On Vercel, X-Real-IP is set by the edge and cannot be forged by the client."""
    if settings.ON_VERCEL:
        return request.headers.get("X-Real-IP", "") or request.META.get("REMOTE_ADDR", "")
    return request.META.get("REMOTE_ADDR", "")
