import smtplib
from datetime import timedelta

import pytest
from django.core import mail
from django.core.mail import EmailMessage
from django.utils import timezone

from conftest import FakePey, make_staff
from funerals import services
from funerals.models import Activity, Contributor, FuneralService, Payment, PaymentRequest
from pey.webhooks import PaymentEvent

pytestmark = pytest.mark.django_db


def event_for(req: PaymentRequest, cents: int, txn: str = "txn_1", with_metadata: bool = True, ref: str = "") -> PaymentEvent:
    return PaymentEvent(
        transaction_id=txn,
        source="qr",
        base_cents=cents,
        fee_cents=0,
        gross_cents=cents,
        method="CODI",
        date_paid=1796250000,
        pey_ref=ref,
        tracking_key="0192191042",
        num_ref=req.num_ref,
        payer_clabe="012180000000000019",
        payer_bank="40012",
        metadata={"et_request": str(req.pk)} if with_metadata else {},
    )


def by_name(service: FuneralService, name: str) -> Contributor:
    return service.contributors.get(name=name)


# ---------------------------------------------------------------- creation & shares


def test_create_service_splits_total_and_sets_deposit(service):
    shares = sorted(service.contributors.values_list("share_cents", flat=True))
    assert service.total_cents == 3_000_000
    assert service.deposit_required_cents == 900_000
    assert sum(shares) == 3_000_000
    assert shares == [1_000_000, 1_000_000, 1_000_000]
    assert service.status == FuneralService.DRAFT
    assert service.folio.startswith("FS-")
    assert service.coordinator().name == "Laura Treviño"
    assert service.coordinator().phone == "5500000001"
    assert service.line_items.count() == 1
    assert Activity.objects.filter(service=service, action="created").exists()


def test_leftover_cents_go_to_coordinator(make_service):
    service = make_service(total_cents=1_000_000)  # $10,000 / 3
    assert by_name(service, "Laura Treviño").share_cents == 333_334
    assert by_name(service, "Jorge Treviño").share_cents == 333_333


def test_folios_are_sequential_and_unique(make_service):
    first, second = make_service(), make_service()
    assert first.folio != second.folio
    assert first.folio[-3:] == "001"
    assert second.folio[-3:] == "002"


def test_create_service_requires_positive_total(home, staff_user):
    with pytest.raises(services.NotAllowed):
        services.create_service(
            home,
            staff_user,
            services.NewService("X", "otro", [("Nada", 0)], 30, None, ("Ana", "", ""), []),
        )


def test_adding_contributor_keeps_paid_shares_locked(service, staff_user):
    jorge = by_name(service, "Jorge Treviño")
    services.record_manual_payment(service, jorge, jorge.share_cents, "cash", "", staff_user)
    services.add_contributor(service, "Andrés Treviño", "nieto")
    jorge.refresh_from_db()
    assert jorge.share_cents == 1_000_000
    others = [c.share_cents for c in service.contributors.exclude(pk=jorge.pk)]
    assert sum(others) == 2_000_000
    assert len(others) == 3


def test_excused_member_redistributes(service):
    marta = by_name(service, "Marta Garza")
    services.set_excused(marta, True, "Andrea")
    marta.refresh_from_db()
    assert marta.share_cents == 0
    assert by_name(service, "Jorge Treviño").share_cents == 1_500_000
    services.set_excused(marta, False, "Andrea")
    assert by_name(service, "Jorge Treviño").share_cents == 1_000_000


def test_custom_shares_coordinator_absorbs_difference(service):
    jorge, marta = by_name(service, "Jorge Treviño"), by_name(service, "Marta Garza")
    services.set_custom_shares(service, {jorge.pk: 500_000, marta.pk: 200_000}, "Andrea")
    assert by_name(service, "Jorge Treviño").share_cents == 500_000
    assert by_name(service, "Marta Garza").share_cents == 200_000
    assert by_name(service, "Laura Treviño").share_cents == 2_300_000


# ---------------------------------------------------------------- push requests


