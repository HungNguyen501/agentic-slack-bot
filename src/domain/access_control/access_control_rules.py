"""Reading rules_v2.yaml and rendering the two data-platform config files an approval touches: the rule's entry (editing the file is
`rule_edits`) and service_principals.yaml (a fully regenerated snapshot).
"""
import yaml

from domain.access_control import rules_yaml
from domain.access_control.access_request_submission import VerifiedAccessRequest
from domain.access_control.errors import CheckUnavailableError


def rule_entries(content: str) -> list[dict]:
    """Every rule (a mapping with a `user_email`) in a rules_v2.yaml text, as parsed.

    Read from the parsed YAML, so quoted keys and values and flow-style entries count as much as plain ones.

    Raises:
        CheckUnavailableError: The text is not valid YAML, so what the rules say can't be told (an empty answer would read as "no rules").
    """
    mappings = _mappings(rules_yaml.load(content))
    return [m for m in mappings if m.get("user_email") is not None]


def rule_emails(content: str) -> set[str]:
    """Every user_email in a rules_v2.yaml text, lower-cased (the people who already have a rule).

    Raises:
        CheckUnavailableError: The text is not valid YAML, so who has a rule can't be told (an empty answer would read as "nobody").
    """
    return {str(m["user_email"]).strip().lower() for m in rule_entries(content)}


def _mappings(root: object) -> list[dict]:
    """Every mapping anywhere in a parsed YAML document, each once, walked without recursion (a deeply nested document can't overflow the stack)."""
    found = []
    seen: set[int] = set()
    pending = [root]
    while pending:
        node = pending.pop()
        if not isinstance(node, dict | list) or id(node) in seen:
            continue
        seen.add(id(node))
        if isinstance(node, dict):
            found.append(node)
            pending.extend(node.values())
        else:
            pending.extend(node)
    return found


def has_rule_for_principal(content: str, entry_text: str, email: str) -> bool:
    """Whether a rules file holds any rule for the same person and principal as an entry, whatever its other values (access value, display name).

    The conservative test for "was this entry's access merged?": a rule edited before the merge still grants access to that principal, so
    it counts as present. True also when a text can't be read, or the entry has no rule to look for: absence must be established, not assumed.
    """
    try:
        wanted = {_identity(rule) for rule in _rules_of(rules_yaml.load(entry_text), email)}
        present = {_identity(rule) for rule in _rules_of(rules_yaml.load(content), email)}
        return not wanted or bool(wanted & present)
    except CheckUnavailableError:
        return True


def _identity(rule: dict) -> tuple[str, str]:
    return str(rule.get("user_email", "")).strip().lower(), str(rule.get("principal", "")).strip()


def _rules_of(node: object, email: str) -> list[dict]:
    """Every mapping with this `user_email` (ignoring case and quotes) anywhere in a parsed rules file."""
    return [m for m in _mappings(node) if str(m.get("user_email", "")).strip().lower() == email.strip().lower()]


def _flow_list(values: list[str]) -> str:
    """A list of texts as `[a, b]`, a text YAML would read as something else (`true`, `123`) or split (`a,b`) double-quoted."""
    return "[" + ", ".join(rules_yaml.flow_item(value) for value in values) + "]"


def format_rules_entry(v: VerifiedAccessRequest) -> str:
    """Build one rules_v2.yaml list entry as plain text, matching the file's existing style (a value YAML would misread is double-quoted).

    Built with plain string formatting rather than a YAML dump so appending it produces a
    minimal diff — the rest of the (very large) file is never re-serialized.

    Args:
        v: The verified, approved access request.

    Returns:
        A text block (with a trailing newline) ready to append to the file's list of rules.
    """
    lists = {"groups": v.groups, "tags": v.tags}
    items = [(key, _flow_list(lists[key]) if key in lists else rules_yaml.block_value(value)) for key, value in v.field_items()]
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
