import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.urls import reverse

from conftest import make_staff, pn_webhook, qr_webhook, signed_headers
from funerals import services
from funerals.models import FuneralHome, FuneralService, Membership, Package, Payment, PaymentRequest, WebhookEvent

pytestmark = pytest.mark.django_db


def contributor(service, name="Jorge Treviño"):
    return service.contributors.get(name=name)


# ---------------------------------------------------------------- public & auth


def test_landing_renders(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "Registrar mi funeraria" in response.content.decode()


def test_signup_creates_home_owner_and_logs_in(client):
    response = client.post(
        reverse("signup"),
        {"home_name": "Capillas del Valle", "full_name": "Ana López", "email": "Ana@Example.com", "password": "una-clave-muy-larga-9"},
    )
    assert response.status_code == 302
    assert response.url == reverse("connection")
    user = get_user_model().objects.get(username="ana@example.com")
    assert user.membership.role == Membership.OWNER
    assert user.membership.home.name == "Capillas del Valle"
    assert client.get(reverse("dashboard")).status_code == 200


def test_signup_rejects_duplicate_email_and_weak_password(client, staff_user):
    response = client.post(
        reverse("signup"), {"home_name": "X", "full_name": "Y", "email": staff_user.email.upper(), "password": "1234567890"}
    )
    body = response.content.decode()
    assert response.status_code == 200
    assert "Ya existe una cuenta" in body
    assert FuneralHome.objects.count() == 1


def test_panel_requires_login(client):
    response = client.get(reverse("dashboard"))
    assert response.status_code == 302
    assert response.url.startswith(reverse("login"))


def test_user_without_funeral_home_is_sent_to_signup(client):
    user = get_user_model().objects.create_user(username="x@example.com", password="clave-larga-123")
    client.force_login(user)
    assert client.get(reverse("dashboard")).url == reverse("signup")


def test_security_headers(client, service):
    response = client.get(contributor(service).get_absolute_url())
    assert "default-src 'self'" in response["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in response["Content-Security-Policy"]
    assert response["Cache-Control"] == "private, no-store"
    assert "noindex" in response["X-Robots-Tag"]


# ---------------------------------------------------------------- tenant isolation


def test_staff_cannot_see_other_homes_services(client, make_service, other_home, service):
    outsider = make_staff(other_home, "otra@example.com")
    client.force_login(outsider)
    jorge = contributor(service)
    for url in (
        reverse("service_detail", args=[service.pk]),
        reverse("service_live", args=[service.pk]),
    ):
        assert client.get(url).status_code == 404
    assert client.post(reverse("staff_push", args=[service.pk, jorge.pk])).status_code == 404
    assert client.post(reverse("manual_payment", args=[service.pk]), {"amount": "10", "method": "cash"}).status_code == 404
    assert client.post(reverse("service_cancel", args=[service.pk])).status_code == 404
    service.refresh_from_db()
    assert service.status == FuneralService.DRAFT
    assert service.folio not in client.get(reverse("dashboard")).content.decode()


def test_staff_cannot_toggle_other_homes_packages(client, other_home, home):
    package = Package.objects.create(home=home, name="Básico", price_cents=100)
    client.force_login(make_staff(other_home, "otra@example.com"))
    assert client.post(reverse("package_toggle", args=[package.pk])).status_code == 404


def test_contributor_cannot_act_on_another_contributors_service(client, service, make_service, staff_user):
    other = make_service()
    jorge = contributor(service)
    payment = services.record_manual_payment(other, contributor(other), 100, "cash", "", staff_user)
    assert client.get(reverse("receipt", args=[jorge.token, payment.pk])).status_code == 404


# ---------------------------------------------------------------- staff panel


def test_dashboard_sums_paid_without_join_inflation(staff_client, service, staff_user):
    for name in ("Laura Treviño", "Jorge Treviño"):
        c = contributor(service, name)
        services.record_manual_payment(service, c, c.share_cents, "cash", "", staff_user)
    body = staff_client.get(reverse("dashboard")).content.decode()
    assert "$20,000" in body
    assert "$60,000" not in body
    assert "1 de 3 familiares ya cooperaron" not in body
    assert "2 de 3 familiares ya cooperaron" in body


def test_create_service_from_form(staff_client, home):
    package = Package.objects.create(home=home, name="Velación", price_cents=2_000_000)
    response = staff_client.post(
        reverse("service_new"),
        {
            "deceased_name": "Ernesto Villalobos",
            "service_type": "inhumacion",
            "package": package.pk,
            "extra_lines": "Arreglo floral, 3,500\n\nEsquela, 1200.50",
            "deposit_pct": "50",
            "coordinator_name": "Patricia Villalobos",
            "coordinator_relationship": "hija",
            "coordinator_phone": "55 0000 0004",
            "people": "Raúl Villalobos, hijo, 5500000005\nElena Ruiz",
        },
    )
    service = FuneralService.objects.get(deceased_name="Ernesto Villalobos")
    assert response.status_code == 302
    assert response.url == service.get_absolute_url()
    assert service.total_cents == 2_000_000 + 350_000 + 120_050
    assert service.deposit_required_cents == 1_235_025
    assert service.contributors.count() == 3
    assert service.coordinator().phone == "5500000004"


def test_create_service_reports_bad_lines(staff_client):
    response = staff_client.post(
        reverse("service_new"),
        {"deceased_name": "X", "service_type": "otro", "extra_lines": "Flores, mucho", "deposit_pct": "30", "coordinator_name": "Ana"},
    )
    assert response.status_code == 200
    assert "Línea 1" in response.content.decode()
    assert not FuneralService.objects.exists()


def test_create_service_requires_some_amount(staff_client):
    response = staff_client.post(
        reverse("service_new"), {"deceased_name": "X", "service_type": "otro", "deposit_pct": "30", "coordinator_name": "Ana"}
    )
    assert "Elige un paquete" in response.content.decode()


def test_service_detail_and_live_fragment(staff_client, service):
    body = staff_client.get(service.get_absolute_url()).content.decode()
    assert service.deceased_name in body
    assert f"/f/{service.family_token}/" in body
    assert "https://wa.me/525500000002?text=" in body
    live = staff_client.get(reverse("service_live", args=[service.pk]))
    assert live.status_code == 200
    assert 'id="live"' in live.content.decode()


def test_staff_push(staff_client, service, pey):
    jorge = contributor(service)
    response = staff_client.post(reverse("staff_push", args=[service.pk, jorge.pk]), follow=True)
    assert "Solicitud enviada" in response.content.decode()
    assert pey.calls_to("POST", "/codi/pn")[0]["phoneNumber"] == "5500000002"
    response = staff_client.post(reverse("staff_push", args=[service.pk, jorge.pk]), follow=True)
    assert "Espera" in response.content.decode()


def test_manual_payment_and_cancel(staff_client, service):
    jorge = contributor(service)
    staff_client.post(reverse("manual_payment", args=[service.pk]), {"contributor": jorge.pk, "amount": "$10,000", "method": "cash"})
    service.refresh_from_db()
    assert service.status == FuneralService.CONFIRMED
    assert Payment.objects.get().recorded_by is not None

    staff_client.post(reverse("service_cancel", args=[service.pk]))
    service.refresh_from_db()
    assert service.status == FuneralService.CANCELLED


def test_manual_payment_rejects_bad_amount(staff_client, service):
    response = staff_client.post(reverse("manual_payment", args=[service.pk]), {"amount": "abc", "method": "cash"}, follow=True)
    assert "Revisa el monto" in response.content.decode()
    assert not Payment.objects.exists()


def test_custom_shares_view(staff_client, service):
    jorge, marta = contributor(service), contributor(service, "Marta Garza")
    staff_client.post(reverse("custom_shares", args=[service.pk]), {f"share_{jorge.pk}": "5000", f"share_{marta.pk}": "2000"})
    assert contributor(service, "Laura Treviño").share_cents == 2_300_000
    response = staff_client.post(reverse("custom_shares", args=[service.pk]), {f"share_{jorge.pk}": "50000"}, follow=True)
    assert "suma más que el total" in response.content.decode()
    staff_client.post(reverse("custom_shares", args=[service.pk]), {"mode": "equal"})
    assert contributor(service).share_cents == 1_000_000


def test_excuse_toggle_not_allowed_for_coordinator(staff_client, service):
    laura = contributor(service, "Laura Treviño")
    response = staff_client.post(reverse("contributor_excuse", args=[service.pk, laura.pk]), follow=True)
    assert "Quien coordina no puede quedar fuera" in response.content.decode()
    marta = contributor(service, "Marta Garza")
    staff_client.post(reverse("contributor_excuse", args=[service.pk, marta.pk]))
    marta.refresh_from_db()
    assert marta.excused


def test_add_contributor_from_panel(staff_client, service):
    staff_client.post(reverse("contributor_add", args=[service.pk]), {"name": "Andrés", "relationship": "nieto", "phone": ""})
    assert service.contributors.count() == 4


def test_test_email_button(staff_client, settings):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    page = staff_client.get(reverse("settings"))
    assert reverse("test_email") in page.content.decode()
    response = staff_client.post(reverse("test_email"), follow=True)
    assert "Enviamos un correo de prueba" in response.content.decode()
    assert len(mail.outbox) == 1


def test_settings_update_and_packages(staff_client, home):
    staff_client.post(
        reverse("settings"),
        {
            "section": "home",
            "name": "Funerales San Ángel SA",
            "default_deposit_pct": "40",
            "push_expiration_minutes": "20",
            "qr_expiration_hours": "48",
            "allow_card": "on",
        },
    )
    home.refresh_from_db()
    assert (home.name, home.default_deposit_pct, home.coordinator_can_edit) == ("Funerales San Ángel SA", 40, False)
    staff_client.post(reverse("settings"), {"section": "package", "name": "Cremación", "price": "18,500"})
    package = Package.objects.get()
    assert package.price_cents == 1_850_000
    staff_client.post(reverse("package_toggle", args=[package.pk]))
    package.refresh_from_db()
    assert not package.active


def test_settings_rejects_push_expiration_below_codi_minimum(staff_client, home):
    response = staff_client.post(
        reverse("settings"),
        {"section": "home", "name": "X", "default_deposit_pct": "30", "push_expiration_minutes": "2", "qr_expiration_hours": "48"},
    )
    assert "al menos 6 minutos" in response.content.decode()


def test_connection_saves_encrypted_key_after_validation(staff_client, home, pey):
    staff_client.post(reverse("connection"), {"api_key": "sk_live_nueva", "webhook_secret": ""})
    home.refresh_from_db()
    assert home.pey_api_key == "sk_live_nueva"
    assert "sk_live_nueva" not in home.pey_api_key_enc
    assert pey.calls_to("GET", "/transaction/api-key")


def test_connection_rejects_invalid_key_and_secret(staff_client, home, pey):
    pey.on("GET", "/transaction/api-key", (401, {"error": {"type": "FORBIDDEN", "message": "bad key"}}))
    response = staff_client.post(reverse("connection"), {"api_key": "sk_bad", "webhook_secret": ""})
    assert "rechazó la llave" in response.content.decode()
    response = staff_client.post(reverse("connection"), {"api_key": "", "webhook_secret": "no es base64 !!"})
    assert "no parece el secreto" in response.content.decode()


def test_connection_accepts_secret_without_prefix(staff_client, home, pey):
    import base64

    raw = base64.b64encode(b"0123456789abcdef0123456789abcdef").decode()
    staff_client.post(reverse("connection"), {"api_key": "", "webhook_secret": raw})
    home.refresh_from_db()
    assert home.pey_webhook_secret == raw
    home.refresh_from_db()
    assert home.pey_api_key == "sk_test_home"


def test_connection_page_shows_webhook_url(staff_client, home):
    body = staff_client.get(reverse("connection")).content.decode()
    assert f"/webhooks/pey/{home.webhook_token}/" in body


def test_connection_test_returns_qr(staff_client, home, pey):
    response = staff_client.post(reverse("connection_test"))
    assert "<svg" in response.content.decode()
    status = staff_client.get(reverse("connection_test_status"))
    assert status.status_code == 200


def test_reconcile_from_panel(staff_client, home, pey):
    response = staff_client.post(reverse("reconcile"), follow=True)
    assert response.redirect_chain[-1][0] == reverse("connection")
    assert "de los últimos 7 días y recuperamos" in response.content.decode()


# ---------------------------------------------------------------- contributor page


def test_contributor_page_shows_esquela_and_amount(client, service):
    body = client.get(contributor(service).get_absolute_url()).content.decode()
    assert "Rosa María Garza de Treviño" in body
    assert "Jorge, lo sugerido para ti es" in body
    assert "$10,000<" in body  # whole pesos without ".00"
    assert 'value="10,000"' in body, "the amount field starts at the suggestion"
    assert "••••••0002" in body
    assert "5500000002" not in body


def test_unknown_and_test_tokens_are_404(client, home, pey):
    assert client.get("/a/no-existe/").status_code == 404
    req = services.start_connection_test(home)
    services.add_contributor(req.service, "Interno")
    token = req.service.contributors.get().token
    assert client.get(f"/a/{token}/").status_code == 404


def test_contributor_push_flow(client, service, pey):
    jorge = contributor(service)
    response = client.post(reverse("contributor_push", args=[jorge.token]), {"phone": ""}, follow=True)
    body = response.content.decode()
    assert "Abre la app de tu banco" in body
    assert pey.calls_to("POST", "/codi/pn")


def test_waiting_page_lets_them_pay_with_a_qr_instead(client, service, pey):
    jorge = contributor(service)
    services.request_push(jorge, "aportante")
    page = client.get(jorge.get_absolute_url()).content.decode()
    assert "Abre la app de tu banco" in page
    assert 'href="?pagar=qr"' in page
    response = client.get(jorge.get_absolute_url() + "?pagar=qr")
    body = response.content.decode()
    assert "¿Con cuánto quieres cooperar?" in body, "the request did not arrive: the form is there again"
    assert response.context["qr_first"]
    assert response.context["version"] == "waiting-0", "polling must not reload the page while the request is live"
    status = client.get(reverse("contributor_status", args=[jorge.token]), {"v": response.context["version"]})
    assert status.status_code == 204


def test_guest_and_sala_pages_are_not_indexed_or_cached(client, service):
    for url in (reverse("guest_page", args=[service.guest_token]), reverse("sala_page", args=[service.guest_token])):
        response = client.get(url)
        assert response["Cache-Control"] == "private, no-store", url
        assert "noindex" in response["X-Robots-Tag"], url


def test_contributor_push_error_is_shown(client, service, pey):
    marta = contributor(service, "Marta Garza")
    response = client.post(reverse("contributor_push", args=[marta.token]), {"phone": "12"}, follow=True)
    assert "10 dígitos" in response.content.decode()
    assert not pey.calls


def test_contributor_qr_fragment(client, service, pey):
    response = client.post(reverse("contributor_qr", args=[contributor(service).token]))
    body = response.content.decode()
    assert 'class="qr-svg"' in body
    assert "$10,000.00" in body


def test_contributor_card_redirects_to_pey(client, service, pey):
    response = client.get(reverse("contributor_card", args=[contributor(service).token]), {"monto": "7,500"})
    assert response.status_code == 302
    assert response.url.startswith("https://pay.pey.test/")
    body = pey.calls_to("POST", "/payment-link/create")[0]
    assert body["successUrl"].endswith("?pago=tarjeta")
    assert body["amount"] == 7500


def test_contributor_status_polling(client, service, staff_user):
    jorge = contributor(service)
    url = reverse("contributor_status", args=[jorge.token])
    assert client.get(url, {"v": "open-0"}).status_code == 204
    services.record_manual_payment(service, contributor(service, "Marta Garza"), 2_000_000, "cash", "", staff_user)
    assert client.get(url, {"v": "open-0"}).status_code == 204, "someone else paying does not reload the page"
    services.record_manual_payment(service, jorge, 300_000, "cash", "", staff_user)
    response = client.get(url, {"v": "open-0"})
    assert response["HX-Refresh"] == "true"


def test_paid_contributor_sees_thanks_and_receipt(client, service, staff_user):
    jorge = contributor(service)
    payment = services.record_manual_payment(service, jorge, jorge.share_cents, "transfer", "SPEI", staff_user)
    body = client.get(jorge.get_absolute_url()).content.decode()
    assert "Gracias, Jorge." in body
    pdf = client.get(reverse("receipt", args=[jorge.token, payment.pk]))
    assert pdf["Content-Type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF")


def test_closed_service_page(client, service):
    services.cancel_service(service, "Andrea")
    assert "ya no recibe pagos" in client.get(contributor(service).get_absolute_url()).content.decode()


def test_anyone_can_choose_how_much_to_give(client, service, pey):
    jorge = contributor(service)
    response = client.post(reverse("contributor_push", args=[jorge.token]), {"amount": "$2,500", "phone": ""}, follow=True)
    assert "por $2,500" in response.content.decode()
    assert pey.calls_to("POST", "/codi/pn")[0]["amount"] == 2500
    qr = client.post(reverse("contributor_qr", args=[contributor(service, "Marta Garza").token]), {"amount": "800"}).content.decode()
    assert "$800.00" in qr
    too_much = client.post(reverse("contributor_qr", args=[contributor(service, "Marta Garza").token]), {"amount": "40000"})
    assert "Lo más que puedes poner es $30,000.00" in too_much.content.decode()
    bad = client.post(reverse("contributor_push", args=[jorge.token]), {"amount": "mucho"}, follow=True)
    assert "Escribe un monto en pesos" in bad.content.decode()


def test_after_giving_the_page_thanks_and_offers_to_give_more(client, service, staff_user):
    jorge = contributor(service)
    services.record_manual_payment(service, jorge, 150_000, "cash", "", staff_user)
    body = client.get(jorge.get_absolute_url()).content.decode()
    assert "Tu cooperación de $1,500 llegó" in body
    assert "Cooperar con más" in body
    assert 'value="10,000"' not in body, "no leftover is suggested to whoever already gave"


def test_excused_relative_may_still_give(client, service, pey):
    marta = contributor(service, "Marta Garza")
    services.set_excused(marta, True, "Andrea")
    body = client.get(marta.get_absolute_url()).content.decode()
    assert "No tienes un monto sugerido" in body
    assert "Pon lo que quieras" in body


def test_covered_service_thanks_whoever_arrives_late(client, service, staff_user):
    services.record_manual_payment(service, contributor(service, "Laura Treviño"), 3_000_000, "transfer", "", staff_user)
    body = client.get(contributor(service).get_absolute_url()).content.decode()
    assert "El servicio ya está cubierto" in body
    assert "pay-form" not in body


def test_settle_by_date_is_shown_once_confirmed(client, service, staff_user):

    from django.utils import timezone
    from django.utils.formats import date_format

    when = timezone.localtime(timezone.now() + timezone.timedelta(days=2)).replace(hour=10, minute=0, second=0, microsecond=0)
    service.settle_by_at = when
    service.save(update_fields=["settle_by_at"])
    services.record_manual_payment(service, contributor(service, "Laura Treviño"), 1_000_000, "transfer", "", staff_user)
    body = client.get(contributor(service).get_absolute_url()).content.decode()
    assert f"para cubrir el servicio, antes del {date_format(when, 'j \\d\\e F')}, 10:00".lower() in body.lower()
    service.settle_by_at = timezone.now() - timezone.timedelta(hours=1)
    service.save(update_fields=["settle_by_at"])
    assert "para cubrir el servicio, antes del" not in client.get(contributor(service).get_absolute_url()).content.decode(), (
        "a past date is not shown"
    )


# ---------------------------------------------------------------- family page


def test_family_page_requires_last4_and_locks_after_attempts(client, service):
    url = service.get_family_url()
    assert "Confirma que eres tú" in client.get(url).content.decode()
    for _ in range(5):
        assert "no coinciden" in client.post(url, {"last4": "9999"}).content.decode()
    assert "Demasiados intentos" in client.post(url, {"last4": "0001"}).content.decode()


def test_family_page_access_and_add_relative(client, service):
    url = service.get_family_url()
    assert client.post(url, {"last4": "0001"}).status_code == 302
    body = client.get(url).content.decode()
    assert "Manda a cada familiar su enlace" in body
    assert "https://wa.me/?text=" in body
    client.post(url, {"name": "Sofía Treviño", "relationship": "nieta", "phone": ""})
    assert service.contributors.filter(name="Sofía Treviño").exists()


def test_family_cannot_add_when_disabled(client, service):
    home = service.home
    home.coordinator_can_edit = False
    home.save()
    client.post(service.get_family_url(), {"last4": "0001"})
    client.post(service.get_family_url(), {"name": "Intruso"})
    assert not service.contributors.filter(name="Intruso").exists()


# ---------------------------------------------------------------- webhooks & cron


def webhook_url(home):
    return reverse("pey_webhook", args=[home.webhook_token])


def test_webhook_records_qr_payment(client, service, pey):
    jorge = contributor(service)
    req = services.request_qr(service, "aportante", contributor=jorge)
    body, headers = signed_headers(qr_webhook(req.pey_qr_id, 10_000, metadata={"et_request": str(req.pk)}))
    response = client.post(webhook_url(service.home), body, content_type="application/json", **headers)
    assert response.status_code == 200
    assert response.json()["applied"] == 1
    payment = Payment.objects.get()
    assert (payment.amount_cents, payment.contributor_id, payment.tracking_key) == (1_000_000, jorge.pk, "0192191042")
    service.home.refresh_from_db()
    assert service.home.last_webhook_at is not None
    assert WebhookEvent.objects.get().status == "processed"


def test_webhook_duplicate_delivery_is_ignored(client, service, pey):
    req = services.request_push(contributor(service), "Andrea")
    payload = pn_webhook(req.pey_transaction_id, 10_000)
    body, headers = signed_headers(payload, msg_id="msg_dup")
    client.post(webhook_url(service.home), body, content_type="application/json", **headers)
    response = client.post(webhook_url(service.home), body, content_type="application/json", **headers)
    assert response.json()["duplicate"] is True
    assert Payment.objects.count() == 1
    assert PaymentRequest.objects.get(pk=req.pk).status == PaymentRequest.PAID


def test_webhook_rejects_bad_signature_and_unknown_endpoint(client, home):
    body, headers = signed_headers({"type": "codi.qr.payment_received"}, secret="whsec_" + "QUJD" * 8)
    assert client.post(webhook_url(home), body, content_type="application/json", **headers).status_code == 401
    assert client.post("/webhooks/pey/nope/", body, content_type="application/json", **headers).status_code == 404
    assert client.get(webhook_url(home)).status_code == 405


def test_webhook_failure_returns_500_for_retry(client, service, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(services, "record_payment", boom)
    body, headers = signed_headers(qr_webhook("qr_x", 1, txn="t_fail"), msg_id="msg_fail")
    response = client.post(webhook_url(service.home), body, content_type="application/json", **headers)
    assert response.status_code == 500
    assert WebhookEvent.objects.get().status == "failed"


def test_cron_requires_secret(client, home, pey):
    url = reverse("cron_reconcile")
    assert client.get(url).status_code == 401
    assert client.get(url, HTTP_AUTHORIZATION="Bearer wrong").status_code == 401
    response = client.get(url, HTTP_AUTHORIZATION="Bearer cron-secret-for-tests")
    assert response.status_code == 200
    assert str(home.pk) in response.json()["homes"]


# ---------------------------------------------------------------- demo services never charge anyone


@pytest.fixture
def demo_service(service):
    service.is_demo = True
    service.save(update_fields=["is_demo"])
    return service


def test_demo_contributor_page_explains_and_never_calls_pey(client, demo_service, pey):
    person = contributor(demo_service)
    page = client.get(person.get_absolute_url()).content.decode()
    assert "Demostración con datos ficticios" in page

    pushed = client.post(reverse("contributor_push", args=[person.token]), {"phone": ""}, follow=True).content.decode()
    assert "Esto es una demostración" in pushed and "notice--info" in pushed
    qr = client.post(reverse("contributor_qr", args=[person.token])).content.decode()
    assert "Esto es una demostración" in qr and "callout" in qr
    card = client.get(reverse("contributor_card", args=[person.token]), follow=True).content.decode()
    assert "Esto es una demostración" in card
    assert pey.calls == []
    assert not PaymentRequest.objects.filter(service=demo_service).exists()


def test_demo_service_in_panel_refuses_charges(staff_client, demo_service, pey):
    person = contributor(demo_service)
    page = staff_client.get(demo_service.get_absolute_url()).content.decode()
    assert "Servicio de demostración" in page
    response = staff_client.post(reverse("staff_push", args=[demo_service.pk, person.pk]), follow=True)
    assert "Esto es una demostración" in response.content.decode()
    assert pey.calls == []


# ---------------------------------------------------------------- jury service and demo account locks


def test_jury_service_takes_payments_but_no_edits(staff_client, service, pey):
    service.payments_only = True
    service.save(update_fields=["payments_only"])
    jorge = contributor(service)
    attempts = [
        (reverse("contributor_add", args=[service.pk]), {"name": "Intruso", "relationship": "primo", "phone": ""}),
        (reverse("contributor_excuse", args=[service.pk, jorge.pk]), {}),
        (reverse("custom_shares", args=[service.pk]), {f"share_{jorge.pk}": "5000"}),
        (reverse("manual_payment", args=[service.pk]), {"contributor": jorge.pk, "amount": "100", "method": "cash", "reference": ""}),
        (reverse("service_cancel", args=[service.pk]), {}),
    ]
    for url, data in attempts:
        response = staff_client.post(url, data, follow=True)
        assert "se puede cobrar y pagar, pero no editar" in response.content.decode()
    service.refresh_from_db()
    jorge.refresh_from_db()
    assert service.status != FuneralService.CANCELLED
    assert service.contributors.count() == 3 and not jorge.excused
    assert not Payment.objects.filter(service=service).exists()

    page = staff_client.get(service.get_absolute_url()).content.decode()
    assert "Registrar un pago en mostrador" not in page and "Cancelar servicio" not in page
    # The panel cannot charge a jury row (no number is kept there); the judge types theirs on the link.
    staff_client.post(reverse("staff_push", args=[service.pk, jorge.pk]))
    assert not PaymentRequest.objects.filter(contributor=jorge).exists()
    staff_client.post(reverse("contributor_push", args=[jorge.token]), {"phone": "5512345678"})
    assert PaymentRequest.objects.filter(contributor=jorge).exists()  # paying still works


def test_family_cannot_add_relatives_to_the_jury_service(client, service):
    service.payments_only = True
    service.save(update_fields=["payments_only"])
    coordinator = service.coordinator()
    coordinator.phone = ""
    coordinator.save()
    client.post(service.get_family_url(), {"name": "Intruso", "relationship": "primo", "phone": ""})
    assert not service.contributors.filter(name="Intruso").exists()


def test_demo_account_connection_cannot_be_replaced(staff_client, home, pey):
    home.connection_locked = True
    home.save(update_fields=["connection_locked"])
    before = home.pey_api_key_enc
    page = staff_client.get(reverse("connection")).content.decode()
    assert "conexión con pey fija" in page and 'name="api_key"' not in page
    staff_client.post(reverse("connection"), {"api_key": "sk_live_other", "webhook_secret": ""})
    home.refresh_from_db()
    assert home.pey_api_key_enc == before
    assert not pey.calls


def test_jury_family_page_never_asks_for_the_coordinators_digits(client, service, pey):
    service.payments_only = True
    service.save(update_fields=["payments_only"])
    assert service.coordinator().phone_last4  # paying the coordinator's share by phone stores a number
    page = client.get(service.get_family_url()).content.decode()
    assert "Manda a cada familiar su enlace" in page
    assert 'name="last4"' not in page
    jorge = contributor(service)
    assert f'href="{jorge.get_absolute_url()}">Cooperar</a>' in page, "a judge can open anyone pending from the list"


def test_jury_links_always_ask_for_the_number_and_offer_only_codi(client, service, pey):
    service.payments_only = True
    service.save(update_fields=["payments_only"])
    jorge = contributor(service)
    assert jorge.phone_last4  # a previous judge typed a number here
    page = client.get(jorge.get_absolute_url()).content.decode()
    assert "Tu celular" in page and "Llegará al celular" not in page
    assert "Pagar con tarjeta" not in page
    response = client.get(reverse("contributor_card", args=[jorge.token]), follow=True)
    assert "solo acepta pagos con CoDi" in response.content.decode()
    assert not pey.calls_to("POST", "/payment-link/create")


def test_public_codi_requests_are_capped_per_connection(client, make_service, pey, settings):
    settings.PUSHES_PER_HOUR_PER_IP = 2
    service = make_service(people=[("Jorge Treviño", "hijo", ""), ("Marta Garza", "hermana", ""), ("Tomás Garza", "sobrino", "")])
    people = [contributor(service, name) for name in ("Jorge Treviño", "Marta Garza", "Tomás Garza")]
    for person in people[:2]:
        client.post(reverse("contributor_push", args=[person.token]), {"phone": "5512345678"})
    response = client.post(reverse("contributor_push", args=[people[2].token]), {"phone": "5512345678"}, follow=True)
    assert "muchas solicitudes desde esta conexión" in response.content.decode()
    assert len(pey.calls_to("POST", "/codi/pn")) == 2


def test_family_page_reloads_itself_when_someone_pays(client, service, pey, staff_user):
    service.payments_only = True  # no digits to type on the jury's page
    service.save(update_fields=["payments_only"])
    page = client.get(service.get_family_url()).content.decode()
    version = page.split("estado/?v=", 1)[1].split('"', 1)[0]
    status_url = reverse("family_status", args=[service.family_token])
    assert client.get(status_url, {"v": version}).status_code == 204
    jorge = contributor(service)
    services.record_manual_payment(service, jorge, jorge.share_cents, "cash", "", staff_user)
    response = client.get(status_url, {"v": version})
    assert response.status_code == 200 and response["HX-Refresh"] == "true"


def test_family_status_respects_the_digit_check(client, service):
    assert client.get(reverse("family_status", args=[service.family_token]), {"v": "x"}).status_code == 403


def test_panel_poll_also_updates_status_payments_and_activity(staff_client, service, staff_user):
    jorge = contributor(service)
    services.record_manual_payment(service, jorge, 1000, "cash", "", staff_user)
    html = staff_client.get(reverse("service_live", args=[service.pk])).content.decode()
    for block in ('id="service-status"', 'id="payments"', 'id="activity"'):
        assert f"{block} " in html or f"{block}>" in html
    assert html.count('hx-swap-oob="true"') == 3
    assert "Jorge Treviño" in html.split('id="payments"', 1)[1]
    page = staff_client.get(service.get_absolute_url()).content.decode()
    assert "hx-swap-oob" not in page  # the full page renders them in place


def test_demo_account_settings_are_read_only(staff_client, home):
    home.connection_locked = True
    home.save(update_fields=["connection_locked"])
    package = Package.objects.create(home=home, name="Cremación directa", price_cents=1_850_000)
    page = staff_client.get(reverse("settings")).content.decode()
    assert "solo lectura" in page and "disabled" in page
    response = staff_client.post(reverse("settings"), {"section": "home", "name": "Otra funeraria"}, follow=True)
    assert "no se pueden cambiar" in response.content.decode()
    staff_client.post(reverse("settings"), {"section": "package", "name": "Nuevo", "price": "100", "description": ""})
    staff_client.post(reverse("package_toggle", args=[package.pk]))
    home.refresh_from_db()
    package.refresh_from_db()
    assert home.name != "Otra funeraria"
    assert package.active and not Package.objects.filter(name="Nuevo").exists()


def test_jury_links_use_a_number_once_and_never_keep_it(client, service, pey):
    service.payments_only = True
    service.save(update_fields=["payments_only"])
    jorge = contributor(service)
    jorge.phone = ""
    jorge.save()
    url = reverse("contributor_push", args=[jorge.token])

    response = client.post(url, {"phone": ""}, follow=True)
    assert "Escribe tu celular de 10 dígitos" in response.content.decode()
    assert not pey.calls_to("POST", "/codi/pn")

    page = client.post(url, {"phone": "5512345678"}, follow=True).content.decode()
    assert pey.calls_to("POST", "/codi/pn")[0]["phoneNumber"].endswith("5512345678")
    jorge.refresh_from_db()
    assert jorge.phone_last4 == ""  # the next judge cannot reuse it
    assert "a tu celular" in page and "5678" not in page


def test_panel_hides_the_charge_button_on_jury_rows(staff_client, service, pey):
    service.payments_only = True
    service.save(update_fields=["payments_only"])
    html = staff_client.get(reverse("service_live", args=[service.pk])).content.decode()
    assert "Cobrar con CoDi" not in html and "Reenviar cobro" not in html


def test_shared_demo_panel_pushes_are_capped_per_connection(staff_client, home, make_service, pey, settings):
    home.connection_locked = True
    home.save(update_fields=["connection_locked"])
    settings.PUSHES_PER_HOUR_PER_IP = 2
    service = make_service(people=[("Jorge Treviño", "hijo", "5500000002"), ("Marta Garza", "hermana", "5500000003")])
    people = list(service.contributors.order_by("id"))
    for person in people[:2]:
        staff_client.post(reverse("staff_push", args=[service.pk, person.pk]))
    response = staff_client.post(reverse("staff_push", args=[service.pk, people[2].pk]), follow=True)
    assert "muchas solicitudes desde esta conexión" in response.content.decode()
    assert len(pey.calls_to("POST", "/codi/pn")) == 2


def test_demo_settings_hide_the_real_inbox_and_send_no_test_email(staff_client, home, settings):
    settings.DEMO_INBOX = "buzon-privado@example.com"
    home.connection_locked = True
    home.save(update_fields=["connection_locked"])
    page = staff_client.get(reverse("settings")).content.decode()
    assert "buzon-privado" not in page and "Enviar correo de prueba" not in page
    response = staff_client.post(reverse("test_email"), follow=True)
    assert "no se pueden cambiar" in response.content.decode()