def test_push_sends_pending_amount_to_phone(service, pey: FakePey):
    jorge = by_name(service, "Jorge Treviño")
    req = services.request_push(jorge, "Andrea")

    (body,) = pey.calls_to("POST", "/codi/pn")
    assert body["phoneNumber"] == "5500000002"
    assert body["amount"] == 10_000.0
    assert body["expiration"] == 1800
    assert len(body["concept"]) <= 40
    assert "Rosa" not in body["concept"]  # the deceased's name never reaches bank statements
    assert body["metadata"] == {
        "et_home": str(service.home_id),
        "et_service": str(service.pk),
        "et_contributor": str(jorge.pk),
        "et_request": str(req.pk),
    }
    assert body["numRef"] == req.num_ref
    req.refresh_from_db()
    assert req.pey_transaction_id == "txn_pn_1"
    assert req.is_live
    service.refresh_from_db()
    assert service.status == FuneralService.COLLECTING


def test_push_with_new_phone_updates_contributor(service, pey):
    marta = by_name(service, "Marta Garza")
    services.request_push(marta, "aportante", phone="+52 1 55 0000 0003")
    marta.refresh_from_db()
    assert marta.phone == "5500000003"
    assert marta.phone_last4 == "0003"
    assert pey.calls_to("POST", "/codi/pn")[0]["phoneNumber"] == "5500000003"


def test_push_requires_phone(service, pey):
    with pytest.raises(services.NotAllowed, match="celular"):
        services.request_push(by_name(service, "Marta Garza"), "Andrea")
    with pytest.raises(services.NotAllowed, match="10 dígitos"):
        services.request_push(by_name(service, "Marta Garza"), "Andrea", phone="123")
    assert pey.calls == []


def test_push_cooldown_and_daily_limit(service, pey):
    jorge = by_name(service, "Jorge Treviño")
    services.request_push(jorge, "Andrea")
    with pytest.raises(services.NotAllowed, match="Espera"):
        services.request_push(jorge, "Andrea")

    PaymentRequest.objects.filter(contributor=jorge).update(created_at=timezone.now() - timedelta(minutes=11))
    second = services.request_push(jorge, "Andrea")
    assert PaymentRequest.objects.get(pk=second.pk - 0).status == PaymentRequest.PENDING
    assert PaymentRequest.objects.filter(contributor=jorge, status=PaymentRequest.SUPERSEDED).count() == 1

    PaymentRequest.objects.filter(contributor=jorge).update(created_at=timezone.now() - timedelta(minutes=30))
    services.request_push(jorge, "Andrea")
    PaymentRequest.objects.filter(contributor=jorge).update(created_at=timezone.now() - timedelta(minutes=45))
    with pytest.raises(services.NotAllowed, match="3 solicitudes"):
        services.request_push(jorge, "Andrea")
    assert len(pey.calls_to("POST", "/codi/pn")) == 3


def test_after_giving_anything_a_new_charge_needs_an_amount(service, pey, staff_user):
    jorge = by_name(service, "Jorge Treviño")
    services.record_manual_payment(service, jorge, 300_000, "cash", "", staff_user)
    jorge.refresh_from_db()
    assert jorge.pending_cents == 0, "whoever gave something is not suggested the rest"
    with pytest.raises(services.NotAllowed, match="cuánto"):
        services.request_push(jorge, "Andrea")
    req = services.request_push(jorge, "Andrea", amount_cents=50_000)
    assert req.amount_cents == 50_000


def test_nobody_can_pay_more_than_what_is_missing(service, pey, staff_user):
    jorge = by_name(service, "Jorge Treviño")
    services.record_manual_payment(service, by_name(service, "Laura Treviño"), 2_500_000, "transfer", "", staff_user)
    with pytest.raises(services.NotAllowed, match=r"\$5,000\.00"):
        services.request_push(jorge, "Andrea", amount_cents=600_000)
    assert services.request_push(jorge, "Andrea", amount_cents=500_000).amount_cents == 500_000
    services.record_manual_payment(service, by_name(service, "Marta Garza"), 500_000, "cash", "", staff_user)
    with pytest.raises(services.NotAllowed, match="cubierto"):
        services.request_qr(service, "aportante", contributor=jorge, amount_cents=100)


