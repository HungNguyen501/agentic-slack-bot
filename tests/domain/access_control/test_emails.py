import pytest

from domain.access_control.emails import parse_emails, service_principal_name, service_principal_names


def test_parse_emails_lowercases_and_keeps_first_seen_order():
    assert parse_emails("Jane.Doe@Example.com\nbob@example.com") == ["jane.doe@example.com", "bob@example.com"]


def test_parse_emails_counts_the_same_address_in_two_letter_cases_once():
    assert parse_emails("Jane.Doe@Example.com\njane.doe@example.com\n JANE.DOE@EXAMPLE.COM ") == ["jane.doe@example.com"]


def test_parse_emails_drops_blank_lines_and_handles_none():
    assert parse_emails("\n a@b.co \n\n") == ["a@b.co"]
    assert parse_emails(None) == []


@pytest.mark.parametrize(
    ("email", "name"),
    [("jane@example.com", "svc-jane@example.com"), ("svc-jane@example.com", "svc-jane@example.com"), ("svc@example.com", "svc-svc@example.com")],
    ids=["person", "already-prefixed", "svc-only-in-the-domain-side"],
)
def test_the_service_principal_name_does_not_double_the_svc_prefix(email, name):
    assert service_principal_name(email) == name


@pytest.mark.parametrize(
    ("email", "names"),
    [
        ("jane@example.com", ("svc-jane@example.com", "jane@example.com")),
        ("svc-jane@example.com", ("svc-jane@example.com", "svc-svc-jane@example.com")),
    ],
    ids=["person", "already-prefixed"],
)
def test_the_names_of_a_service_principal_start_with_the_one_a_new_principal_gets(email, names):
    assert service_principal_names(email) == names
