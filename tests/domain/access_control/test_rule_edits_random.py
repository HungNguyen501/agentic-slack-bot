"""Randomised check of the rules-file editor: many differently written rules files, one invariant each.

A rules file is generated in a random layout (block or flow lists, quoted or plain values, comments, block scalars, flow-mapping rules, trailing keys,
a missing last newline), a request is made against it, and `upsert_rule` must either refuse (`CheckUnavailableError`) or return a text whose parsed
data is the old data with exactly the request added: other rules and keys untouched, the matching rule's lists grown by the request's values, or one
rule more. The seed is fixed, so a failure is reproducible from the case number in its message.
"""
import random

import pytest
import yaml

from domain.access_control.access_request_submission import VerifiedAccessRequest
from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import CheckUnavailableError, RuleNotRemovableError
from domain.access_control.rule_edits import rule_values, upsert_rule, withdraw_rule

CASES = 700
KEY_FIELDS = AccessControlConfigs.RULE_KEY_FIELDS
VALUES = ["MN", "ex", "Store #1", "a: b", "true", "123", "sales,west", "O'Neil", "x y", "école", "yes", "null", "- x", "[a]", "{b}", "~", "a\tb", "x'y\"z"]
GROUPS = ["g1", "g2", "g3", "gpt users", "true", "a,b"]
EXTRAS = ["note: |\n{i}two\n{i}lines\n", "note: >-\n{i}folded\n", "expires: 2026-01-01\n", "enabled: true\n", "count: 3\n", "link: &a x\n"]


def _scalar(rng, value, flow=False):
    try:
        plain_ok = yaml.safe_load(f"[{value}]") == [value] if flow else yaml.safe_load(f"k: {value}") == {"k": value}
    except yaml.YAMLError:
        plain_ok = False
    choice = rng.choice(["plain", "single", "double"])
    if choice == "plain" and plain_ok and value == value.strip() and value:
        return value
    if choice == "single" or (choice == "plain" and not plain_ok):
        return "'" + value.replace("'", "''") + "'" if "\t" not in value else '"' + value.replace("\t", "\\t").replace('"', '\\"') + '"'
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\t", "\\t") + '"'


def _list(rng, items, key_indent):
    if rng.random() < 0.5:
        return " [" + ", ".join(_scalar(rng, i, flow=True) for i in items) + "]\n"
    return "".join(f"\n{key_indent}{rng.choice(['', '  '])}- {_scalar(rng, i)}" for i in items) + "\n"


def _rule(rng, identity, groups, tags, indent):
    key_indent = indent + "  "
    lines = [f"{k}: {_scalar(rng, identity[k])}\n" for k in KEY_FIELDS]
    rng.shuffle(lines)
    for name, items in (("groups", groups), ("tags", tags)):
        if items:
            lines.append(f"{name}:" + _list(rng, items, key_indent))
        else:
            lines.extend(rng.choice([[f"{name}: []\n"], [f"{name}:\n"], []]))
    if rng.random() < 0.3:
        lines.append(rng.choice(EXTRAS).replace("{i}", key_indent + "  "))
    if rng.random() < 0.2:
        lines.insert(rng.randrange(1, len(lines) + 1), "# a comment\n")
    return f"{indent}- {lines[0]}" + "".join(line if line.startswith("#") else f"{key_indent}{line}" for line in lines[1:])


def _flow_rule(rng, identity, groups, tags, indent):
    pairs = [f"{k}: {_scalar(rng, identity[k], flow=True)}" for k in KEY_FIELDS]
    pairs.append("groups: [" + ", ".join(_scalar(rng, g, flow=True) for g in groups) + "]")
    pairs.append("tags: [" + ", ".join(_scalar(rng, t, flow=True) for t in tags) + "]")
    return f"{indent}- {{" + ", ".join(pairs) + "}\n"


def _identity(rng, n):
    email = f"user{n}@example.com"
    return {
        "display_name": rng.choice(VALUES + [f"svc-{n}"]),
        "user_email": email,
        "principal": rng.choice(["app-1", "app-2", "a b"]),
        "filter_column": rng.choice(["location", "market"]),
        "allowed_value": rng.choice(VALUES),
        "scope_column": rng.choice(["company_key", "x"]),
        "scope_value": rng.choice(VALUES),
        "principal_type": rng.choice(["Service principals", "Users"]),
    }


