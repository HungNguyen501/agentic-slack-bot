from domain.access_control.emails import parse_emails


def test_parse_emails_lowercases_and_keeps_first_seen_order():
    assert parse_emails("Jane.Doe@Example.com\nbob@example.com") == ["jane.doe@example.com", "bob@example.com"]


def test_parse_emails_counts_the_same_address_in_two_letter_cases_once():
    assert parse_emails("Jane.Doe@Example.com\njane.doe@example.com\n JANE.DOE@EXAMPLE.COM ") == ["jane.doe@example.com"]


def test_parse_emails_drops_blank_lines_and_handles_none():
    assert parse_emails("\n a@b.co \n\n") == ["a@b.co"]
    assert parse_emails(None) == []
