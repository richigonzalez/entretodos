"""Sign-in with a lockout after repeated failures (Django has none built in)."""

from __future__ import annotations

import hashlib

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.views import LoginView
from django.core.cache import cache
from django.http import HttpRequest, HttpResponse

from .common import client_ip

LOCKED_MESSAGE = "Demasiados intentos fallidos. Espera 15 minutos antes de volver a intentar."


def _account_key(username: str) -> str:
    return "login-fail:user:" + hashlib.sha256(username.strip().lower().encode()).hexdigest()


def _ip_key(request: HttpRequest) -> str:
    return "login-fail:ip:" + client_ip(request)


def _shared_demo_account(username: str) -> bool:
    """The jury shares one demo login: a stranger's typos must not lock every judge out.

    Its per-IP limit still applies, and nothing else is in that account that a guess could reach.
    """
    return get_user_model().objects.filter(username__iexact=username.strip(), membership__home__connection_locked=True).exists()


def _failures(key: str) -> int:
    return int(cache.get(key, 0))


def _bump(key: str) -> None:
    # Counts restart LOGIN_LOCK_SECONDS after the first failure, so a lockout always ends.
    if not cache.add(key, 1, settings.LOGIN_LOCK_SECONDS):
        try:
            cache.incr(key)
        except ValueError:  # expired between add() and incr()
            cache.add(key, 1, settings.LOGIN_LOCK_SECONDS)


class ThrottledLoginView(LoginView):
    redirect_authenticated_user = True

    def _locked(self) -> bool:
        username = self.request.POST.get("username", "")
        if _failures(_ip_key(self.request)) >= settings.LOGIN_MAX_FAILURES_PER_IP:
            return True
        return _failures(_account_key(username)) >= settings.LOGIN_MAX_FAILURES and not _shared_demo_account(username)

    def post(self, request: HttpRequest, *args, **kwargs) -> HttpResponse:
        if self._locked():
            # Do not check the password at all while locked: no oracle for guessing.
            form = self.get_form_class()(request)
            return self.render_to_response(self.get_context_data(form=form, locked_message=LOCKED_MESSAGE), status=429)
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        _bump(_account_key(self.request.POST.get("username", "")))
        _bump(_ip_key(self.request))
        return super().form_invalid(form)

    def form_valid(self, form):
        cache.delete(_account_key(self.request.POST.get("username", "")))
        return super().form_valid(form)
