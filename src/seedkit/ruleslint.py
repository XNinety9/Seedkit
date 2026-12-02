"""Line-accurate diagnostics for the rules editor: validation errors from `ruleset.parse`, plus lint warnings.

Errors are exactly what saving would refuse; warnings never block a save. Lines and columns are 0-based.
"""

import re
from dataclasses import dataclass

import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from seedkit.i18n import t as tr
from seedkit.ruleset import FIELDS, RuleSetError, check_structure, parse

MAX_TEXT = 200_000
KNOWN_KEYS = set(FIELDS) | {
    "any", "all", "not", "name", "when", "enabled", "delete_files", "keep", "select", "auto", "grace", "action",
    "level", "notify", "order_by", "until_free", "limit", "version", "protect", "rules",
}  # fmt: skip
SEGMENT = re.compile(r"([^.\[\]]+)|\[(\d+)\]")


@dataclass(frozen=True)
class Diagnostic:
    line: int
    col: int
    end_line: int
    end_col: int
    severity: str  # "error" | "warning"
    message: str


def _at(node: Node, text: str, severity: str, message: str) -> Diagnostic:
    """A diagnostic on a node, kept to the node's first line."""
    start, end = node.start_mark, node.end_mark
    if end.line != start.line or end.column <= start.column:
        lines = text.splitlines()
        line_end = len(lines[start.line]) if start.line < len(lines) else start.column + 1
        end_col = max(line_end, start.column + 1)
        return Diagnostic(start.line, start.column, start.line, end_col, severity, message)
    return Diagnostic(start.line, start.column, end.line, end.column, severity, message)


def _segments(path: str) -> list[str | int] | None:
    parts = [m.group(1) if m.group(1) is not None else int(m.group(2)) for m in SEGMENT.finditer(path)]
    return parts or None


def _locate(root: Node | None, segments: list[str | int]) -> Node | None:
    """The node an error path points at: the key node for an unknown key, the value node otherwise; the deepest
    existing node when the path goes further than the document."""
    node, found = root, root
    for i, seg in enumerate(segments):
        last = i == len(segments) - 1
        if isinstance(seg, int) and isinstance(node, SequenceNode) and seg < len(node.value):
            node = node.value[seg]
        elif isinstance(seg, str) and isinstance(node, MappingNode):
            # the last one: YAML keeps the last of duplicate keys, and so do the parser's errors
            pair = next(((k, v) for k, v in reversed(node.value) if isinstance(k, ScalarNode) and k.value == seg), None)
            if pair is None:
                return found
            key, value = pair
            node = key if last and seg not in KNOWN_KEYS else value
        else:
            return found
        found = node
    return found


def _errors(text: str, root: Node | None, errors: list[tuple[str, str]], prefix: str = "") -> list[Diagnostic]:
    result = []
    for path, message in errors:
        segments = _segments(path) if path.startswith(prefix) else None
        if segments is not None and prefix:
            segments = _segments(path[len(prefix) :].lstrip(".")) or []
        node = _locate(root, segments) if segments is not None and root is not None else None
        if node is None:
            result.append(Diagnostic(0, 0, 0, 1, "error", message))
        else:
            result.append(_at(node, text, "error", message))
    return result


def _duplicate_keys(node: Node | None, text: str, seen_nodes: set | None = None) -> list[Diagnostic]:
    seen_nodes = set() if seen_nodes is None else seen_nodes
    if id(node) in seen_nodes:  # an alias: already checked (and may be recursive)
        return []
    seen_nodes.add(id(node))
    found = []
    if isinstance(node, MappingNode):
        seen = set()
        for key, value in node.value:
            if isinstance(key, ScalarNode):
                if key.value in seen:
                    message = tr("clé en double : « {key} » (seule la dernière compte)", key=key.value)
                    found.append(_at(key, text, "warning", message))
                seen.add(key.value)
            found += _duplicate_keys(value, text, seen_nodes)
    elif isinstance(node, SequenceNode):
        for item in node.value:
            found += _duplicate_keys(item, text, seen_nodes)
    return found


def _pairs(node: MappingNode) -> dict[str, tuple[Node, Node]]:
    return {k.value: (k, v) for k, v in node.value if isinstance(k, ScalarNode)}


def _empty_when(root: Node | None, text: str) -> list[Diagnostic]:
    """Cleanup rules (propose / auto) whose `when` is empty match every torrent."""
    rules = _pairs(root).get("rules", (None, None))[1] if isinstance(root, MappingNode) else None
    if not isinstance(rules, SequenceNode):
        return []
    found = []
    for item in rules.value:
        pairs = _pairs(item) if isinstance(item, MappingNode) else {}
        action = pairs.get("action", (None, None))[1]
        if "when" not in pairs or (isinstance(action, ScalarNode) and action.value == "watch"):
            continue
        key, value = pairs["when"]
        empty_scalar = isinstance(value, ScalarNode) and value.value in ("", "~", "null")
        if empty_scalar or (isinstance(value, MappingNode) and not value.value):
            found.append(_at(key, text, "warning", tr("cette règle vise tous les torrents")))
    return found


def _tabs(text: str) -> list[Diagnostic]:
    found = []
    for n, line in enumerate(text.splitlines()):
        indent = line[: len(line) - len(line.lstrip(" \t"))]
        if "\t" in indent:
            col = indent.index("\t")
            message = tr("tabulation dans l'indentation (utilise des espaces)")
            found.append(Diagnostic(n, col, n, col + 1, "warning", message))
    return found


def _yaml_error(exc: yaml.YAMLError) -> Diagnostic:
    mark = getattr(exc, "problem_mark", None) or getattr(exc, "context_mark", None)
    line, col = (mark.line, mark.column) if mark else (0, 0)
    message = tr("YAML invalide : {error}", error=getattr(exc, "problem", None) or exc)
    return Diagnostic(line, col, line, col + 1, "error", message)


def lint(text: str, scope: str = "file") -> list[Diagnostic]:
    """Diagnostics for a whole rules file (`file`) or for the YAML of one rule's condition (`condition`)."""
    if len(text) > MAX_TEXT:
        return [Diagnostic(0, 0, 0, 1, "error", tr("texte trop long"))]
    try:
        root = yaml.compose(text)
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return [_yaml_error(exc), *_tabs(text)]
    if problem := check_structure(data):
        return [Diagnostic(0, 0, 0, 1, "error", problem)]
    warnings = _duplicate_keys(root, text) + _tabs(text)
    if scope == "condition":
        if data is None or data == {}:
            return [Diagnostic(0, 0, 0, 1, "error", tr("ajoute au moins une condition")), *warnings]
        document = yaml.safe_dump({"rules": [{"name": "_", "when": data}]}, allow_unicode=True)
        prefix = "rules[0].when"
    else:
        document, prefix = text, ""
        warnings += _empty_when(root, text)
    try:
        parse(document)
    except RuleSetError as exc:
        return _errors(text, root, exc.errors, prefix) + warnings
    return warnings
