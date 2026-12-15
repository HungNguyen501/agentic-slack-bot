"""What the review model reads and what it may say about a submitted data access request. Pure, no I/O.

What counts as abnormal or incorrect is not decided here: it is the text of the `access-request-review` agent skill (see `review_instructions`).
This module only gathers the facts the model is shown and bounds its answer, so a model that is wrong, or told what to do by a crafted value,
can only put a short line of plain text in front of a reviewer.
"""
import json
from collections import Counter

from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import CheckUnavailableError

_SEPARATOR = "\n---\n"
_TEXT_MAX = 150
_LIST_MAX = 20
_REFERENCE_MAX = 300
_USUAL_MAX = 15
_RULE_FIELDS = ("filter_column", "allowed_value", "scope_column", "scope_value", "principal_type")


def review_instructions(skill_body: str) -> str:
    """The part of the skill the model is given: what follows its first `---` line (the text above it is for the people who edit the skill).

    Raises:
        CheckUnavailableError: The skill has no such line or nothing after it.
    """
    _, found, instructions = skill_body.partition(_SEPARATOR)
    if not found or not instructions.strip():
        raise CheckUnavailableError("the review skill has no instructions after its `---` line")
    return instructions.strip()


def _text(value: object) -> str:
    return str(value).strip()[:_TEXT_MAX] if value is not None else ""


def _items(value: object) -> list[str]:
    """The entries of a rule's `groups` / `tags`: a YAML list, or text written as `[a, b]`."""
    if isinstance(value, list):
        raw = value
    else:
        raw = value.strip("[] ").split(",") if isinstance(value, str) else []
    return [item for item in (_text(entry) for entry in raw) if item][:_LIST_MAX]


def _rule_view(rule: dict) -> dict:
    return {
        "user_email": _text(rule.get("user_email")).lower(),
        **{key: _text(rule.get(key)) for key in _RULE_FIELDS},
        "groups": _items(rule.get("groups")),
        "tags": _items(rule.get("tags")),
    }


def _usual(rules: list[dict]) -> dict[str, dict[str, int]]:
    """How often each filter column, tag and group appears across these rules (the company's convention, whatever the sample shows)."""
    columns = Counter(column for rule in rules if (column := _text(rule.get("filter_column"))))
    tags = Counter(tag for rule in rules for tag in _items(rule.get("tags")))
    groups = Counter(group for rule in rules for group in _items(rule.get("groups")))
    return {
        "filter_column": dict(columns.most_common(_USUAL_MAX)),
        "tags": dict(tags.most_common(_USUAL_MAX)),
        "groups": dict(groups.most_common(_USUAL_MAX)),
    }


def _company(scope_value: str, location_rows: list[dict], tag_rows: list[dict]) -> dict:
    rows = [row for row in location_rows if _text(row.get("company_key")) == scope_value]
    return {
        "known": bool(rows),
        "locations": sorted({_text(row.get("location")) for row in rows} - {""})[:_REFERENCE_MAX],
        "market_codes": sorted({_text(row.get("location_market")) for row in rows} - {""})[:_REFERENCE_MAX],
        "all_tags": sorted({_text(row.get("tag_name")) for row in tag_rows} - {""})[:_REFERENCE_MAX],
    }


def build_review_input(fields: dict, emails: list[str], rules: list[dict], location_rows: list[dict], tag_rows: list[dict]) -> str:
    """The JSON the model reviews: the shared fields of the submission, each person's own rules, the company's reference data and a sample of
    the company's other rules with how often each filter column, tag and group appears across all of them. Values are data in a JSON document,
    each cut to a bounded length; nothing is concatenated into the instructions."""
    configs = AccessControlConfigs
    scope_value = _text(fields.get("scope_value"))
    views = [_rule_view(rule) for rule in rules]
    # Other people's rules are sent without their email: the review needs the convention, not who has it.
    company_rules = [
        {key: value for key, value in view.items() if key != "user_email"}
        for view, rule in zip(views, rules, strict=True)
        if _text(rule.get("scope_value")) == scope_value and view["user_email"] not in emails
    ]
    shared = {
        **{key: _text(fields.get(key)) for key in _RULE_FIELDS},
        "groups": _items(fields.get("groups")),
        "tags": _items(fields.get("tags")),
    }
    requests = []
    for email in emails:
        own = [view for view in views if view["user_email"] == email]
        requests.append({"user_email": email, "existing_rules": own[: configs.REVIEW_PERSON_RULES_MAX], "existing_rules_total": len(own)})
    return json.dumps(
        {
            "requests": requests,
            "shared": shared,
            "company": _company(scope_value, location_rows, tag_rows),
            "company_rules": company_rules[: configs.REVIEW_COMPANY_RULES_MAX],
            "company_rules_total": len(company_rules),
            "usual": _usual([rule for rule in rules if _text(rule.get("scope_value")) == scope_value]),
        }
    )


def _clean_note(note: object) -> str:
    """One line of plain text: no angle brackets (Slack's mention and link syntax), whitespace collapsed, cut at the note limit."""
    text = " ".join(str(note).replace("<", "").replace(">", "").split())
    limit = AccessControlConfigs.REVIEW_NOTE_MAX_CHARS
    return text if len(text) <= limit else text[: limit - 1] + "…"


def parse_review(answer: object, emails: list[str]) -> dict[str, list[str]]:
    """Each requested email's notes from the model's answer, cleaned and bounded. An email the model did not review is left out (it was not
    checked, which is not the same as having nothing to report), and an email it invented is ignored.

    Raises:
        CheckUnavailableError: The answer is not the `{"reviews": [{"user_email", "notes"}]}` shape.
    """
    reviews = answer.get("reviews") if isinstance(answer, dict) else None
    if not isinstance(reviews, list):
        raise CheckUnavailableError("the review answer has no `reviews` list")
    notes: dict[str, list[str]] = {}
    for review in reviews:
        if not isinstance(review, dict) or not isinstance(review.get("notes"), list):
            continue
        email = _text(review.get("user_email")).lower()
        if email in emails:
            cleaned = [note for note in (_clean_note(note) for note in review["notes"] if isinstance(note, str)) if note]
            notes[email] = [*notes.get(email, []), *cleaned][: AccessControlConfigs.REVIEW_MAX_NOTES]
    return notes