def test_push_pey_error_marks_request_failed(service, pey):
    pey.on("POST", "/codi/pn", (400, {"error": {"type": "INVALID_PARAMETER", "message": "phoneNumber"}}))
    with pytest.raises(services.PaymentServiceDown, match="CoDi activado"):
        services.request_push(by_name(service, "Jorge Treviño"), "Andrea")
    req = PaymentRequest.objects.get()
    assert req.status == PaymentRequest.FAILED
    assert "phoneNumber" in req.error_message


def test_failed_requests_do_not_count_against_limit(service, pey):
    pey.on("POST", "/codi/pn", (503, {}))
    jorge = by_name(service, "Jorge Treviño")
    for _ in range(4):
        with pytest.raises(services.PaymentServiceDown):
            services.request_push(jorge, "Andrea")


def test_requests_blocked_when_home_not_connected(service, pey):
    home = service.home
    home.pey_api_key_enc = ""
    home.save()
    service.refresh_from_db()
    with pytest.raises(services.NotAllowed, match="conecta"):
        services.request_push(by_name(service, "Jorge Treviño"), "Andrea")


def test_requests_blocked_when_service_closed(service, pey):
    services.cancel_service(service, "Andrea")
    with pytest.raises(services.NotAllowed, match="ya no recibe"):
        services.request_qr(service, "Andrea", contributor=by_name(service, "Jorge Treviño"))


# ---------------------------------------------------------------- QR & payment links


def test_qr_is_reused_while_live(service, pey):
    jorge = by_name(service, "Jorge Treviño")
    first = services.request_qr(service, "aportante", contributor=jorge)
    second = services.request_qr(service, "aportante", contributor=jorge)
    assert first.pk == second.pk
    assert len(pey.calls_to("POST", "/codi/qr")) == 1
    assert pey.calls_to("POST", "/codi/qr")[0]["expiration"] == 72 * 3600


def test_payment_link_respects_home_setting_and_is_reused(service, pey):
    jorge = by_name(service, "Jorge Treviño")
    first = services.request_link(jorge, "aportante", "https://x/ok", "https://x/back")
    again = services.request_link(jorge, "aportante", "https://x/ok", "https://x/back")
    assert first.pk == again.pk
    assert first.payment_link_url.startswith("https://pay.pey.test/")
    body = pey.calls_to("POST", "/payment-link/create")[0]
    assert body["clientReferenceId"] == str(first.pk)
    assert body["isMultiplePayments"] is False

    service.home.allow_card = False
    service.home.save()
    marta = Contributor.objects.select_related("service__home").get(pk=by_name(service, "Marta Garza").pk)
    with pytest.raises(services.NotAllowed, match="tarjeta"):
        services.request_link(marta, "aportante", "https://x/ok", "https://x/back")


# ---------------------------------------------------------------- recording payments


def test_payment_applies_to_share_and_is_idempotent(service, pey):
    jorge = by_name(service, "Jorge Treviño")
    req = services.request_qr(service, "aportante", contributor=jorge)
    event = event_for(req, 1_000_000)

    first = services.record_payment(service.home, event)
    again = services.record_payment(service.home, event)

    assert first.pk == again.pk
    assert Payment.objects.count() == 1
    assert first.applied_to_share_cents == 1_000_000
    assert first.excess_cents == 0
    assert first.receipt_number == f"{service.folio}-{first.pk}"
    assert first.payer_clabe_last4 == "0019"
    req.refresh_from_db()
    assert req.status == PaymentRequest.PAID
    jorge.refresh_from_db()
    assert jorge.pending_cents == 0


