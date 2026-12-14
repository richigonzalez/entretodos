"""People outside the family: the cooperation link and the wake-room screen."""

from datetime import timedelta

import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from conftest import qr_webhook, signed_headers
from funerals import presenters, services
from funerals.management.commands import seed_demo
from funerals.models import Activity, Contributor, FuneralService, PaymentRequest

pytestmark = pytest.mark.django_db


def by_name(service, name):
    return service.contributors.get(name=name)


def pay_by_qr(client, service, req, amount, txn):
    body, headers = signed_headers(qr_webhook(req.pey_qr_id, amount, txn=txn, metadata={"et_request": str(req.pk)}), msg_id=txn)
    response = client.post(f"/webhooks/pey/{service.home.webhook_token}/", body, content_type="application/json", **headers)
    assert response.status_code == 200


# ---------------------------------------------------------------- the cooperation link


def test_someone_outside_the_family_cooperates_with_their_own_amount(client, service, pey):
    url = reverse("guest_page", args=[service.guest_token])
    page = client.get(url).content.decode()
    assert "Acompaña a la familia" in page
    assert "lo sugerido" not in page.lower()

    data = {"amount": "1,500", "name": "Patricia Ríos", "message": "Un abrazo a la familia.", "phone": "55 1111 2222", "via": "celular"}
    response = client.post(url, data, follow=True)
    body = response.content.decode()
    assert "Abre la app de tu banco" in body
    assert "por $1,500" in body
    assert pey.calls_to("POST", "/codi/pn")[0]["amount"] == 1500

    guest = service.contributors.get(role=Contributor.GUEST)
    assert (guest.name, guest.message, guest.share_cents) == ("Patricia Ríos", "Un abrazo a la familia.", 150_000)
    assert "reunidos de" not in body, "people outside the family never see the family's amounts"
    assert guest not in [row.contributor for row in presenters.contributor_rows(service)]


def test_guest_money_lowers_what_is_suggested_to_the_family(client, service, pey):
    guest = services.add_guest(service, "Compañeros de Jorge", 600_000)
    req = services.request_qr(service, "invitado", contributor=guest)
    pay_by_qr(client, service, req, 6000, "txn_guest")
    shares = {c.name: c.share_cents for c in service.family()}
    assert shares == {"Laura Treviño": 800_000, "Jorge Treviño": 800_000, "Marta Garza": 800_000}
    message = Activity.objects.filter(action="payment").first().message
    assert message == "Compañeros de Jorge cooperó con $6,000.00 (no es de la familia)."


def test_guest_can_choose_qr_or_card_and_keeps_the_amount(client, service, pey):
    url = reverse("guest_page", args=[service.guest_token])
    response = client.post(url, {"amount": "800", "name": "", "via": "otro"}, follow=True)
    body = response.content.decode()
    assert "Elige cómo pagar" in body
    assert 'value="800"' in body
    assert 'hx-trigger="load"' in body and "Actualizar el código QR" in body, "the QR comes first for whoever chose it"
    assert not pey.calls


def test_guest_form_errors(client, service, pey):
    url = reverse("guest_page", args=[service.guest_token])
    too_much = client.post(url, {"amount": "40,000", "phone": "5511112222", "via": "celular"}).content.decode()
    assert "más de lo que falta para cubrir el servicio" in too_much
    assert "$30,000" not in too_much, "an outsider never learns the family's balance, not even from an error"
    no_phone = client.post(url, {"amount": "500", "via": "celular"}).content.decode()
    assert "Escribe tu celular" in no_phone
    assert not service.contributors.filter(role=Contributor.GUEST).exists()


def test_covered_service_thanks_instead_of_asking(client, service, staff_user):
    services.record_manual_payment(service, by_name(service, "Laura Treviño"), 3_000_000, "transfer", "", staff_user)
    url = reverse("guest_page", args=[service.guest_token])
    assert "El servicio ya está cubierto" in client.get(url).content.decode()
    client.post(url, {"amount": "500", "phone": "5511112222", "via": "celular"})
    assert not service.contributors.filter(role=Contributor.GUEST).exists()


def test_guest_creation_is_rate_limited(client, service, pey, settings):
    settings.GUESTS_PER_HOUR_PER_IP = 2
    url = reverse("guest_page", args=[service.guest_token])
    for _ in range(3):
        response = client.post(url, {"amount": "100", "via": "otro"})
    assert "muchas cooperaciones" in response.content.decode()
    assert service.contributors.filter(role=Contributor.GUEST).count() == 2


