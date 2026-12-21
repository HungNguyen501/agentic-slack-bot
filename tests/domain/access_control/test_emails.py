import pytest

from domain.access_control.emails import parse_emails, service_principal_emails, service_principal_name, service_principal_names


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


@pytest.mark.parametrize(
    ("email", "emails"),
    [
        ("jane@example.com", {"jane@example.com", "svc-jane@example.com"}),
        ("svc-jane@example.com", {"svc-jane@example.com", "jane@example.com", "svc-svc-jane@example.com"}),
        ("JANE@Example.com", {"jane@example.com", "svc-jane@example.com"}),
    ],
    ids=["person", "prefixed", "letter-case"],
)
def test_the_emails_that_can_name_one_service_principal_are_the_ones_whose_names_overlap(email, emails):
    assert set(service_principal_emails(email)) == emails
    assert all(set(service_principal_names(other)) & set(service_principal_names(email.lower())) for other in service_principal_emails(email))


@pytest.mark.parametrize("email", ["jane@example.com", "svc-jane@example.com", "svc-svc-jane@example.com"])
def test_no_email_that_can_name_the_same_service_principal_is_left_out(email):
    universe = ["jane@example.com", "svc-jane@example.com", "svc-svc-jane@example.com", "svc-svc-svc-jane@example.com"]
    overlapping = {other for other in universe if set(service_principal_names(other)) & set(service_principal_names(email))}

    assert set(service_principal_emails(email)) & set(universe) == overlapping
