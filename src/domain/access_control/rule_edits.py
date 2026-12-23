"""Editing rules_v2.yaml as text for an approval and a cancel: the groups and tags of a request are added to the rule with its identity
(`VerifiedAccessRequest.rule_key`), or taken off again, so the rest of the (very large) file is never re-serialized and the diff is the changed
lines. Nothing here writes a file or calls a service.
"""
import functools
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import NamedTuple

import yaml

from domain.access_control import rules_yaml
from domain.access_control.access_control_rules import format_rules_entry
from domain.access_control.access_request_submission import VerifiedAccessRequest, rule_key
from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import CheckUnavailableError, RuleNotRemovableError

Items = list[tuple[str, str]]  # (value, the text it is written with)


@dataclass(frozen=True)
class _Field:
    """Where one `key: value` of a rule sits in the text: offsets only, so a parsed file does not keep YAML's node tree alive."""

    key_start: int
    key_end: int
    value_end: int


@dataclass(frozen=True)
class _Rule:
    """One rule of a rules file (a mapping with a `user_email`) as the YAML reads it, and where its text is.

    `key` is None, and `groups` / `tags` are None, when a value is not what a rule holds (a mapping or a number where a text is expected, a list that holds
    more than texts or a null item): such a rule is never matched or edited, and counts as unexplained.
    """

    start: int  # offset of its first key
    column: int
    flow: bool  # written as `{...}`
    last: int  # offset just past its last value
    email: str
    key: tuple[str, ...] | None
    groups: Items | None
    tags: Items | None
    extras: frozenset[tuple[str, str, str]]  # every other key with its YAML type (tag) and value: `false` and `"false"` differ
    identity: tuple[tuple[str, str], ...]  # each key field as (YAML type, value): what tells two rules without a `key` apart
    parent: int  # offset of the list the rule is an item of, -1 when it is not an item
    fields: dict[str, _Field]


class RuleUpsert(NamedTuple):
    """The rules text after an upsert, and whether a second rule with the request's identity had to be added because the first could not be edited
    (a flow mapping)."""

    text: str
    duplicated: bool


@functools.lru_cache(maxsize=AccessControlConfigs.RULE_PARSE_CACHE_SIZE)
def _parse_rules(text: str) -> tuple[_Rule, ...]:
    """Every rule of a rules text, in document order. Cached: one cancel reads the same file several times.

    Raises:
        CheckUnavailableError: The text is not YAML a rules file may be (see `rules_yaml`).
    """
    root = rules_yaml.compose(text)
    declared = _rules_value(root)
    if declared is not None:
        # A file with a top-level `rules` key keeps its rules there: a mapping with a `user_email` anywhere else (a `metadata:` entry) is not one.
        items = [(item, declared.start_mark.index) for item in declared.value if isinstance(item, yaml.MappingNode)] if isinstance(declared, yaml.SequenceNode) else []
        return tuple(rule for rule in (_rule_of(node, text, parent) for node, parent in items) if rule is not None)
    rules = []
    pending = [(root, -1)]
    while pending:
        node, parent = pending.pop()
        if isinstance(node, yaml.SequenceNode):
            pending.extend((item, node.start_mark.index) for item in reversed(node.value))
        elif isinstance(node, yaml.MappingNode):
            pending.extend((child, -1) for child in reversed([child for pair in node.value for child in pair]))
            rule = _rule_of(node, text, parent)
            if rule is not None:
                rules.append(rule)
    return tuple(rules)


def _rules_value(root: yaml.Node | None) -> yaml.Node | None:
    """The value of the top-level `rules` key, None when the document is not a mapping with one."""
    if isinstance(root, yaml.MappingNode):
        for key, value in root.value:
            if isinstance(key, yaml.ScalarNode) and key.value == AccessControlConfigs.RULES_KEY:
                return value
    return None


