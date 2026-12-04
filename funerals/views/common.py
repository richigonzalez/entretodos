"""Helpers shared by the views."""

from __future__ import annotations

import hashlib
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


def _spend(key: str, limit: int, window: int) -> bool:
    """Counts one use of a limited resource; True once the count went over the limit."""
    if cache.add(key, 1, window):
        return limit < 1
    try:
        return cache.incr(key) > limit
    except ValueError:  # expired between add() and incr()
        cache.add(key, 1, window)
        return False


def push_budget_spent(request: HttpRequest, *, service: FuneralService | None = None) -> bool:
    """Counts one CoDi request from this address; True once it went over the hourly limit.

    Requests from people outside the family are counted per service and with a higher limit:
    at a wake, many guests share the chapel's wifi or the same mobile carrier address.
    """
    if service is not None:
        key, limit = f"push-ip:{service.pk}:{client_ip(request)}", settings.GUEST_PUSHES_PER_HOUR_PER_IP
    else:
        key, limit = f"push-ip:{client_ip(request)}", settings.PUSHES_PER_HOUR_PER_IP
    return _spend(key, limit, settings.PUSH_WINDOW_SECONDS)


def guest_budget_spent(request: HttpRequest, service: FuneralService) -> bool:
    """Counts one new person outside the family; per address and per service, so nobody can flood it."""
    by_address = _spend(f"guest-ip:{service.pk}:{client_ip(request)}", settings.GUESTS_PER_HOUR_PER_IP, 60 * 60)
    by_service = _spend(f"guest-service:{service.pk}", settings.GUESTS_PER_HOUR_PER_SERVICE, 60 * 60)
    return by_address or by_service


def _phone_key(service: FuneralService, phone: str) -> str:
    digest = hashlib.sha256(f"{settings.SECRET_KEY}:{phone}".encode()).hexdigest()[:32]
    return f"guest-phone:{service.home_id}:{digest}"


def phone_pushes_exhausted(service: FuneralService, phone: str) -> bool:
    """A cooperation link can be opened by anyone: cap how many charges one phone receives per day."""
    return cache.get(_phone_key(service, phone), 0) >= settings.GUEST_PUSHES_PER_PHONE_PER_DAY


def record_phone_push(service: FuneralService, phone: str) -> None:
    _spend(_phone_key(service, phone), settings.GUEST_PUSHES_PER_PHONE_PER_DAY, 24 * 60 * 60)


def is_htmx(request: HttpRequest) -> bool:
    return request.headers.get("HX-Request") == "true"


def client_ip(request: HttpRequest) -> str:
    """The visitor's address. On Vercel, X-Real-IP is set by the edge and cannot be forged by the client."""
    if settings.ON_VERCEL:
        return request.headers.get("X-Real-IP", "") or request.META.get("REMOTE_ADDR", "")
    return request.META.get("REMOTE_ADDR", "")
