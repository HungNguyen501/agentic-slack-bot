import pytest

from domain.access_control.ticket_ids import normalise_ticket_id


@pytest.mark.parametrize(
    "raw, expected",
    [("CENG-1689", "CENG-1689"), ("CENG - 1689", "CENG-1689"), ("ceng-1689", "CENG-1689"), ("  Ceng -1689 ", "CENG-1689"), ("A1-7", "A1-7")],
)
def test_normalise_ticket_id_accepts_linear_ids_typed_in_a_few_ways(raw, expected):
    assert normalise_ticket_id(raw) == expected


@pytest.mark.parametrize("raw", ["", None, "1689", "CENG", "CENG-", "CENG-12a", "C-1", "1ENG-5", "CENG_1689", "CENG-1689 and more", "TOOLONGKEYXX-1"])
def test_normalise_ticket_id_rejects_anything_else(raw):
    assert normalise_ticket_id(raw) is None