def _rule_of(node: yaml.MappingNode, text: str, parent: int) -> _Rule | None:
    nodes = {key.value: (key, value) for key, value in node.value if isinstance(key, yaml.ScalarNode)}
    if "user_email" not in nodes:
        return None
    fields = _fields_of(nodes, text)
    values, identity = _identity_of(nodes, fields, text)
    email = values["user_email"]
    return _Rule(
        start=node.start_mark.index,
        column=node.start_mark.column,
        flow=bool(node.flow_style),
        last=max(field.value_end for field in fields.values()),
        email=email.strip().lower() if email not in (None, AccessControlConfigs.NULL_IDENTITY) else "",
        key=None if None in values.values() else rule_key(values),
        groups=_items(text, nodes.get("groups")),
        tags=_items(text, nodes.get("tags")),
        extras=_extras_of(nodes, fields, text),
        identity=identity,
        parent=parent,
        fields=fields,
    )


def _fields_of(nodes: dict[str, tuple[yaml.Node, yaml.Node]], text: str) -> dict[str, _Field]:
    """Where each key of a rule and the end of its value sit in the text."""
    return {name: _Field(key.start_mark.index, key.end_mark.index, _value_end(text, key, value)) for name, (key, value) in nodes.items()}


def _identity_of(nodes: dict[str, tuple[yaml.Node, yaml.Node]], fields: dict[str, _Field], text: str) -> tuple[dict[str, str | None], tuple]:
    """A rule's identity two ways: the texts of its key fields (None for a value that is not a text or a null, a missing key reads as empty), which
    make its `key`, and each key field as (YAML type, value), which tells two rules without a `key` apart."""
    names = AccessControlConfigs.RULE_KEY_FIELDS
    values = {name: _scalar(nodes[name][1]) if name in nodes else "" for name in names}
    typed = tuple(_typed(nodes[name][1], text, fields[name]) if name in nodes else ("", "") for name in names)
    return values, typed


def _extras_of(nodes: dict[str, tuple[yaml.Node, yaml.Node]], fields: dict[str, _Field], text: str) -> frozenset[tuple[str, str, str]]:
    """Every key of a rule that is neither part of its identity nor a list it holds, with its YAML type and value."""
    known = (*AccessControlConfigs.RULE_KEY_FIELDS, *AccessControlConfigs.RULE_VALUE_FIELDS)
    return frozenset(
        (name, value.tag, value.value) if isinstance(value, yaml.ScalarNode) else (name, "", text[value.start_mark.index:fields[name].value_end])
        for name, (_, value) in nodes.items()
        if name not in known
    )


def _typed(node: yaml.Node, text: str, field: _Field) -> tuple[str, str]:
    """A value as (YAML type, value), a collection by its text."""
    return (node.tag, node.value) if isinstance(node, yaml.ScalarNode) else ("", text[node.start_mark.index:field.value_end])


def _scalar(node: yaml.Node) -> str | None:
    """The text of an identity field: a text as it is, a null as `NULL_IDENTITY` (whatever its spelling), None for anything else, since
    `allowed_value: 123` is a number and not the text a request names."""
    if isinstance(node, yaml.ScalarNode) and node.tag == AccessControlConfigs.YAML_STR_TAG:
        return node.value
    if isinstance(node, yaml.ScalarNode) and node.tag == AccessControlConfigs.YAML_NULL_TAG:
        return AccessControlConfigs.NULL_IDENTITY
    return None


def _items(text: str, nodes: tuple[yaml.Node, yaml.Node] | None) -> Items | None:
    """The (value, written text) pairs of a `groups` / `tags` list; [] when the key is absent or empty, None when it is not a list of texts (an
    item YAML reads as a number, a boolean or a null is not one: `true` is a text only when quoted)."""
    if nodes is None:
        return []
    value = nodes[1]
    if isinstance(value, yaml.ScalarNode) and value.tag == AccessControlConfigs.YAML_NULL_TAG:
        return []
    if isinstance(value, yaml.SequenceNode) and all(isinstance(i, yaml.ScalarNode) and i.tag == AccessControlConfigs.YAML_STR_TAG for i in value.value):
        return [(item.value, text[item.start_mark.index:item.end_mark.index]) for item in value.value]
    return None