def test_coordinator_sees_who_cooperated_and_their_words(client, service, pey, staff_user):
    guest = services.add_guest(service, "Patricia Ríos", 50_000, "Siempre los recordamos.")
    services.record_manual_payment(service, guest, 50_000, "cash", "", staff_user)
    client.post(service.get_family_url(), {"last4": "0001"})
    body = client.get(service.get_family_url()).content.decode()
    assert "Para quien quiera cooperar" in body
    assert service.get_guest_url() in body
    assert "Patricia Ríos" in body and "«Siempre los recordamos.»" in body
    relative = client.get(by_name(service, "Jorge Treviño").get_absolute_url()).content.decode()
    assert "Patricia" not in relative, "relatives do not see who else cooperated, or how much"


def test_staff_panel_tells_guests_apart(staff_client, service, pey, staff_user):
    guest = services.add_guest(service, "Patricia Ríos", 50_000)
    services.record_manual_payment(service, guest, 50_000, "cash", "", staff_user)
    body = staff_client.get(service.get_absolute_url()).content.decode()
    assert "no es de la familia" in body
    assert "Además cooperó una persona que no es de la familia: $500 en total." in body
    assert "Abrir pantalla para la sala" in body


# ---------------------------------------------------------------- the wake-room screen


def test_sala_shows_an_open_amount_qr_that_many_people_can_pay(client, service, pey):
    service.settle_by_at = timezone.now() + timedelta(hours=3)
    service.save(update_fields=["settle_by_at"])
    body = client.get(service.get_sala_url()).content.decode()
    assert 'class="qr-svg"' in body
    assert "Escribe con cuánto quieres cooperar y autoriza" in body
    assert "reunidos" not in body and "$" not in body.split("<main", 1)[1], "the screen shows no amounts"
    created = pey.calls_to("POST", "/codi/qr")
    assert created[0]["amount"] == 0
    assert 3 * 3600 - 60 <= created[0]["expiration"] <= 3 * 3600, "never valid past 'liquidar antes de'"

    client.get(reverse("sala_status", args=[service.guest_token]))
    assert len(pey.calls_to("POST", "/codi/qr")) == 1, "the same QR stays on screen"

    req = PaymentRequest.objects.get(created_by=services.SALA)
    pay_by_qr(client, service, req, 300, "txn_sala_1")
    pay_by_qr(client, service, req, 200, "txn_sala_2")
    req.refresh_from_db()
    assert req.status == PaymentRequest.PENDING, "the screen's QR keeps working for the next person"
    assert service.payments.count() == 2
    assert Activity.objects.filter(message="Alguien cooperó con $300.00 desde la sala.").exists()
    panel = client.get(reverse("sala_status", args=[service.guest_token])).content.decode()
    assert "Ya cooperaron 2 personas." in panel


def test_sala_thanks_everyone_once_covered(client, service, pey, staff_user):
    services.record_manual_payment(service, by_name(service, "Laura Treviño"), 3_000_000, "transfer", "", staff_user)
    body = client.get(service.get_sala_url()).content.decode()
    assert "Entre todos ya se cubrió el servicio" in body
    assert not pey.calls_to("POST", "/codi/qr")


def test_sala_on_demo_explains_and_never_calls_pey(client, pey, monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "x" * 16)
    call_command("seed_demo")
    demo = FuneralService.objects.get(guest_token=seed_demo.DEMO_GUEST_TOKEN)
    body = client.get(demo.get_sala_url()).content.decode()
    assert "Esto es una demostración" in body
    assert not pey.calls
    assert "Ya cooperaron" in body


def test_jury_sala_charges_one_peso_and_survives_a_new_round(client, pey, monkeypatch, staff_user):
    monkeypatch.setenv("DEMO_PASSWORD", "x" * 16)
    call_command("seed_demo")
    jury = FuneralService.objects.get(guest_token=seed_demo.JURY_GUEST_TOKEN)
    jury.home.pey_api_key = "sk_test_demo"
    jury.home.save()
    client.get(jury.get_sala_url())
    assert pey.calls_to("POST", "/codi/qr")[0]["amount"] == 1

    guest = services.add_guest(jury, "Juez", 100)
    services.record_manual_payment(jury, guest, jury.total_cents, "cash", "", staff_user)
    FuneralService.objects.filter(pk=jury.pk).update(settled_at=timezone.now() - timedelta(hours=1))
    response = client.get(reverse("guest_page", args=[seed_demo.JURY_GUEST_TOKEN]))
    renewed = FuneralService.objects.get(guest_token=seed_demo.JURY_GUEST_TOKEN)
    assert renewed.pk != jury.pk
    assert "Acompaña a la familia" in response.content.decode()
    assert not renewed.contributors.filter(role=Contributor.GUEST).exists(), "guests are not copied into the new round"


