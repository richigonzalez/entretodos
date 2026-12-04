import pytest

from funerals import domain
from funerals.domain import Member, compute_shares, next_status, split_overflow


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


def test_whoever_gave_anything_keeps_their_suggestion_and_a_shortfall_is_not_pushed_onto_others():
    m = [Member(0, True, current_share_cents=500), Member(1, False, paid_cents=200, current_share_cents=500), Member(2, False)]
    shares = compute_shares(1500, m, collected_cents=200)
    assert shares == {0: 500, 1: 500, 2: 500}, "nobody is suggested more because someone gave less"


def test_giving_more_than_suggested_lowers_what_is_suggested_to_the_rest():
    m = [Member(0, True), Member(1, False, paid_cents=800, current_share_cents=500), Member(2, False)]
    assert compute_shares(1500, m, collected_cents=800) == {0: 350, 1: 500, 2: 350}


def test_money_from_outside_the_family_lowers_every_open_suggestion():
    assert compute_shares(1500, members(3), collected_cents=600) == {0: 300, 1: 300, 2: 300}
    assert compute_shares(1500, members(3), collected_cents=1500) == {0: 0, 1: 0, 2: 0}


def test_excused_members_are_suggested_nothing_and_keep_what_they_gave():
    m = [Member(0, True), Member(1, False, excused=True, paid_cents=200), Member(2, False, excused=True)]
    assert compute_shares(1000, m, collected_cents=200) == {0: 800, 1: 200, 2: 0}


def test_total_grows_after_everyone_gave_nobody_is_assigned_the_difference():
    m = [Member(0, True, paid_cents=500, current_share_cents=500), Member(1, False, paid_cents=500, current_share_cents=500)]
    assert compute_shares(1200, m, collected_cents=1000) == {0: 500, 1: 500}


def test_custom_suggestions_coordinator_gets_the_rest():
    m = [
        Member(0, True),
        Member(1, False, custom_share_cents=3000),
        Member(2, False, custom_share_cents=2000),
        Member(3, False, excused=True, custom_share_cents=9999, paid_cents=100),
    ]
    shares = compute_shares(10_000, m, "custom", collected_cents=100)
    assert shares == {0: 4950, 1: 2970, 2: 1980, 3: 100}, "the excused relative's $1 lowers everyone else a little"


def test_custom_suggestions_shrink_in_proportion_when_money_arrives():
    m = [Member(0, True), Member(1, False, custom_share_cents=6000), Member(2, False, custom_share_cents=2000)]
    shares = compute_shares(10_000, m, "custom", collected_cents=5000)
    assert shares == {0: 1000, 1: 3000, 2: 1000}
    assert sum(shares.values()) == 5000


def test_custom_split_never_negative_for_coordinator():
    m = [Member(0, True), Member(1, False, custom_share_cents=9000)]
    assert compute_shares(5000, m, "custom")[0] == 0


def test_shares_empty_and_overpaid():
    assert compute_shares(1000, []) == {}
    m = [Member(0, True, excused=True, paid_cents=2000), Member(1, False)]
    assert compute_shares(1000, m, collected_cents=1000) == {0: 2000, 1: 0}


@pytest.mark.parametrize(
    ("amount", "collected_before", "total", "expected"),
    [(500, 0, 1000, (500, 0)), (700, 500, 1000, (500, 200)), (300, 1000, 1000, (0, 300)), (1000, 0, 1000, (1000, 0))],
)
def test_split_overflow(amount, collected_before, total, expected):
    assert split_overflow(amount, collected_before, total) == expected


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