def test_deposit_confirms_and_total_settles_with_notifications(service, pey, staff_user, django_capture_on_commit_callbacks):
    laura, jorge, marta = (by_name(service, n) for n in ("Laura Treviño", "Jorge Treviño", "Marta Garza"))
    req = services.request_qr(service, "aportante", contributor=jorge)
    with django_capture_on_commit_callbacks(execute=True):
        services.record_payment(service.home, event_for(req, 1_000_000))
    service.refresh_from_db()
    assert service.status == FuneralService.CONFIRMED
    assert service.confirmed_at is not None
    assert "confirmado" in mail.outbox[-1].subject
    assert mail.outbox[-1].to == [staff_user.email]
    assert "quedó confirmado" in mail.outbox[-1].alternatives[0][0]

    with django_capture_on_commit_callbacks(execute=True):
        services.record_manual_payment(service, laura, laura.share_cents, "cash", "", staff_user)
        services.record_manual_payment(service, marta, marta.share_cents, "transfer", "SPEI 123", staff_user)
    service.refresh_from_db()
    assert service.status == FuneralService.SETTLED
    assert service.settled_at is not None
    assert "liquidado" in mail.outbox[-1].subject


def test_staff_email_waits_for_commit(service, pey, staff_user, django_capture_on_commit_callbacks):
    req = services.request_qr(service, "aportante", contributor=by_name(service, "Jorge Treviño"))
    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        services.record_payment(service.home, event_for(req, 1_000_000))
    assert mail.outbox == []
    assert len(callbacks) == 1


def test_demo_address_goes_to_demo_inbox_or_is_skipped(home, settings):
    make_staff(home, "demo@entretodos.mx")
    make_staff(home, "Asesora@Example.com ")
    settings.DEMO_INBOX = ""
    assert services.staff_recipients(home) == ["Asesora@example.com"]
    settings.DEMO_INBOX = "dueno@example.com"
    assert services.staff_recipients(home) == ["dueno@example.com", "Asesora@example.com"]


def test_mail_server_failure_is_logged_not_raised(service, pey, staff_user, django_capture_on_commit_callbacks, monkeypatch, caplog):
    def broken(*args, **kwargs):
        raise smtplib.SMTPAuthenticationError(535, b"bad key")

    monkeypatch.setattr(EmailMessage, "send", broken)
    req = services.request_qr(service, "aportante", contributor=by_name(service, "Jorge Treviño"))
    with django_capture_on_commit_callbacks(execute=True):
        payment = services.record_payment(service.home, event_for(req, 1_000_000))
    assert payment.pk is not None
    assert "Could not email staff" in caplog.text


def test_test_email_goes_to_staff_and_reports_problems(home, settings, monkeypatch):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    with pytest.raises(services.NotAllowed, match="Nadie del equipo"):
        services.send_test_email(home)
    make_staff(home, "asesora@example.com")
    assert services.send_test_email(home) == ["asesora@example.com"]
    assert mail.outbox[-1].subject.startswith("Correo de prueba")

    def broken(*args, **kwargs):
        raise smtplib.SMTPDataError(550, b"domain not verified")

    monkeypatch.setattr(EmailMessage, "send", broken)
    with pytest.raises(services.NotAllowed, match="dominio"):
        services.send_test_email(home)
    settings.EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
    with pytest.raises(services.NotAllowed, match="no está configurado"):
        services.send_test_email(home)


def test_giving_more_than_suggested_lowers_what_is_suggested_to_the_rest(service, pey):
    jorge = by_name(service, "Jorge Treviño")
    req = services.request_qr(service, "aportante", contributor=jorge, amount_cents=1_200_000)
    payment = services.record_payment(service.home, event_for(req, 1_200_000))
    assert (payment.applied_to_share_cents, payment.excess_cents) == (1_200_000, 0)
    shares = {c.name: c.share_cents for c in service.contributors.all()}
    assert shares == {"Laura Treviño": 900_000, "Jorge Treviño": 1_000_000, "Marta Garza": 900_000}
    assert "Jorge Treviño cooperó con $12,000.00." in Activity.objects.filter(action="payment").first().message


def test_money_above_the_total_is_flagged_to_return(service, pey):
    req = services.request_qr(service, "aportante", contributor=by_name(service, "Jorge Treviño"))
    payment = services.record_payment(service.home, event_for(req, 3_200_000))
    assert (payment.applied_to_share_cents, payment.excess_cents) == (3_000_000, 200_000)
    assert "rebasan el total" in Activity.objects.filter(action="payment").first().message
    service.refresh_from_db()
    assert service.status == FuneralService.SETTLED