def test_migration_gives_the_demo_its_fixed_public_links(db):
    import importlib

    call_command("seed_demo")
    token_for = importlib.import_module("funerals.migrations.0010_guest_cooperation").token_for
    assert token_for(FuneralService.objects.get(family_token=seed_demo.JURY_FAMILY_TOKEN)) == "jurado"
    assert token_for(FuneralService.objects.get(family_token=seed_demo.DEMO_FAMILY_TOKEN)) == "demo"
    regular = FuneralService(family_token="jurado")  # a real service never gets a fixed public link
    assert token_for(regular) not in ("jurado", "demo")


# ---------------------------------------------------------------- review fixes


def test_old_jury_rounds_reached_through_kept_links_are_never_renewed(client, pey, monkeypatch, staff_user):
    monkeypatch.setenv("DEMO_PASSWORD", "x" * 16)
    call_command("seed_demo")
    jury = FuneralService.objects.get(guest_token=seed_demo.JURY_GUEST_TOKEN)
    guest = services.add_guest(jury, "Juez", jury.total_cents)
    services.record_manual_payment(jury, guest, jury.total_cents, "cash", "", staff_user)
    FuneralService.objects.filter(pk=jury.pk).update(settled_at=timezone.now() - timedelta(hours=1))
    client.get(reverse("guest_page", args=[seed_demo.JURY_GUEST_TOKEN]))  # opens round 2
    rounds = FuneralService.objects.filter(payments_only=True).count()
    for _ in range(4):
        client.get(guest.get_absolute_url())
        client.get(reverse("contributor_status", args=[guest.token]), {"v": "x"})
    assert FuneralService.objects.filter(payments_only=True).count() == rounds, "a guest's receipt link must not open rounds"


def test_one_phone_gets_at_most_three_charges_from_cooperation_links(client, service, pey, settings):
    settings.GUESTS_PER_HOUR_PER_IP = 1000
    url = reverse("guest_page", args=[service.guest_token])
    for _ in range(5):
        client.post(url, {"amount": "100", "phone": "5511112222", "via": "celular"})
    assert len(pey.calls_to("POST", "/codi/pn")) == 3
    blocked = client.post(url, {"amount": "100", "phone": "55 1111 2222", "via": "celular"}).content.decode()
    assert "ya le enviamos varias solicitudes" in blocked


def test_a_busy_wake_on_one_network_falls_back_to_the_qr(client, service, pey, settings):
    settings.GUEST_PUSHES_PER_HOUR_PER_IP = 2
    url = reverse("guest_page", args=[service.guest_token])
    for n in range(3):
        response = client.post(url, {"amount": "100", "phone": f"551111222{n}", "via": "celular"}, follow=True)
    assert len(pey.calls_to("POST", "/codi/pn")) == 2
    assert "Paga con el código QR" in response.content.decode()
    assert 'hx-trigger="load"' in response.content.decode()


def test_near_the_end_the_screen_switches_to_the_capped_link(client, service, pey, staff_user):
    client.get(service.get_sala_url())
    assert pey.calls_to("POST", "/codi/qr")
    services.record_manual_payment(service, by_name(service, "Laura Treviño"), 2_850_000, "transfer", "", staff_user)
    body = client.get(service.get_sala_url()).content.decode()
    assert "con la cámara de tu celular" in body
    assert not PaymentRequest.objects.filter(created_by=services.SALA, status=PaymentRequest.PENDING).exists()
    assert len(pey.calls_to("POST", "/codi/qr")) == 1


def test_screen_never_offers_an_open_qr_past_liquidar_antes_de(client, service, pey):
    service.settle_by_at = timezone.now() + timedelta(minutes=5)
    service.save(update_fields=["settle_by_at"])
    body = client.get(service.get_sala_url()).content.decode()
    assert "con la cámara de tu celular" in body
    assert not pey.calls_to("POST", "/codi/qr")


