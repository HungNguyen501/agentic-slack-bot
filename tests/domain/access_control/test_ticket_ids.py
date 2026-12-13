import pytest

from domain.access_control.ticket_ids import normalise_ticket_id


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("CENG-1689", "CENG-1689"),
        ("CENG - 1689", "CENG-1689"),
        ("ceng-1689", "CENG-1689"),
        ("  Ceng -1689 ", "CENG-1689"),
        ("A1-7", "A1-7"),
        ("CENG-0123", "CENG-123"),
        ("CENG-00", "CENG-0"),
    ],
)
def test_normalise_ticket_id_accepts_linear_ids_typed_in_a_few_ways(raw, expected):
    assert normalise_ticket_id(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["", None, "1689", "CENG", "CENG-", "CENG-12a", "C-1", "1ENG-5", "CENG_1689", "CENG-1689 and more", "TOOLONGKEYXX-1"],
)
def test_normalise_ticket_id_rejects_anything_else(raw):
    assert normalise_ticket_id(raw) is None


@pytest.mark.parametrize("raw", ["CENG-١٢٣", "CENG-１２３", "CENG-1234567890"], ids=["arabic-indic-digits", "fullwidth-digits", "ten-digits"])
def test_normalise_ticket_id_rejects_digits_that_are_not_ascii_and_numbers_that_are_too_long(raw):
    assert normalise_ticket_id(raw) is None