def test_payment_matched_by_pey_reference_without_metadata(service, pey):
    req = services.request_qr(service, "aportante", contributor=by_name(service, "Jorge Treviño"))
    payment = services.record_payment(service.home, event_for(req, 500_000, with_metadata=False, ref=req.pey_qr_id))
    assert payment.request_id == req.pk


def test_unknown_payment_is_ignored(service, pey):
    req = services.request_qr(service, "aportante", contributor=by_name(service, "Jorge Treviño"))
    assert services.record_payment(service.home, event_for(req, 100, with_metadata=False, ref="qr_unknown")) is None
    assert not Payment.objects.exists()


def test_payment_from_other_tenant_request_is_ignored(service, other_home, pey):
    req = services.request_qr(service, "aportante", contributor=by_name(service, "Jorge Treviño"))
    assert services.record_payment(other_home, event_for(req, 100)) is None


def test_payment_after_cancellation_is_flagged_for_refund(service, pey):
    req = services.request_qr(service, "aportante", contributor=by_name(service, "Jorge Treviño"))
    services.cancel_service(service, "Andrea")
    req.refresh_from_db()
    assert req.status == PaymentRequest.SUPERSEDED
    services.record_payment(service.home, event_for(req, 1_000_000))
    service.refresh_from_db()
    assert service.status == FuneralService.CANCELLED
    assert Activity.objects.filter(service=service, action="refund_due").exists()


def test_manual_payment_validates_amount(service, staff_user):
    with pytest.raises(services.NotAllowed):
        services.record_manual_payment(service, None, 0, "cash", "", staff_user)
    payment = services.record_manual_payment(service, None, 5_000, "cash", "Caja", staff_user)
    assert payment.applied_to_share_cents == 5_000, "money nobody claimed still counts toward the total"
    assert payment.source == Payment.MANUAL


# ---------------------------------------------------------------- sync, expiry & reconciliation


def test_refresh_expires_stale_requests(service, pey):
    req = services.request_push(by_name(service, "Jorge Treviño"), "Andrea")
    PaymentRequest.objects.filter(pk=req.pk).update(expires_at=timezone.now() - timedelta(minutes=5))
    services.refresh_service(service)
    req.refresh_from_db()
    assert req.status == PaymentRequest.EXPIRED
    assert pey.calls_to("GET", f"/transaction/{req.pey_transaction_id}")  # checked pey before expiring


def test_refresh_picks_up_paid_push_missed_by_webhook(service, pey):
    req = services.request_push(by_name(service, "Jorge Treviño"), "Andrea")
    pey.on(
        "GET",
        f"/transaction/{req.pey_transaction_id}",
        (
            200,
            {
                "id": req.pey_transaction_id,
                "status": "PAID",
                "amount": 10_000,
                "payableType": "API_CODI_PN",
                "metadata": {"externalMetadata": {"et_request": str(req.pk)}},
            },
        ),
    )
    services.refresh_service(service)
    req.refresh_from_db()
    assert req.status == PaymentRequest.PAID
    assert Payment.objects.get().source == Payment.RECONCILIATION


def test_sync_link_reads_transactions(service, pey):
    jorge = by_name(service, "Jorge Treviño")
    req = services.request_link(jorge, "aportante", "https://x/ok", "https://x/back")
    pey.on(
        "GET",
        f"/payment-link/{req.pey_payment_link_id}",
        (
            200,
            {
                "id": req.pey_payment_link_id,
                "transactions": [
                    {"transactionId": "card_1", "paymentMethod": "CARD", "amount": 10_350, "amountBreakdown": {"base": 10_000, "fee": 350}}
                ],
            },
        ),
    )
    assert services.sync_request(req) == 1
    payment = Payment.objects.get()
    assert (payment.method, payment.amount_cents, payment.fee_cents) == ("card", 1_000_000, 35_000)


