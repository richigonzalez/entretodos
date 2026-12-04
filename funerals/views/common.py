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
from ..models import FuneralHome, FuneralService

REFRESH_EVERY_SECONDS = 15
DEMO_CLOCK_CHECK_SECONDS = 60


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


def keep_demo_current(home: FuneralHome) -> bool:
    """Brings the demo's fictional dates up to now. True when they moved."""
    if home.demo_clock_at is None or not cache.add(f"demo-clock:{home.pk}", 1, DEMO_CLOCK_CHECK_SECONDS):
        return False
    return services.advance_demo_clock(home) is not None


def current_jury_service(service: FuneralService) -> FuneralService:
    """The jury's links always lead to an open round: a fully paid one is renewed on the next visit."""
    renewed = services.renew_jury_round(service) if service.payments_only else None
    return renewed or service


def maybe_refresh(service: FuneralService) -> None:
    """Throttled lazy maintenance (resync + expiry); serverless has no background worker."""
    if keep_demo_current(service.home):
        service.refresh_from_db()
    if service.is_open and cache.add(f"refresh:{service.pk}", 1, REFRESH_EVERY_SECONDS):
        services.refresh_service(service)


def push_budget_spent(request: HttpRequest) -> bool:
    """Counts one CoDi request from this address; True once it went over the hourly limit."""
    key = f"push-ip:{client_ip(request)}"
    if cache.add(key, 1, settings.PUSH_WINDOW_SECONDS):
        return False
    try:
        return cache.incr(key) > settings.PUSHES_PER_HOUR_PER_IP
    except ValueError:  # expired between add() and incr()
        cache.add(key, 1, settings.PUSH_WINDOW_SECONDS)
        return False


def guest_budget_spent(request: HttpRequest) -> bool:
    """Counts one new cooperation from someone outside the family; True once this address went over the hourly limit."""
    key = f"guest-ip:{client_ip(request)}"
    if cache.add(key, 1, 60 * 60):
        return False
    try:
        return cache.incr(key) > settings.GUESTS_PER_HOUR_PER_IP
    except ValueError:  # expired between add() and incr()
        cache.add(key, 1, 60 * 60)
        return False


def is_htmx(request: HttpRequest) -> bool:
    return request.headers.get("HX-Request") == "true"


def client_ip(request: HttpRequest) -> str:
    """The visitor's address. On Vercel, X-Real-IP is set by the edge and cannot be forged by the client."""
    if settings.ON_VERCEL:
        return request.headers.get("X-Real-IP", "") or request.META.get("REMOTE_ADDR", "")
    return request.META.get("REMOTE_ADDR", "")
