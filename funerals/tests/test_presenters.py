from urllib.parse import parse_qs, urlparse

import pytest

from funerals import presenters, services
from funerals.crypto import decrypt, encrypt
from funerals.models import FuneralService

pytestmark = pytest.mark.django_db


def test_progress_math():
    p = presenters.Progress(total_cents=1000, paid_cents=350, deposit_cents=300)
    assert (p.pct, p.deposit_pct, p.deposit_met, p.pending_cents, p.deposit_missing_cents) == (35, 30, True, 650, 0)
    empty = presenters.Progress(0, 0, 0)
    assert (empty.pct, empty.deposit_pct, empty.deposit_met) == (0, 0, False)
    assert presenters.Progress(100, 500, 10).pct == 100


def test_contributor_rows_states(service, pey, staff_user):
    laura, jorge, marta = (service.contributors.get(name=n) for n in ("Laura Treviño", "Jorge Treviño", "Marta Garza"))
    services.record_manual_payment(service, laura, laura.share_cents, "cash", "", staff_user)
    services.record_manual_payment(service, marta, 1000, "cash", "", staff_user)
    services.request_push(jorge, "Andrea")
    states = {row.contributor.name: row.state for row in presenters.contributor_rows(service)}
    assert states == {"Laura Treviño": "paid", "Jorge Treviño": "waiting", "Marta Garza": "paid"}, "any amount lights the candle"
    tomas = services.add_contributor(service, "Tomás Garza", "sobrino")
    services.set_excused(tomas, True, "Andrea")
    rows = {row.contributor.name: row for row in presenters.contributor_rows(service)}
    assert rows["Tomás Garza"].state == "excused"
    assert rows["Tomás Garza"].state_label == "Sin monto sugerido"
    assert rows["Marta Garza"].state_label == "Cooperó"


def test_a_qr_that_was_only_shown_is_not_a_request_sent(service, pey):
    jorge = service.contributors.get(name="Jorge Treviño")
    services.request_qr(service, "aportante", contributor=jorge)
    rows = {row.contributor.name: row for row in presenters.contributor_rows(service)}
    assert rows["Jorge Treviño"].state == "pending", "opening a QR and not paying must not hide them for days"


def test_old_activity_lines_are_reworded():
    import importlib

    reword = importlib.import_module("funerals.migrations.0012_reword_activity").reword
    assert reword("Elena Ruiz queda sin parte asignada.") == "A Elena Ruiz ya no se le sugiere un monto."
    assert reword("Elena Ruiz vuelve a tener parte asignada.") == "A Elena Ruiz se le vuelve a sugerir un monto."
    assert reword("Rodrigo Ruiz pagó $2,500.00 ($500.00 de más).") == "Rodrigo Ruiz cooperó con $2,500.00."
    assert reword("Marta Garza pagó $5,250.00.") == "Marta Garza cooperó con $5,250.00."
    assert reword("Se volvió a dividir en partes iguales.") == "Se volvió a sugerir lo mismo a todos."
    assert reword("Llegó un pago de $100.00 sin asignar a nadie.") == "Llegó un pago de $100.00 sin asignar a nadie."


def test_settled_activity_lines_say_cubierto():
    import importlib

    reword = importlib.import_module("funerals.migrations.0013_reword_settled_activity").reword
    assert reword("El servicio quedó liquidado.") == "El servicio quedó cubierto."
    assert (
        reword("Nueva ronda de prueba por $12.00: la anterior quedó liquidada.")
        == "Nueva ronda de prueba por $12.00: la anterior quedó cubierta."
    )
    assert reword("Laura Treviño cooperó con $1.00.") == "Laura Treviño cooperó con $1.00."


def test_pending_label_does_not_single_anyone_out(service):
    rows = presenters.contributor_rows(service)
    labels = {row.state_label for row in rows}
    assert "Pendiente" not in labels
    assert "Aún no coopera" in labels


def test_share_message_and_whatsapp_url(service):
    jorge = service.contributors.get(name="Jorge Treviño")
    text = presenters.share_message(jorge, "https://x.test/a/tok/")
    assert text.startswith("Hola Jorge.")
    assert "$10,000.00" in text
    url = presenters.whatsapp_url(text, "5500000002")
    parsed = urlparse(url)
    assert parsed.netloc == "wa.me"
    assert parsed.path == "/525500000002"
    assert parse_qs(parsed.query)["text"] == [text]
    assert presenters.whatsapp_url("hola", "123").startswith("https://wa.me/?text=")


def test_qr_svg_is_inline_and_sizeable():
    svg = presenters.qr_svg('{"TYP":19}', 'QR "CoDi"')
    assert svg.startswith("<svg ")
    assert 'width="' not in svg.split(">")[0]
    assert 'role="img"' in svg
    assert "&quot;CoDi&quot;" in svg


def test_receipt_pdf(service, staff_user):
    jorge = service.contributors.get(name="Jorge Treviño")
    payment = services.record_manual_payment(service, jorge, 1_000_000, "transfer", "SPEI ñandú — 1", staff_user)
    pdf = presenters.receipt_pdf(payment)
    assert pdf.startswith(b"%PDF")
    assert len(pdf) > 1000


def test_field_encryption_round_trip_and_tamper():
    token = encrypt("5500000002")
    assert "5500000002" not in token
    assert decrypt(token) == "5500000002"
    assert decrypt(token[:-4] + "AAAA") == ""
    assert decrypt("") == ""


def test_seed_demo_is_idempotent(db, capsys):
    from django.core.management import call_command

    call_command("seed_demo")
    call_command("seed_demo")
    assert "ya existe" in capsys.readouterr().out
    call_command("seed_demo", "--reset")
    demo = FuneralService.objects.get(family_token="demo-familia")
    assert demo.status == FuneralService.CONFIRMED
    assert demo.contributors.get(token="demo-aportacion").pending_cents > 0
    assert FuneralService.objects.filter(status=FuneralService.SETTLED).count() == 2
    assert FuneralService.objects.filter(status=FuneralService.CANCELLED).count() == 1
    assert set(FuneralService.objects.values_list("status", flat=True)) == {"draft", "collecting", "confirmed", "settled", "cancelled"}
