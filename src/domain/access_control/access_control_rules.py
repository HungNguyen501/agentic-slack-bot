"""Renders the two data-platform config files a service-principal request approval touches:
rules_v2.yaml (an appended row) and service_principals.yaml (a fully regenerated snapshot).
"""
import yaml

from domain.access_control.access_request_submission import VerifiedAccessRequest
from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import CheckUnavailableError

# The C parser when libyaml is there: the rules file is large and read on every approval, cancel and submission.
_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
# A text that is not YAML, or is nested so deeply that parsing it overflows the stack.
_UNREADABLE = (yaml.YAMLError, RecursionError)


def _load(text: str) -> object:
    """Parse a rules text as YAML, refusing aliases: a generated rules file has no use for them, and one that refers to itself (`rules: &r [*r]`)
    or fans out would make every walk of the parsed document follow it for ever.

    Raises:
        yaml.YAMLError: The text is not YAML, uses an alias, or nests collections deeper than `RULES_MAX_NESTING`. Libyaml's loader can crash
            the whole process on a document nested tens of thousands of levels deep, so the depth is counted on the parser's events, which
            take no stack however deep the text goes, and the text is refused before the loader sees it. (Counting brackets or indentation
            would miss `- - - value`, nested block sequences on one line.)
    """
    depth = 0
    for event in yaml.parse(text, Loader=_LOADER):
        if isinstance(event, yaml.AliasEvent):
            raise yaml.YAMLError("aliases are not supported in a rules file")
        if isinstance(event, yaml.SequenceStartEvent | yaml.MappingStartEvent):
            depth += 1
            if depth > AccessControlConfigs.RULES_MAX_NESTING:
                raise yaml.YAMLError("the rules file is nested too deeply")
        elif isinstance(event, yaml.SequenceEndEvent | yaml.MappingEndEvent):
            depth -= 1
    try:
        return yaml.load(text, Loader=_LOADER)
    except (ValueError, OverflowError) as exc:
        # The constructors of typed scalars (a date such as 2026-13-01, a huge float) raise these rather than a YAMLError.
        raise yaml.YAMLError(f"a value of the rules file can't be read: {exc}") from exc


def rule_entries(content: str) -> list[dict]:
    """Every rule (a mapping with a `user_email`) in a rules_v2.yaml text, as parsed.

    Read from the parsed YAML, so quoted keys and values and flow-style entries count as much as plain ones.

    Raises:
        CheckUnavailableError: The text is not valid YAML, so what the rules say can't be told (an empty answer would read as "no rules").
    """
    try:
        mappings = _mappings(_load(content))
    except _UNREADABLE as exc:
        raise CheckUnavailableError("the rules file is not valid YAML") from exc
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


def remove_rules_entry(content: str, entry_text: str) -> str:
    """Return a rules_v2.yaml text without one entry: the inverse of appending `format_rules_entry`.

    Args:
        content: The file's text.
        entry_text: The exact entry text that was appended (with its trailing newline).

    Returns:
        The text with every copy of that block removed (someone may have duplicated it while editing the pull request) and nothing else
        changed. `content` is returned unchanged when:
        - the block is not there (a retry);
        - the file can't be parsed;
        - what was cut was not exactly that many rules of the parsed file (an entry-shaped line in a literal scalar);
        - a match is not the whole of an entry: it starts mid-line, or more lines of the same list item follow (a key added by hand, even after
          blank or comment lines), which would leave a fragment behind that breaks the file.
    """
    result = content
    start = 0
    removed = 0
    while (index := result.find(entry_text, start)) != -1:
        end = index + len(entry_text)
        if (index == 0 or result[index - 1] == "\n") and not _continues_item(result[end:]):
            result = result[:index] + result[end:]
            removed += 1
            start = index
        else:
            start = index + 1
    return result if removed and _removed_only_rules(content, result, removed) else content


def _removed_only_rules(before: str, after: str, removed: int) -> bool:
    """Whether the text removed from `before` was exactly `removed` rules. Lines and indentation do not say what YAML a text is part of: an
    entry-shaped line inside a literal scalar matches as well as a real one, and removing it would change a value that is not a rule. Each rule
    removed takes one mapping with a `user_email` out of the document, so any other count means something else was cut."""
    try:
        return _rule_count(before) - _rule_count(after) == removed
    except _UNREADABLE:
        return False


def _rule_count(text: str) -> int:
    return sum(1 for mapping in _mappings(_load(text)) if "user_email" in mapping)


def _continues_item(rest: str) -> bool:
    """Whether the next line with content (blank and comment lines skipped) is indented like a key of the list item just before it."""
    following = next((line for line in rest.splitlines() if line.strip() and not line.lstrip().startswith("#")), "")
    return following.startswith("    ")


def holds_rule(content: str, entry_text: str, email: str) -> bool:
    """Whether a rules file holds the rule an entry describes: its exact text, or every one of its rules in another formatting.

    A file that can't be read as YAML counts as holding it: absence can't be verified.
    """
    if entry_text in content:
        return True
    try:
        wanted = [_comparable(rule) for rule in _rules_of(_load(entry_text), email)]
        present = [_comparable(rule) for rule in _rules_of(_load(content), email)]
        return bool(wanted) and all(rule in present for rule in wanted)
    except _UNREADABLE:
        return True


def has_rule_for_principal(content: str, entry_text: str, email: str) -> bool:
    """Whether a rules file holds any rule for the same person and principal as an entry, whatever its other values (access value, display name).

    The conservative test for "was this entry's access merged?": a rule edited before the merge still grants access to that principal, so
    it counts as present. True also when a text can't be read, or the entry has no rule to look for: absence must be established, not assumed.
    """
    try:
        wanted = {_identity(rule) for rule in _rules_of(_load(entry_text), email)}
        present = {_identity(rule) for rule in _rules_of(_load(content), email)}
        return not wanted or bool(wanted & present)
    except _UNREADABLE:
        return True


def _identity(rule: dict) -> tuple[str, str]:
    return str(rule.get("user_email", "")).strip().lower(), str(rule.get("principal", "")).strip()


def has_unexplained_rule(content: str, email: str, explained_texts: list[str]) -> bool:
    """Whether a rules file holds a rule for this email that none of the given texts accounts for.

    Used when a cancel can't find the entry it appended: the entry may be gone because the pull request's branch was edited by hand (an
    unexplained rule, which a cancel must not leave behind unnoticed), or because the rule was never appended (the base branch had it) or is
    shared with another request that stays (explained rules). Rules are compared by what the YAML means, not by its text, so another
    formatting of an explained rule is still explained, while an edited value is not.

    Args:
        content: The ticket branch's rules file.
        email: The person whose rules are checked.
        explained_texts: Rules texts whose rules for this email may stay: the base branch's file and the other requests' entries.

    Returns:
        True when a rule for the email is not in any explained text, or when a text can't be read as YAML (absence can't be verified).
    """
    try:
        found = _rules_of(_load(content), email)
        explained = [_comparable(rule) for text in explained_texts for rule in _rules_of(_load(text), email)]
        # Compared inside the try: a value that refers to itself makes the comparison recurse for ever.
        return any(_comparable(rule) not in explained for rule in found)
    except _UNREADABLE:
        return True


def _comparable(rule: dict) -> dict:
    return {**rule, "user_email": str(rule.get("user_email", "")).strip().lower()}


def _rules_of(node: object, email: str) -> list[dict]:
    """Every mapping with this `user_email` (ignoring case and quotes) anywhere in a parsed rules file."""
    return [m for m in _mappings(node) if str(m.get("user_email", "")).strip().lower() == email.strip().lower()]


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
