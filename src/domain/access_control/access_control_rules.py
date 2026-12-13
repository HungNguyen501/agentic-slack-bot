"""Renders the two data-platform config files a service-principal request approval touches:
rules_v2.yaml (an appended row) and service_principals.yaml (a fully regenerated snapshot).
"""
import re

import yaml

from domain.access_control.access_request_submission import VerifiedAccessRequest


def rule_emails(content: str) -> set[str]:
    """Every user_email in a rules_v2.yaml text, lower-cased (the people who already have a rule)."""
    found = re.findall(r"^\s*(?:-\s+)?user_email:\s*(\S+)", content, flags=re.MULTILINE)
    return {email.strip("'\"").lower() for email in found}


def remove_rules_entry(content: str, entry_text: str) -> str:
    """Return a rules_v2.yaml text without one entry: the inverse of appending `format_rules_entry`.

    Args:
        content: The file's text.
        entry_text: The exact entry text that was appended (with its trailing newline).

    Returns:
        The text with that block removed and nothing else changed, or `content` unchanged when the block is not there (a retry).
    """
    return content.replace(entry_text, "", 1)


def rule_present(content: str, entry_text: str) -> bool:
    """Whether the file still holds the rule an entry describes, whatever its formatting (quotes, spacing, key order).

    Compares what the YAML means, not its text. A file that can't be read as YAML counts as holding it: absence can't be verified.
    """
    try:
        wanted = yaml.safe_load(entry_text)[0]
        return _contains(yaml.safe_load(content), wanted)
    except (yaml.YAMLError, IndexError, KeyError, TypeError):
        return True


def _contains(node: object, wanted: dict) -> bool:
    if isinstance(node, dict):
        return all(key in node and node[key] == value for key, value in wanted.items()) or any(_contains(child, wanted) for child in node.values())
    if isinstance(node, list):
        return any(_contains(child, wanted) for child in node)
    return False


def format_rules_entry(v: VerifiedAccessRequest) -> str:
    """Build one rules_v2.yaml list entry as plain text, matching the file's existing style.

    Built with plain string formatting rather than a YAML dump so appending it produces a
    minimal diff — the rest of the (very large) file is never re-serialized.

    Args:
        v: The verified, approved access request.

    Returns:
        A text block (with a trailing newline) ready to append to the file's list of rules.
    """
    items = v.field_items()
    lines = [f"  - {items[0][0]}: {items[0][1]}"] + [f"    {key}: {value}" for key, value in items[1:]]
    return "\n".join(lines) + "\n"


def format_service_principals_snapshot(service_principals: list[dict]) -> str:
    """Render every workspace service principal as service_principals.yaml's full content.

    Args:
        service_principals: Raw SCIM ServicePrincipal resources, as returned by
            service.access_control.service_principals.list_service_principals().

    Returns:
        The complete new file content (alphabetical keys, groups sorted by display name),
        matching the existing generator's style exactly.
    """
    records = [
        {
            "active": sp.get("active", True),
            "applicationId": sp.get("applicationId"),
            "displayName": sp.get("displayName"),
            **({"entitlements": sp["entitlements"]} if sp.get("entitlements") else {}),
            "groups": sorted(
                [
                    {"$ref": g.get("$ref"), "display": g.get("display"), "type": g.get("type"), "value": g.get("value")}
                    for g in sp.get("groups", [])
                ],
                key=lambda g: g["display"],
            ),
            "id": sp.get("id"),
        }
        for sp in service_principals
    ]
    return yaml.dump(records, sort_keys=True, default_flow_style=False)
