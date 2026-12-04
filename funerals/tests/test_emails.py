import pytest
from django.core import mail

from funerals import emails, services
from funerals.models import FuneralService

pytestmark = pytest.mark.django_db


def by_name(service, name):
    return service.contributors.get(name=name)


def pay(service, staff_user, name, cents=None):
    person = by_name(service, name)
    services.record_manual_payment(service, person, cents or person.share_cents, "cash", "", staff_user)


def test_confirmed_notice_shows_progress_and_who_is_missing(service, staff_user, settings):
    settings.SITE_URL = "https://app.example.com"
    pay(service, staff_user, "Jorge Treviño")
    service.refresh_from_db()
    email = emails.service_notice(service, FuneralService.CONFIRMED)

    assert email.subject == f"Servicio confirmado: Rosa María Garza de Treviño ({service.folio})"
    assert "El servicio de Rosa María Garza de Treviño quedó confirmado" in email.html
    assert "$10,000" in email.html and "reunidos de $30,000" in email.html
    assert "Anticipo $9,000" in email.html
    assert email.html.count("/email/vela-lit") == 1
    assert email.html.count("/email/vela-unlit") == 2
    assert "Todavía no cooperan" in email.html and "Laura Treviño" in email.html and "Jorge Treviño" not in email.html
    assert f'href="https://app.example.com{service.get_absolute_url()}"' in email.html
    assert "https://app.example.com/static/" in email.html
    assert "1 de 3 familiares ya cooperaron" in email.text
    assert f"Abrir el servicio: https://app.example.com{service.get_absolute_url()}" in email.text


def test_settled_notice_lists_everyone_who_paid(service, staff_user):
    for name in ("Laura Treviño", "Jorge Treviño", "Marta Garza"):
        pay(service, staff_user, name)
    service.refresh_from_db()
    email = emails.service_notice(service, FuneralService.SETTLED)

    assert email.subject.startswith("Servicio liquidado:")
    assert "Liquidado" in email.html and "Quién cooperó" in email.html
    assert "reunidos entre 3 personas" in email.html
    assert email.html.count("/email/vela-lit") == 3
    assert "#2F6B52" in email.html  # the bar turns green when complete
    assert "Anticipo $" not in email.html  # no deposit marker once settled


def test_names_are_escaped(make_service):
    service = make_service(people=[("<b>Jorge</b>", "hijo", "")])
    email = emails.service_notice(service, FuneralService.CONFIRMED)
    assert "<b>Jorge</b>" not in email.html
    assert "&lt;b&gt;Jorge&lt;/b&gt;" in email.html
    assert "<b>Jorge</b>" in email.text  # plain text is not HTML


def test_many_relatives_cap_candles_and_list(make_service):
    service = make_service(total_cents=6_000_000, people=[(f"Familiar {i}", "primo", "") for i in range(29)])
    email = emails.service_notice(service, FuneralService.CONFIRMED)
    assert email.html.count("/email/vela-") == emails.MAX_CANDLES
    assert "y 6 más" in email.html
    assert "y 18 más en el panel" in email.html


def test_test_notice_and_message_parts(home):
    email = emails.test_notice(home)
    assert email.html.count("/email/vela-") == 5
    message = email.message(["equipo@example.com"])
    message.send()
    sent = mail.outbox[-1]
    assert sent.body == email.text
    assert sent.alternatives[0][1] == "text/html"
    assert "Los avisos por correo ya funcionan" in sent.alternatives[0][0]


def test_settled_notice_counts_people_outside_the_family(service, staff_user):
    pay(service, staff_user, "Laura Treviño")
    guest = services.add_guest(service, "Patricia Ríos", 2_000_000)
    services.record_manual_payment(service, guest, 2_000_000, "cash", "", staff_user)
    service.refresh_from_db()
    email = emails.service_notice(service, FuneralService.SETTLED)
    assert "reunidos entre 2 personas" in email.html
    assert "Patricia Ríos (no es de la familia)" in email.html
    assert "quienes la acompañaron" in email.html