def _value_end(text: str, key: yaml.Node | None, value: yaml.Node) -> int:
    """The offset just past the text of a value (a block list or mapping ends at its last item or value: its own end mark runs over what
    follows). `key` is None for a list item, whose end mark is its own."""
    if isinstance(value, yaml.SequenceNode) and value.value and not value.flow_style:
        return _value_end(text, None, value.value[-1])
    if isinstance(value, yaml.MappingNode) and value.value and not value.flow_style:
        last_key, last_value = value.value[-1]
        return _value_end(text, last_key, last_value)
    if key is not None and isinstance(value, yaml.ScalarNode) and value.start_mark.index == value.end_mark.index:
        # An empty value (`tags:`) has no text of its own: it ends where the key's colon does.
        return text.index(":", key.end_mark.index) + 1
    end = value.end_mark.index
    if isinstance(value, yaml.ScalarNode) and value.style in ("|", ">"):
        # A block scalar's end mark is the start of the line after it, which is not part of its text: a rule's last line must be searched from
        # inside the rule, or the line break found would be the next rule's.
        # With keep chomping (`|+`) the blank lines after the text are part of the value, so the value runs to the last of them and the next key
        # goes after those (before them, it would change the value).
        header = text[value.start_mark.index:text.find("\n", value.start_mark.index)]
        floor = end - 1 if "+" in header and text[end - 1] == "\n" else None
        while text[end - 1] in "\r\n":
            end -= 1
        if floor is not None:
            end = floor
    return end


def _matching(text: str, v: VerifiedAccessRequest) -> list[_Rule]:
    return [rule for rule in _parse_rules(text) if rule.key == v.rule_key()]


def _editable(rule: _Rule) -> bool:
    return rule.groups is not None and rule.tags is not None and not rule.flow


def _merged_items(existing: Items, added: list[str]) -> Items:
    """The existing items in their order, then the added ones, each value once."""
    merged: dict[str, str] = {}
    for value, written in existing:
        merged.setdefault(value, written)
    for value in added:
        merged.setdefault(value, value)
    return list(merged.items())


def _flow_list(items: Items) -> str:
    return "[" + ", ".join(rules_yaml.flow_item(value, written) for value, written in items) + "]"


def _list_edits(text: str, rule: _Rule, lists: dict[str, Items]) -> list[tuple[int, int, str]]:
    """The edits (start, end, replacement) that make a rule's `groups` and `tags` read as `lists`: a list that differs is rewritten as a flow
    list (`[]` for none), one the rule has no key for is added after its last line, one that reads the same is left alone."""
    edits = []
    missing = []
    for name, items in lists.items():
        field = rule.fields.get(name)
        existing = rule.groups if name == "groups" else rule.tags
        if field is None:
            if items:
                missing.append(f"{name}: {_flow_list(items)}")
        elif [written for _, written in items] != [written for _, written in existing]:
            edits.append((field.key_start, field.value_end, f"{text[field.key_start:field.key_end]}: {_flow_list(items)}"))
    if missing:
        edits.append(_insert(text, rule, missing))
    return edits


def _insert(text: str, rule: _Rule, lines: list[str]) -> tuple[int, int, str]:
    """The edit that adds lines (new keys) at the end of a rule's last line, indented like its keys."""
    newline = text.find("\n", rule.last)
    if newline == -1:
        position, eol = len(text), "\n"
    else:
        position, eol = (newline - 1, "\r\n") if text[newline - 1:newline] == "\r" else (newline, "\n")
    return position, position, "".join(eol + " " * rule.column + line for line in lines)


def _delete(text: str, rule: _Rule) -> tuple[int, int, str]:
    """The edit that deletes a rule's lines, from the line of its `- ` to the end of its last line."""
    if rule.extras:
        raise RuleNotRemovableError("the rule has keys other than the ones an approval writes")
    line_start = text.rfind("\n", 0, rule.start) + 1
    if not re.fullmatch(r"\s*-\s+", text[line_start:rule.start]):
        raise RuleNotRemovableError("the rule is not written as a list item of its own")
    newline = text.find("\n", rule.last)
    return line_start, len(text) if newline == -1 else newline + 1, ""


def _apply(text: str, edits: list[tuple[int, int, str]]) -> str:
    for start, end, replacement in sorted(edits, key=lambda edit: edit[0], reverse=True):
        text = text[:start] + replacement + text[end:]
    return text


