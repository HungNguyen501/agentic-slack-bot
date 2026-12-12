"""Parsing the data access form's free-text email field."""


def parse_emails(raw: str) -> list[str]:
    """Split a free-text user_emails field into a deduped list of individual emails.

    Args:
        raw: The submitted user_emails value — one email per line. Commas are not
            treated as separators; a comma on a line makes that line invalid (caught
            by validate_submission), not multiple emails.

    Returns:
        Stripped, non-empty emails in first-seen order, deduplicated case-insensitively
        (a repeated email typed twice shouldn't produce two separate requests).
    """
    seen = set()
    emails = []
    for line in (raw or "").split("\n"):
        email = line.strip()
        if email and email.lower() not in seen:
            seen.add(email.lower())
            emails.append(email)
    return emails
