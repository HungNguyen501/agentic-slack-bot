"""Reading a rules_v2.yaml text safely: the one place that parses it, so every reader refuses the same files."""
import json

import yaml

from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import CheckUnavailableError

# The C parser when libyaml is there: the rules file is large and read on every approval, cancel and submission.
_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def _check_shape(text: str) -> None:
    """Refuse aliases (a generated rules file has no use for them, and one that refers to itself (`rules: &r [*r]`) or fans out would make every
    walk of the parsed document follow it for ever), a key repeated in one mapping (the loader keeps only the last, so what a walk of the nodes
    finds under the first would not be what the file says) and nesting deeper than `RULES_MAX_NESTING`.

    Libyaml's loader can crash the whole process on a document nested tens of thousands of levels deep, so the depth is counted on the parser's
    events, which take no stack however deep the text goes, and the text is refused before the loader sees it. (Counting brackets or indentation
    would miss `- - - value`, nested block sequences on one line.)

    Raises:
        yaml.YAMLError: The text is not YAML, uses an alias or a repeated key, or nests too deeply.
    """
    depth = 0
    mappings: list[list | None] = []  # per open collection: None for a sequence, [keys seen, whether the next node is a key] for a mapping
    for event in yaml.parse(text, Loader=_LOADER):
        if isinstance(event, yaml.AliasEvent):
            raise yaml.YAMLError("aliases are not supported in a rules file")
        top = mappings[-1] if mappings else None
        if top is not None and top[1] and isinstance(event, yaml.ScalarEvent):
            if event.value in top[0]:
                raise yaml.YAMLError(f"the key {event.value!r} is repeated in one mapping")
            top[0].add(event.value)
        if isinstance(event, yaml.SequenceStartEvent | yaml.MappingStartEvent):
            depth += 1
            if depth > AccessControlConfigs.RULES_MAX_NESTING:
                raise yaml.YAMLError("the rules file is nested too deeply")
            mappings.append([set(), True] if isinstance(event, yaml.MappingStartEvent) else None)
        elif isinstance(event, yaml.SequenceEndEvent | yaml.MappingEndEvent):
            depth -= 1
            mappings.pop()
        if isinstance(event, yaml.ScalarEvent | yaml.SequenceEndEvent | yaml.MappingEndEvent) and mappings and mappings[-1] is not None:
            mappings[-1][1] = not mappings[-1][1]


def load(text: str) -> object:
    """A rules text as Python data.

    Raises:
        CheckUnavailableError: The text is not YAML a rules file may be (see `_check_shape`), or a value of it can't be constructed (a date such
            as 2026-13-01, a huge float: their constructors raise ValueError / OverflowError, not a YAMLError).
    """
    try:
        _check_shape(text)
        return yaml.load(text, Loader=_LOADER)
    except (yaml.YAMLError, RecursionError, ValueError, OverflowError) as exc:
        raise CheckUnavailableError("the rules file is not valid YAML") from exc


def compose(text: str) -> yaml.Node | None:
    """A rules text as YAML's node tree (every node knows where its text starts and ends), after the same checks as `load`, values constructed
    once to make sure they can be.

    Raises:
        CheckUnavailableError: As `load`.
    """
    try:
        _check_shape(text)
        loader = _LOADER(text)
        try:
            root = loader.get_single_node()
            if root is not None:
                loader.construct_document(root)
        finally:
            loader.dispose()
    except (yaml.YAMLError, RecursionError, ValueError, OverflowError) as exc:
        raise CheckUnavailableError("the rules file is not valid YAML") from exc
    return root


def flow_item(value: str, written: str | None = None) -> str:
    """How a text is spelled inside a flow list (`[a, b]`): as `written` (default: the text itself) when it reads there as that same text, else as
    a double-quoted string. A plain `sales,west` would be three items, and a plain `true` or `123` is not a text at all."""
    spelling = value if written is None else written
    try:
        node = yaml.compose(f"[{spelling}]", Loader=yaml.SafeLoader)
    except (yaml.YAMLError, RecursionError):
        node = None
    if isinstance(node, yaml.SequenceNode) and len(node.value) == 1:
        item = node.value[0]
        if isinstance(item, yaml.ScalarNode) and item.tag == AccessControlConfigs.YAML_STR_TAG and item.value == value:
            return spelling
    return json.dumps(value, ensure_ascii=False)


def block_value(value: str) -> str:
    """A text as the value of a `key: value` line of a block mapping: as it is when YAML reads it back as that same text, else double-quoted
    (`Store #1` would lose `#1` as a comment, `ON` would be a boolean, `a: b` would not parse)."""
    try:
        node = yaml.compose(f"k: {value}", Loader=yaml.SafeLoader)
    except (yaml.YAMLError, RecursionError):
        node = None
    if isinstance(node, yaml.MappingNode) and len(node.value) == 1:
        item = node.value[0][1]
        if isinstance(item, yaml.ScalarNode) and item.tag == AccessControlConfigs.YAML_STR_TAG and item.value == value:
            return value
    return json.dumps(value, ensure_ascii=False)