def upsert_rule(content: str, v: VerifiedAccessRequest) -> RuleUpsert:
    """A rules_v2.yaml text that holds this request's rule: the groups and tags it asks for are added to every rule with the same identity
    (every field but `groups` and `tags`), or the rule is appended when none has.

    The rule is edited in place, as text: existing values keep their order and their spelling, new ones follow, a value is listed once, and a
    block list or an empty value becomes `[a, b]`. Nothing is changed when the rule already holds everything, so repeating an approval changes
    nothing. A rule that can't be edited (a flow mapping), or an edit that does not read back with the request's values, leaves the request
    appended as a rule of its own, as an approval did before upserting, and says so in `duplicated`.

    Raises:
        CheckUnavailableError: The text is not YAML a rules file may be, a rule with the request's identity holds its groups or tags in a form
            that is not a list of texts (a cancel could not take the request off it), or the request can't be added at the end of the rules.
    """
    existing = _matching(content, v)
    if any(rule.groups is None or rule.tags is None for rule in existing):
        # Appended next to it, the request could never be taken back (a cancel can't read the rule's lists), so nothing is written.
        raise CheckUnavailableError("a rule of the rules file with this request's identity holds its groups or tags in a form that can't be read")
    if existing and _covers(existing, v):
        return RuleUpsert(content, duplicated=False)
    editable = [rule for rule in existing if _editable(rule)]
    if editable:
        edits = [
            edit
            for rule in editable
            for edit in _list_edits(content, rule, {"groups": _merged_items(rule.groups, v.groups), "tags": _merged_items(rule.tags, v.tags)})
        ]
        result = _apply(content, edits)
        if _holds_values(result, v) and _others_read_the_same(content, result, v.rule_key()) and _matching_extras_kept(content, result, v):
            return RuleUpsert(result, duplicated=False)
    return RuleUpsert(_appended(content, v), duplicated=bool(existing))


def _covers(rules: list[_Rule], v: VerifiedAccessRequest) -> bool:
    """Whether the rules, flow mappings included, already hold every group and tag of the request (their lists are readable: see `upsert_rule`)."""
    return set(v.groups) <= set(_union(rule.groups for rule in rules)) and set(v.tags) <= set(_union(rule.tags for rule in rules))


def _appended(content: str, v: VerifiedAccessRequest) -> str:
    """The text with the request's rule added as a list item at the end, which is where the rules list of a generated file ends.

    Raises:
        CheckUnavailableError: The result would not be a rules text with one rule more (a file whose rules are a flow list such as `rules: []`, or
            that ends with a document marker or another key, has no block list to add an item to), or would read any other rule differently (a last
            value that is a block scalar with no line break after it): nothing is written rather than a file that doesn't parse or grants more.
    """
    terminated = content + ("\n" if content and not content.endswith("\n") else "")
    appended = terminated + format_rules_entry(v)
    before, after = _parse_rules(content), _parse_rules(appended)
    listed = [rule for rule in before if rule.parent != -1]
    # The new item must join the list the other rules are in, not a list that merely ends the text (`rules: []` followed by `metadata:`), and
    # when the file has a top-level `rules` key it must be that key's list, whatever else holds mappings with a `user_email` (a trailing
    # `metadata:` list of them). With no `rules` key and no rule to compare with, the text must have exactly one empty place for a list to go,
    # or where the rule lands is a guess.
    if len(after) != len(before) + 1 or not _rule_placed(content, appended, after[-1], listed[-1].parent if listed else None):
        raise CheckUnavailableError("the rules file has no list a rule can be added to at its end")
    # Adding the newline that ends the last line can change the last value of a file that lacks one (a clip block scalar `|` reads "MN", then "MN\n"),
    # whether it is in a rule or in anything else the file holds.
    if terminated != content and rules_yaml.load(content) != rules_yaml.load(terminated):
        raise CheckUnavailableError("adding a rule would change how the file reads")
    if [_signature(rule) for rule in before] != [_signature(rule) for rule in after[:-1]]:
        raise CheckUnavailableError("adding a rule would change how a rule of the file reads")
    written = after[-1]
    if written.key != v.rule_key() or written.groups is None or written.tags is None or not _covers([written], v):
        raise CheckUnavailableError("the rule written for the request does not read back as the request")
    return appended


def _rule_placed(content: str, appended: str, written: _Rule, listed_parent: int | None) -> bool:
    """Whether the rule written at the end landed where it belongs: in the list of the top-level `rules` key when the file has one; else in the
    list the file's other rules are in (`listed_parent`); else, for a file with no rule at all, in its only empty place."""
    declared = _rules_value(rules_yaml.compose(appended))
    if declared is not None:
        return isinstance(declared, yaml.SequenceNode) and declared.start_mark.index == written.parent
    if listed_parent is not None:
        return written.parent == listed_parent
    return _empty_places(content) == 1


