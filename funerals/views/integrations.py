"""Machine endpoints: pey webhooks and the scheduled reconciliation."""

from __future__ import annotations

import hmac
import logging
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from pey.client import PeyError, PeyUnavailable
from pey.webhooks import InvalidSignature, parse, verify

from .. import services
from ..models import FuneralHome, FuneralService, PaymentRequest, WebhookEvent

log = logging.getLogger(__name__)

MAX_BODY_BYTES = 256 * 1024


@csrf_exempt
@require_POST
def pey_webhook(request: HttpRequest, webhook_token: str) -> HttpResponse:
    """One URL per funeral home. Signature first, then idempotency by webhook-id, then apply."""
    home = FuneralHome.objects.filter(webhook_token=webhook_token).first()
    if home is None:
        return JsonResponse({"error": "unknown endpoint"}, status=404)
    if len(request.body) > MAX_BODY_BYTES:
        return JsonResponse({"error": "payload too large"}, status=413)
    try:
        payload = verify(home.pey_webhook_secret, dict(request.headers), request.body)
    except InvalidSignature:
        log.warning("Invalid webhook signature", extra={"home": home.pk})
        return JsonResponse({"error": "invalid signature"}, status=401)

    webhook_id = request.headers.get("webhook-id", "")
    try:
        event, created = WebhookEvent.objects.get_or_create(
            webhook_id=f"{home.pk}:{webhook_id}"[:191],
            defaults={"home": home, "event_type": str(payload.get("type", ""))[:64], "payload": payload},
        )
    except IntegrityError:
        return JsonResponse({"ok": True, "duplicate": True})
    if not created and event.status == "processed":
        return JsonResponse({"ok": True, "duplicate": True})

    FuneralHome.objects.filter(pk=home.pk).update(last_webhook_at=timezone.now())
    try:
        applied = sum(1 for e in parse(payload) if services.record_payment(home, e) is not None)
    except Exception as exc:  # pey retries non-2xx responses, so surface the failure
        log.exception("Webhook processing failed", extra={"home": home.pk, "webhook": webhook_id})
        event.status, event.error = "failed", str(exc)[:2000]
        event.save(update_fields=["status", "error"])
        return JsonResponse({"error": "processing failed"}, status=500)
    event.status, event.processed_at = "processed", timezone.now()
    event.save(update_fields=["status", "processed_at"])
    return JsonResponse({"ok": True, "applied": applied})


def _authorized_cron(request: HttpRequest) -> bool:
    secret = settings.CRON_SECRET
    header = request.headers.get("Authorization", "")
    return bool(secret) and hmac.compare_digest(header, f"Bearer {secret}")


@require_GET
def cron_reconcile(request: HttpRequest) -> HttpResponse:
    """Daily safety net (Vercel Cron): imports missed payments and expires stale requests."""
    if not _authorized_cron(request):
        return JsonResponse({"error": "unauthorized"}, status=401)
    since = timezone.now() - timedelta(days=3)
    report: dict[str, dict] = {}
    for home in FuneralHome.objects.exclude(pey_api_key_enc=""):
        try:
            report[str(home.pk)] = services.reconcile(home, since=since, max_pages=5)
        except (PeyError, PeyUnavailable, services.NotAllowed) as exc:
            report[str(home.pk)] = {"error": str(exc)[:200]}
    open_services = FuneralService.objects.filter(
        status__in=[FuneralService.DRAFT, FuneralService.COLLECTING, FuneralService.CONFIRMED],
        requests__status=PaymentRequest.PENDING,
    ).distinct()
    for service in open_services[:200]:
        services.refresh_service(service)
    return JsonResponse({"ok": True, "homes": report})