def _file(rng):
    rules = []
    for _ in range(rng.randint(0, 4)):
        identity = _identity(rng, rng.randint(1, 3))
        groups = rng.sample(GROUPS, rng.randint(0, 3))
        tags = rng.sample(GROUPS, rng.randint(0, 3))
        rules.append((identity, groups, tags, rng.random() < 0.15))
    indent = rng.choice(["  ", "  ", "  ", "    "])
    text = rng.choice(["", "# header\n", "---\n"])
    text += "rules:" + ("\n" if rules else rng.choice([" []\n", "\n"]))
    for identity, groups, tags, flow in rules:
        text += (_flow_rule if flow else _rule)(rng, identity, groups, tags, indent)
    if rng.random() < 0.3:
        text += rng.choice(["metadata:\n  generated: true\n", "metadata: {a: 1}\n", "other:\n  - x\n"])
    if rng.random() < 0.25:
        text = text.rstrip("\n")
    return text, rules


def _request(rng, rules):
    if rules and rng.random() < 0.7:
        identity = dict(rng.choice(rules)[0])
    else:
        identity = _identity(rng, 9)
    return VerifiedAccessRequest(
        ticket_id="CENG-1", groups=rng.sample(GROUPS, rng.randint(0, 3)), tags=rng.sample(GROUPS, rng.randint(0, 3)), **identity
    )


def _key(rule):
    return tuple("" if rule.get(f) is None else rule.get(f) for f in KEY_FIELDS)


def _lists(rule, name):
    value = rule.get(name)
    return list(value) if isinstance(value, list) else []


def _normalised(data):
    return {**data, "rules": [{**r, "groups": _lists(r, "groups"), "tags": _lists(r, "tags")} for r in data.get("rules") or []]}


def _cases():
    rng = random.Random(20261223)
    produced = 0
    while produced < CASES:
        text, rules = _file(rng)
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError:
            continue  # the generator wrote something that is not YAML: not a case
        if not isinstance(data, dict) or not isinstance(data.get("rules"), list | type(None)):
            continue
        produced += 1
        yield produced, text, data, _request(rng, rules)


@pytest.mark.parametrize("case", range(1, 11))
def test_upsert_never_changes_anything_but_the_request(case):
    checked = refused = 0
    for number, text, before, v in _cases():
        if number % 10 != case % 10:
            continue
        try:
            upserted = upsert_rule(text, v)
            result = upserted.text
        except CheckUnavailableError:
            refused += 1
            continue
        checked += 1
        label = f"case {number}\n--- file\n{text}\n--- request {v}\n--- result\n{result}"
        after = yaml.safe_load(result)
        assert {k: x for k, x in after.items() if k != "rules"} == {k: x for k, x in before.items() if k != "rules"}, label
        old, new = before.get("rules") or [], after.get("rules") or []
        key = v.rule_key()
        matching = [i for i, r in enumerate(old) if _key(r) == key]
        if len(new) == len(old):
            assert matching, label
            for i, (was, now) in enumerate(zip(old, new, strict=True)):
                if i in matching:
                    assert {k: x for k, x in now.items() if k not in ("groups", "tags")} == {k: x for k, x in was.items() if k not in ("groups", "tags")}, label
                    assert _lists(now, "groups")[: len(_lists(was, "groups"))] == _lists(was, "groups"), label
                    assert _lists(now, "tags")[: len(_lists(was, "tags"))] == _lists(was, "tags"), label
                else:
                    assert now == was, label
        else:
            assert len(new) == len(old) + 1 and new[:-1] == old, label
        granted_groups = {g for r in new if _key(r) == key for g in _lists(r, "groups")}
        granted_tags = {t for r in new if _key(r) == key for t in _lists(r, "tags")}
        assert set(v.groups) <= granted_groups and set(v.tags) <= granted_tags, label
        assert upsert_rule(result, v).text == result, f"not idempotent: {label}"
        values = rule_values(result, v)
        assert values is not None and set(v.groups) <= set(values[0]) and set(v.tags) <= set(values[1]), label
        if len(matching) <= 1 and not upserted.duplicated and result != text:
            # A cancel takes off what the approval added and leaves the file as it was.
            kept = None if len(new) != len(old) else (_lists(old[matching[0]], "groups"), _lists(old[matching[0]], "tags"))
            try:
                withdrawn = yaml.safe_load(withdraw_rule(result, v, kept))
            except RuleNotRemovableError:
                pytest.fail(f"a cancel cannot take the approval back: {label}")
            assert _normalised(withdrawn) == _normalised(before), f"withdraw: {label}"
    assert checked, "every case of this slice was refused"