def _empty_places(text: str) -> int:
    """How many keys of a rules text hold nothing (null, or an empty list or mapping): the places a first rule could go."""
    count = 0
    pending = [rules_yaml.compose(text)]
    while pending:
        node = pending.pop()
        if isinstance(node, yaml.SequenceNode):
            pending.extend(node.value)
        elif isinstance(node, yaml.MappingNode):
            for _, value in node.value:
                empty_collection = isinstance(value, yaml.SequenceNode | yaml.MappingNode) and not value.value
                if empty_collection or (isinstance(value, yaml.ScalarNode) and value.tag == AccessControlConfigs.YAML_NULL_TAG):
                    count += 1
                pending.append(value)
    return count


def _holds_values(content: str, v: VerifiedAccessRequest) -> bool:
    """Whether the edited text still reads as YAML and the rules of the request that can be read hold all its groups and tags (a check on the
    edit itself). A rule with the identity whose lists can't be read is left out, not counted as holding anything: with one in the file, the
    request appended as a rule of its own on the first approval is found again on the next, which then changes nothing."""
    try:
        rules = [rule for rule in _matching(content, v) if _editable(rule)]
    except CheckUnavailableError:
        return False
    return _covers(rules, v)


def rule_values(content: str, v: VerifiedAccessRequest) -> tuple[list[str], list[str]] | None:
    """The groups and tags the rules with this request's identity hold together, or None when no rule has it.

    Raises:
        CheckUnavailableError: The text is not YAML a rules file may be, or a rule with the identity holds its groups or tags in a form that is
            not a list of texts.
    """
    rules = _matching(content, v)
    if not rules:
        return None
    if any(rule.groups is None or rule.tags is None for rule in rules):
        raise CheckUnavailableError("a rule of the rules file holds its groups or tags in a form that can't be read")
    return _union(rule.groups for rule in rules), _union(rule.tags for rule in rules)


def _union(lists: Iterable[Items]) -> list[str]:
    return list(dict.fromkeys(value for items in lists for value, _ in items))


def withdraw_rule(content: str, v: VerifiedAccessRequest, kept: tuple[list[str], list[str]] | None) -> str:
    """A rules_v2.yaml text without what this request added: the inverse of `upsert_rule`.

    Args:
        content: The file's text.
        v: The request being taken back.
        kept: The groups and tags that stay in the rule because something else grants them (the base branch, or another request that is not
            being taken back), None when nothing else has a rule with this identity.

    Returns:
        The text with the request's groups and tags that are not in `kept` taken off every rule with its identity, and a rule that is left with
        nothing, and that nothing else has, deleted. The same text when there is nothing to take off.

    Raises:
        CheckUnavailableError: The text is not YAML a rules file may be.
        RuleNotRemovableError: A rule with the identity can't be edited safely: its groups or tags are not a list of texts, it is a flow mapping,
            it has keys a rule does not (which a deletion would lose), or the edit would not leave a file that reads as before.
    """
    kept_groups, kept_tags = kept if kept is not None else ([], [])
    drop_groups = set(v.groups) - set(kept_groups)
    drop_tags = set(v.tags) - set(kept_tags)
    edits = []
    deleted = 0
    for rule in _matching(content, v):
        if rule.groups is None or rule.tags is None:
            raise RuleNotRemovableError("a rule of the rules file holds its groups or tags in a form that can't be read")
        groups = [item for item in rule.groups if item[0] not in drop_groups]
        tags = [item for item in rule.tags if item[0] not in drop_tags]
        if not _editable(rule):
            # A flow mapping (a rule of the base branch, say) is left alone when it holds nothing to take off.
            if len(groups) != len(rule.groups) or len(tags) != len(rule.tags):
                raise RuleNotRemovableError("a rule of the rules file can't be edited in the form it is written in")
            continue
        if kept is None and not groups and not tags:
            edits.append(_delete(content, rule))
            deleted += 1
        else:
            edits.extend(_list_edits(content, rule, {"groups": groups, "tags": tags}))
    return _checked_removal(content, _apply(content, edits), v.rule_key(), deleted)


