import pytest

from api.access_request_view import FormField, build_access_request_view, build_form_fields, validate_submission
from domain.access_control.access_request_options import FormOptions

OPTIONS = FormOptions(
    locations_by_company={"Eaze": ["Eaze"], "Schwazze": ["SB - Boulder"]},
    market_codes=["CA", "CO"],
    company_keys=["eaze_com", "schwazze_com"],
    tags=["arches_sales", "transaction"],
)


def block(view, block_id):
    return next(b for b in view["blocks"] if b["block_id"] == block_id)


def values(options):
    return [o["value"] for o in options]


def test_the_data_driven_dropdowns_are_built_from_the_options():
    view = build_access_request_view("r", "{}", OPTIONS)

    groups = block(view, "allowed_value")["element"]["option_groups"]
    assert [g["label"]["text"] for g in groups] == ["Wildcard", "Eaze", "Schwazze", "Market codes"]
    assert values(groups[3]["options"]) == ["CA", "CO"]
    assert values(block(view, "scope_value")["element"]["options"]) == ["eaze_com", "schwazze_com"]
    assert values(block(view, "tags")["element"]["options"]) == ["arches_sales", "transaction"]


def test_the_form_keeps_its_fixed_fields_in_order():
    assert [f.block_id for f in build_form_fields(OPTIONS)] == [
        "ticket_id", "user_emails", "filter_column", "allowed_value", "scope_column", "scope_value", "principal_type", "groups", "tags",
    ]  # fmt: skip


def test_groups_render_in_the_given_order_even_when_two_share_a_label():
    field = FormField(block_id="x", label="X", groups=[("Same", ["a"]), ("Same", ["b"])])

    groups = field.to_block()["element"]["option_groups"]

    assert [(g["label"]["text"], values(g["options"])) for g in groups] == [("Same", ["a"]), ("Same", ["b"])]


def test_long_option_text_is_cut_for_display_but_the_value_stays_whole():
    long_value = "x" * 120

    option = FormField(block_id="x", label="X", options=[long_value]).to_block()["element"]["options"][0]

    assert option["value"] == long_value
    assert len(option["text"]["text"]) == 75


GOOD = {"ticket_id": "CENG-1689", "user_emails": "jane.doe@example.com"}


def test_a_valid_submission_has_no_errors():
    assert validate_submission(GOOD) == {}


@pytest.mark.parametrize(
    "email",
    [
        "Jacob.Ray@vireohealth.com)",
        "jane doe@example.com",
        "jane@example",
        "<jane@example.com>",
        "jane@@example.com",
        "jane@example.c",
        "jane@10.0.0.1",
        "jane@example.123",
    ],
)
def test_an_email_that_is_not_a_plain_address_is_refused_naming_it(email):
    errors = validate_submission({**GOOD, "user_emails": f"ok@example.com\n{email}"})

    assert set(errors) == {"user_emails"}
    assert email.lower() in errors["user_emails"]
    assert "ok@example.com" not in errors["user_emails"]


def test_plain_addresses_with_plus_dot_and_subdomains_are_accepted():
    assert validate_submission({**GOOD, "user_emails": "jane.doe+x@sub.example.co\nA_b-c@Example.COM"}) == {}


def test_a_service_principal_address_with_digits_in_its_last_label_is_accepted():
    assert validate_submission({**GOOD, "user_emails": "30hn4djipiup9ugubu2933o2rt@svc.100xteam"}) == {}


def test_a_comma_is_still_refused():
    assert "commas are not allowed" in validate_submission({**GOOD, "user_emails": "a@b.co, c@d.co"})["user_emails"]


@pytest.mark.parametrize("ticket", ["", "1689", "CENG", "CENG-", "CENG-12a"])
def test_a_ticket_id_that_is_not_a_linear_id_is_refused(ticket):
    assert list(validate_submission({**GOOD, "ticket_id": ticket})) == ["ticket_id"]


@pytest.mark.parametrize("ticket", ["CENG - 1689", "ceng-1689"])
def test_a_ticket_id_typed_with_spaces_or_lower_case_is_accepted(ticket):
    assert validate_submission({**GOOD, "ticket_id": ticket}) == {}


def test_a_missing_ticket_id_and_a_bad_email_are_both_reported():
    assert set(validate_submission({"user_emails": "nope"})) == {"ticket_id", "user_emails"}
