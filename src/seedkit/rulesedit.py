"""Edit one rule of the rules file: every function takes the whole file text and returns the new text.

The file is rewritten from its parsed content (hand-written comments are lost, the template header is kept).
Callers validate and write the result through `rulesfile.save`.
"""

import yaml

from seedkit import rulesfile
from seedkit.i18n import get_lang

KEY_ORDER = ("name", "action", "enabled", "level", "notify", "when", "keep", "select", "delete_files", "grace")
SECTIONS = ("protect", "rules")


class StaleRule(Exception):
    """The rule at this position is not the one the caller expected (the file changed meanwhile)."""


def _doc(text: str) -> dict:
    data = yaml.safe_load(text) or {}
    if not isinstance(data, dict):
        raise ValueError("the rules file must be a mapping")
    for section in SECTIONS:
        data[section] = list(data.get(section) or [])
    return data


def _normalize(rule: dict) -> dict:
    rule = dict(rule)
    if rule.get("enabled") is True:
        del rule["enabled"]
    if rule.get("action") == "propose":
        del rule["action"]
    ordered = {k: rule[k] for k in KEY_ORDER if k in rule}
    return ordered | {k: v for k, v in rule.items() if k not in ordered}


def _dump(data: dict, lang: str | None) -> str:
    header = rulesfile.HEADER_FR if (lang or get_lang()) == "fr" else rulesfile.HEADER_EN
    body = {"version": data.get("version", 1)} | {s: [_normalize(r) for r in data[s]] for s in SECTIONS}
    extra = {k: v for k, v in data.items() if k not in body}
    text = yaml.safe_dump(body | extra, sort_keys=False, allow_unicode=True, width=120)
    return header + text


def _check(rules: list, index: int, expected_name: str | None) -> None:
    if not 0 <= index < len(rules) or (expected_name is not None and rules[index].get("name") != expected_name):
        raise StaleRule(index)


def rules_of(text: str, section: str) -> list[dict]:
    return _doc(text)[section]


def upsert(
    text: str,
    section: str,
    rule: dict,
    index: int | None = None,
    expected_name: str | None = None,
    lang: str | None = None,
) -> str:
    """Replace the rule at `index` (checked against `expected_name`), or append it when `index` is None."""
    data = _doc(text)
    rules = data[section]
    if index is None:
        rules.append(rule)
    else:
        _check(rules, index, expected_name)
        rules[index] = rule
    return _dump(data, lang)


def remove(text: str, section: str, index: int, expected_name: str, lang: str | None = None) -> str:
    data = _doc(text)
    _check(data[section], index, expected_name)
    del data[section][index]
    return _dump(data, lang)


def move(text: str, index: int, delta: int, expected_name: str, lang: str | None = None) -> str:
    """Move a rule of the `rules` section up (delta < 0) or down, clamped to the list bounds."""
    data = _doc(text)
    rules = data["rules"]
    _check(rules, index, expected_name)
    rule = rules.pop(index)
    rules.insert(max(0, min(len(rules), index + delta)), rule)
    return _dump(data, lang)


def set_enabled(text: str, section: str, index: int, enabled: bool, expected_name: str, lang: str | None = None) -> str:
    data = _doc(text)
    _check(data[section], index, expected_name)
    data[section][index] = dict(data[section][index]) | {"enabled": enabled}
    return _dump(data, lang)


def prepend(text: str, rules: list[dict], lang: str | None = None) -> str:
    data = _doc(text)
    data["rules"] = list(rules) + data["rules"]
    return _dump(data, lang)