def _signature(rule: _Rule) -> tuple:
    groups = None if rule.groups is None else [value for value, _ in rule.groups]
    tags = None if rule.tags is None else [value for value, _ in rule.tags]
    return rule.key, rule.identity if rule.key is None else None, rule.email, rule.extras, groups, tags


def _others_read_the_same(before: str, after: str, key: tuple[str, ...]) -> bool:
    """Whether every rule without this key reads as it did: an edit that changed another rule did more than it meant to."""
    try:
        others_before = [_signature(rule) for rule in _parse_rules(before) if rule.key != key]
        others_after = [_signature(rule) for rule in _parse_rules(after) if rule.key != key]
    except CheckUnavailableError:
        return False
    return others_before == others_after


def _matching_extras_kept(before: str, after: str, v: VerifiedAccessRequest) -> bool:
    """Whether the rules with the request's identity still have the other keys they had (an edit must change their lists only)."""
    try:
        return [rule.extras for rule in _matching(before, v)] == [rule.extras for rule in _matching(after, v)]
    except CheckUnavailableError:
        return False


def _checked_removal(before: str, after: str, key: tuple[str, ...], deleted: int) -> str:
    """`after`, if it is YAML, has exactly `deleted` rules fewer than `before`, and every rule without this key reads as it did: anything else
    means more than the rule was cut."""
    try:
        counts_fit = len(_parse_rules(before)) - len(_parse_rules(after)) == deleted
    except CheckUnavailableError as exc:
        raise RuleNotRemovableError("the file would not be valid YAML after the edit") from exc
    if counts_fit and _others_read_the_same(before, after, key):
        return after
    raise RuleNotRemovableError("removing the rule would change more than the rule")


def has_unreadable_rule(content: str, email: str) -> bool:
    """Whether a rules text holds a rule for this email whose groups or tags are not a list of texts: an approval for it is refused
    (`upsert_rule`), since a cancel could not take it back.

    Raises:
        CheckUnavailableError: The text is not YAML a rules file may be.
    """
    wanted = email.strip().lower()
    return any(rule.email == wanted and (rule.groups is None or rule.tags is None) for rule in _parse_rules(content))


def has_unexplained_rule(content: str, email: str, explained_texts: list[str]) -> bool:
    """Whether a rules file holds something for this email that none of the given texts accounts for.

    Used when a cancel has taken a request off the branch (or found there was nothing to take off): what is left may have been put there by
    hand (the pull request's branch was edited), which a cancel must not leave behind unnoticed, or may be accounted for by the base branch or
    another request that stays. A rule is accounted for when a text has a rule with the same identity (`VerifiedAccessRequest.rule_key`) and
    the texts together hold every group and tag the rule holds and all of its other keys.

    Args:
        content: The ticket branch's rules file.
        email: The person whose rules are checked.
        explained_texts: Rules texts whose rules for this email may stay: the base branch's file and the other requests' entries.

    Returns:
        True when a rule for the email is not accounted for, or when a text can't be read as YAML (absence can't be verified).
    """
    wanted = email.strip().lower()
    try:
        found = [rule for rule in _parse_rules(content) if rule.email == wanted]
        sources = [rule for text in explained_texts for rule in _parse_rules(text) if rule.email == wanted]
    except CheckUnavailableError:
        return True
    return any(not _explained(rule, [source for source in sources if _same_rule(source, rule)]) for rule in found)


def _same_rule(a: _Rule, b: _Rule) -> bool:
    """Whether two rules have one identity. One whose key fields are not all texts or nulls has no key, so it is the same as another such rule only
    when its fields read the same with their types: an unchanged rule like that on the base branch stays accounted for, and is never a request's."""
    return a.key == b.key if a.key is not None else b.key is None and a.identity == b.identity


def _explained(rule: _Rule, sources: list[_Rule]) -> bool:
    if rule.groups is None or rule.tags is None or not sources or any(s.groups is None or s.tags is None for s in sources):
        return False
    groups = {value for source in sources for value, _ in source.groups}
    tags = {value for source in sources for value, _ in source.tags}
    return (
        all(value in groups for value, _ in rule.groups)
        and all(value in tags for value, _ in rule.tags)
        and any(rule.extras == source.extras for source in sources)
    )