def test_reconcile_imports_missing_and_counts_unmatched(service, pey):
    req = services.request_qr(service, "aportante", contributor=by_name(service, "Jorge Treviño"))
    now = int(timezone.now().timestamp())
    items = [
        {"id": "t_ok", "status": "PAID", "amount": 10_000, "dateCreated": now, "payableId": req.pey_qr_id},
        {"id": "t_foreign", "status": "PAID", "amount": 50, "dateCreated": now, "payableId": "qr_other_app"},
        {"id": "t_pending", "status": "PENDING", "amount": 1, "dateCreated": now},
        {"id": "t_old", "status": "PAID", "amount": 1, "dateCreated": now - 30 * 86400, "payableId": req.pey_qr_id},
    ]
    pey.on("GET", "/transaction/api-key", (200, {"items": items, "nextToken": "more"}))
    stats = services.reconcile(service.home, since=timezone.now() - timedelta(days=3))
    assert stats == {"seen": 2, "imported": 1, "unmatched": 1}
    assert len(pey.calls_to("GET", "/transaction/api-key")) == 1  # stopped at older items
    assert services.reconcile(service.home, since=timezone.now() - timedelta(days=3))["imported"] == 0


def test_connection_test_marks_home_validated_without_emails(home, pey, staff_user):
    req = services.start_connection_test(home)
    assert req.service.is_test
    assert pey.calls_to("POST", "/codi/qr")[0]["amount"] == 0.01
    services.record_payment(home, event_for(req, 1))
    home.refresh_from_db()
    assert home.pey_key_validated_at is not None
    assert mail.outbox == []
    again = services.start_connection_test(home)
    assert again.service_id == req.service_id


def test_demo_requests_are_never_synced_with_pey(service, pey):
    req = PaymentRequest.objects.create(
        service=service, channel=PaymentRequest.PUSH, amount_cents=100, concept="x", num_ref="1", pey_transaction_id="demo-pending-1"
    )
    assert services.sync_request(req) == 0
    assert pey.calls == []


def test_payment_errors_explain_what_to_do_next(service):
    from pey.client import PeyError, PeyUnavailable

    jorge = by_name(service, "Jorge Treviño")

    def failure(channel, exc):
        req = PaymentRequest.objects.create(service=service, contributor=jorge, channel=channel, amount_cents=100, concept="x", num_ref="1")
        return str(services._fail(req, exc))

    assert "no respondió" in failure(PaymentRequest.QR, PeyUnavailable("timeout"))
    assert "código QR" in failure(PaymentRequest.QR, PeyError("BAD", "nope", 400))
    assert "tarjeta no está disponible" in failure(PaymentRequest.LINK, PeyError("BAD", "no stripe", 400))
    assert "Revisa que tenga CoDi" in failure(PaymentRequest.PUSH, PeyError("INVALID_PARAMETER", "phone", 400))
    assert "Intenta con el código QR" in failure(PaymentRequest.PUSH, PeyError("OTHER", "x", 400))


def test_activity_messages_read_naturally(service, staff_user):
    marta = by_name(service, "Marta Garza")
    services.set_excused(marta, True, "Andrea")
    services.set_excused(marta, False, "Andrea")
    services.record_manual_payment(service, by_name(service, "Laura Treviño"), 100_000, "cash", "", staff_user)
    messages = list(service.activities.order_by("pk").values_list("message", flat=True))
    assert "A Marta Garza ya no se le sugiere un monto." in messages
    assert "A Marta Garza se le vuelve a sugerir un monto." in messages
    assert "Pago en mostrador de Laura Treviño: $1,000.00 en efectivo." in messages


def test_refresh_looks_up_recent_payment_links(service, pey):
    req = services.request_link(by_name(service, "Jorge Treviño"), "aportante", "https://x/ok", "https://x/back")
    services.refresh_service(service)
    assert pey.calls_to("GET", f"/payment-link/{req.pey_payment_link_id}")

    old = services.request_link(by_name(service, "Marta Garza"), "aportante", "https://x/ok", "https://x/back")
    PaymentRequest.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=2))
    services.refresh_service(service)
    assert not pey.calls_to("GET", f"/payment-link/{old.pey_payment_link_id}")  # the daily reconciliation covers it
