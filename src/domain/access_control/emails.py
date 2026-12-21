"""Parsing the data access form's free-text email field, and the service principal name an email gives."""
from domain.access_control.configs import AccessControlConfigs


def service_principal_name(email: str) -> str:
    """The display name of the service principal for an email: `svc-<email>`, or the email itself when it already starts with `svc-` (the
    prefix is not doubled)."""
    prefix = AccessControlConfigs.SERVICE_PRINCIPAL_PREFIX
    return email if email.startswith(prefix) else f"{prefix}{email}"


def service_principal_names(email: str) -> tuple[str, ...]:
    """Every display name that counts as the service principal of an email, the one `service_principal_name` gives first: also `svc-<email>`
    for an email that starts with `svc-` (principals made before the prefix stopped being doubled) and the email as it is."""
    names = (service_principal_name(email), f"{AccessControlConfigs.SERVICE_PRINCIPAL_PREFIX}{email}", email)
    return tuple(dict.fromkeys(names))


def service_principal_emails(email: str) -> tuple[str, ...]:
    """Every email (lower-cased) whose service principal can be the one of this email: those that share a name with it in
    `service_principal_names` (`a@x`, `svc-a@x` and `svc-svc-a@x` can all name the principal `svc-a@x` or `svc-svc-a@x`)."""
    prefix = AccessControlConfigs.SERVICE_PRINCIPAL_PREFIX
    candidates = [form for name in service_principal_names(email.lower()) for form in (name, name.removeprefix(prefix))]
    return tuple(dict.fromkeys(candidates))


def parse_emails(raw: str) -> list[str]:
    """Split a free-text user_emails field into a deduped list of individual emails.

    Args:
        raw: The submitted user_emails value — one email per line. Commas are not
            treated as separators; a comma on a line makes that line invalid (caught
            by validate_submission), not multiple emails.

    Returns:
        Stripped, lower-cased, non-empty emails in first-seen order, deduplicated (a repeated
        email typed twice, in any letter case, shouldn't produce two separate requests, and the
        service principal name, the rule and the existing-rule comparison all use one spelling).
    """
    seen = set()
    emails = []
    for line in (raw or "").split("\n"):
        email = line.strip().lower()
        if email and email not in seen:
            seen.add(email)
            emails.append(email)
    return emails