def test_settling_closes_every_pending_charge(service, pey, staff_user):
    services.request_push(by_name(service, "Jorge Treviño"), "Andrea")
    services.request_sala_qr(service)
    services.record_manual_payment(service, by_name(service, "Laura Treviño"), 3_000_000, "transfer", "", staff_user)
    assert not service.requests.filter(status=PaymentRequest.PENDING).exists()


def test_public_pages_do_not_show_the_note_meant_for_the_family(client, service, pey):
    service.notes_for_family = "Nota privada para la familia"
    service.save(update_fields=["notes_for_family"])
    assert "Nota privada" not in client.get(service.get_guest_url()).content.decode()
    assert "Nota privada" not in client.get(service.get_sala_url()).content.decode()
    guest = services.add_guest(service, "Ana", 10_000)
    assert "Nota privada" not in client.get(guest.get_absolute_url()).content.decode()
    assert "Nota privada" in client.get(by_name(service, "Jorge Treviño").get_absolute_url()).content.decode()


def test_cancelled_service_does_not_claim_to_be_covered(client, service, pey):
    services.cancel_service(service, "Andrea")
    guest = client.get(service.get_guest_url()).content.decode()
    sala = client.get(service.get_sala_url()).content.decode()
    assert "ya no recibe cooperaciones" in guest and "cubierto" not in guest
    assert "se cubrió" not in sala


def test_a_shortfall_nobody_is_suggested_is_pointed_out(client, service, staff_user):
    laura = by_name(service, "Laura Treviño")
    services.record_manual_payment(service, laura, 500_000, "cash", "", staff_user)
    for name in ("Jorge Treviño", "Marta Garza"):
        services.record_manual_payment(service, by_name(service, name), 1_000_000, "cash", "", staff_user)
    client.post(service.get_family_url(), {"last4": "0001"})
    body = client.get(service.get_family_url()).content.decode()
    assert "Faltan $5,000 que no están sugeridos a nadie" in body
    assert "Cooperar con más" in body


def test_staff_edit_the_suggestion_before_outside_money(staff_client, service, staff_user):
    guest = services.add_guest(service, "Vecinos", 600_000)
    services.record_manual_payment(service, guest, 600_000, "cash", "", staff_user)
    jorge = by_name(service, "Jorge Treviño")
    assert jorge.share_cents == 800_000
    body = staff_client.get(service.get_absolute_url()).content.decode()
    assert f'name="share_{jorge.pk}" inputmode="decimal" value="10000.00"' in body


def test_migration_recomputes_suggestions_left_by_the_old_model(service, staff_user):
    import importlib

    from django.apps import apps

    services.record_manual_payment(service, by_name(service, "Jorge Treviño"), 1_500_000, "cash", "", staff_user)
    service.contributors.exclude(name="Jorge Treviño").update(share_cents=1_000_000)  # what the old model left
    importlib.import_module("funerals.migrations.0009_settle_by_and_overflow").recount(apps, None)
    assert {c.name: c.share_cents for c in service.family()} == {
        "Laura Treviño": 750_000,
        "Jorge Treviño": 1_000_000,
        "Marta Garza": 750_000,
    }


def test_migration_adds_guests_to_the_production_demo_once(db):
    import importlib

    from django.apps import apps

    call_command("seed_demo")
    demo = FuneralService.objects.get(family_token=seed_demo.DEMO_FAMILY_TOKEN)
    # Production's demo was seeded before this feature: no guests, no screen payments.
    demo.payments.filter(contributor__role=Contributor.GUEST).delete()
    demo.payments.filter(contributor__isnull=True).delete()
    demo.contributors.filter(role=Contributor.GUEST).delete()
    for c in demo.family():
        c.share_cents = 525_000 if not c.excused and not c.payments.exists() else c.share_cents
        c.save(update_fields=["share_cents"])

    add_guests = importlib.import_module("funerals.migrations.0011_demo_guests").add_guests
    add_guests(apps, None)
    add_guests(apps, None)  # idempotent

    gifts = presenters.outside_gifts(demo)
    assert len(gifts) == 4 and sum(g.amount_cents for g in gifts) == 450_000
    assert presenters.outside_people(gifts, demo) == 4
    assert by_name(demo, "Jorge Treviño").share_cents == 462_500, "outside money lowered what is suggested to Jorge"
    assert demo.status == FuneralService.CONFIRMED
