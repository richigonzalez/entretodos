import pytest

from funerals import domain
from funerals.domain import Member, allocate, compute_shares, next_status


@pytest.mark.parametrize(
    ("text", "cents"),
    [("24000", 2_400_000), ("$24,000.50", 2_400_050), ("0.01", 1), ("1,499.9", 149_990), (" 35000 MXN", 3_500_000)],
)
def test_parse_mxn(text, cents):
    assert domain.parse_mxn(text) == cents


@pytest.mark.parametrize("text", ["", "abc", "-5", "1.234", "1e3"])
def test_parse_mxn_rejects(text):
    with pytest.raises(domain.InvalidAmount):
        domain.parse_mxn(text)


def test_format_mxn():
    assert domain.format_mxn(2_400_050) == "$24,000.50"
    assert domain.format_mxn(5) == "$0.05"
    assert domain.format_mxn(-150) == "-$1.50"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("614 123 4567", "6141234567"),
        ("+52 1 614 123 4567", "6141234567"),
        ("52-614-123-4567", "6141234567"),
        ("12345", None),
        ("0141234567", None),
    ],
)
def test_normalize_phone(text, expected):
    assert domain.normalize_phone(text) == expected


def test_concept_is_short_safe_and_private():
    value = domain.concept("Funeraria Ñandú y Asociados del Centro Histórico", "SA-0042")
    assert len(value) <= 40
    assert value.endswith("Serv SA-0042")
    assert value.isascii()
    assert domain.concept("", "1") == "Serv 1"


def test_num_ref_and_deposit():
    assert domain.num_ref(42) == "42"
    assert domain.num_ref(10_000_000) == "1"
    assert domain.deposit_from_pct(2_400_000, 30) == 720_000
    assert domain.deposit_from_pct(100, 150) == 100


def members(n, coordinator=0, **overrides):
    return [Member(id=i, is_coordinator=i == coordinator, **overrides.get(i, {})) for i in range(n)]


def test_equal_split_gives_leftover_cents_to_coordinator():
    shares = compute_shares(1000, members(3, coordinator=2))
    assert shares == {0: 333, 1: 333, 2: 334}
    assert sum(shares.values()) == 1000


def test_equal_split_respects_fully_paid_members():
    m = [
        Member(0, True, paid_cents=0, current_share_cents=500),
        Member(1, False, paid_cents=500, current_share_cents=500),
        Member(2, False, paid_cents=100, current_share_cents=500),
    ]
    shares = compute_shares(2100, m)  # total grew by 600
    assert shares[1] == 500, "fully paid member is not charged more"
    assert shares[0] + shares[2] == 1600
    assert shares == {0: 800, 1: 500, 2: 800}


def test_excused_members_owe_only_what_they_paid():
    m = [Member(0, True), Member(1, False, excused=True, paid_cents=200), Member(2, False, excused=True)]
    assert compute_shares(1000, m) == {0: 800, 1: 200, 2: 0}


def test_everyone_paid_and_total_grew_goes_to_coordinator():
    m = [Member(0, True, paid_cents=500, current_share_cents=500), Member(1, False, paid_cents=500, current_share_cents=500)]
    assert compute_shares(1200, m) == {0: 700, 1: 500}


def test_custom_split_coordinator_absorbs_difference():
    m = [
        Member(0, True),
        Member(1, False, custom_share_cents=3000),
        Member(2, False, custom_share_cents=2000),
        Member(3, False, excused=True, custom_share_cents=9999, paid_cents=100),
    ]
    shares = compute_shares(10_000, m, "custom")
    assert shares == {0: 4900, 1: 3000, 2: 2000, 3: 100}


def test_custom_split_never_negative_for_coordinator():
    m = [Member(0, True), Member(1, False, custom_share_cents=9000)]
    assert compute_shares(5000, m, "custom")[0] == 0


def test_shares_empty_and_overpaid():
    assert compute_shares(1000, []) == {}
    m = [Member(0, True, excused=True, paid_cents=2000), Member(1, False)]
    assert compute_shares(1000, m) == {0: 2000, 1: 0}


@pytest.mark.parametrize(
    ("amount", "share", "applied_before", "expected"),
    [(500, 500, 0, (500, 0)), (700, 500, 0, (500, 200)), (300, 500, 0, (300, 0)), (300, 500, 400, (100, 200)), (100, 500, 500, (0, 100))],
)
def test_allocate(amount, share, applied_before, expected):
    assert allocate(amount, share, applied_before) == expected


@pytest.mark.parametrize(
    ("current", "total", "deposit", "paid", "expected"),
    [
        ("draft", 1000, 300, 0, "draft"),
        ("draft", 1000, 300, 100, "collecting"),
        ("collecting", 1000, 300, 299, "collecting"),
        ("collecting", 1000, 300, 300, "confirmed"),
        ("confirmed", 1000, 300, 999, "confirmed"),
        ("confirmed", 1000, 300, 1000, "settled"),
        ("settled", 1200, 300, 1000, "confirmed"),
        ("cancelled", 1000, 300, 1000, "cancelled"),
        ("collecting", 1000, 0, 0, "collecting"),
    ],
)
def test_next_status(current, total, deposit, paid, expected):
    assert next_status(current, total, deposit, paid) == expected


def test_parse_people():
    text = "Ana López, Hija, 614 123 4567\nBeto, 55 1234 5678\n\nCarla Ruiz\n , sin nombre"
    assert domain.parse_people(text) == [
        ("Ana López", "Hija", "6141234567"),
        ("Beto", "", "5512345678"),
        ("Carla Ruiz", "", ""),
    ]


@pytest.mark.parametrize(
    ("name", "expected"),
    [("Funerales San Ángel", "FS"), ("Capillas de la Paz", "CP"), ("Ñu", "N"), ("", "ET"), ("123", "ET")],
)
def test_folio_prefix(name, expected):
    assert domain.folio_prefix(name) == expected


def test_parse_line_items_allows_thousands_separators():
    text = "Arreglo floral, 3,500\n\nEsquela, 2da edición, 1200.50\nCafé: $800 MXN"
    assert domain.parse_line_items(text) == [("Arreglo floral", 350_000), ("Esquela, 2da edición", 120_050), ("Café", 80_000)]


@pytest.mark.parametrize("text", ["Flores, mucho", "3500", ", 100", "Flores, 0"])
def test_parse_line_items_rejects(text):
    with pytest.raises(domain.InvalidLine):
        domain.parse_line_items(text)
