"""Convert between a rule dict (as stored in the rules file) and the rule form of the web UI.

The form edits a flat list of conditions (all must hold): one row per field, with an operator and a value.
Conditions using any / all / not stay in YAML (the form's "advanced" box).
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import yaml

from seedkit.i18n import t as tr
from seedkit.ruleset import FIELDS, NUMERIC_KINDS, OPERATORS, RuleSetError, check_structure, parse

COMPARISONS = (">=", "<=", ">", "<", "==", "!=")
COMBINATORS = ("any", "all", "not")


@dataclass(frozen=True)
class Row:
    field: str
    op: str
    value: str


def operators(kind: str) -> tuple[str, ...]:
    if kind in NUMERIC_KINDS:
        return (*COMPARISONS, "..")
    if kind == "bool":
        return ("is", "is_not")
    if kind == "text":
        return ("contains", "regex")
    return ("in",)


# Rule → form ---------------------------------------------------------------------------------------------


def _row(field: str, raw) -> Row | None:
    kind = FIELDS.get(field)
    if kind is None:
        return None
    if kind == "bool":
        return Row(field, "is" if raw else "is_not", "") if isinstance(raw, bool) else None
    if kind == "text":
        text = str(raw)
        return Row(field, "regex", text[1:].strip()) if text.startswith("~") else Row(field, "contains", text)
    if kind in NUMERIC_KINDS:
        text = str(raw).strip()
        if ".." in text:
            return Row(field, "..", text)
        for op in OPERATORS:
            if text.startswith(op):
                return Row(field, op, text[len(op) :].strip())
        return Row(field, "==", text)
    values = raw if isinstance(raw, list) else [raw]
    return Row(field, "in", ", ".join(str(v) for v in values))


def to_form(rule: dict) -> dict:
    when = rule.get("when") or {}
    rows = [_row(k, v) for k, v in when.items()] if isinstance(when, dict) else [None]
    advanced = None
    if None in rows or any(k in COMBINATORS for k in when):
        advanced, rows = yaml.safe_dump(when, sort_keys=False, allow_unicode=True, width=100), []
    select = rule.get("select") or {}
    return {
        "name": rule.get("name", ""),
        "action": rule.get("action") or ("auto" if rule.get("auto") is True else "propose"),
        "level": rule.get("level", "warning"),
        "notify": rule.get("notify", False) is True,
        "keep": rule.get("keep", ""),
        "select_order_by": select.get("order_by", ""),
        "select_until_free": select.get("until_free", ""),
        "select_limit": select.get("limit", ""),
        "delete_files": "false" if rule.get("delete_files") is False else "true",
        "grace": rule.get("grace", ""),
        "rows": rows,
        "advanced": advanced,
    }


# Form → rule ---------------------------------------------------------------------------------------------


def _encode(row: Row):
    kind = FIELDS[row.field]
    value = row.value.strip()
    if kind == "bool":
        return row.op == "is"
    if not value:
        raise ValueError(tr("valeur manquante"))
    if kind == "text":
        return "~" + value if row.op == "regex" else value
    if kind in NUMERIC_KINDS:
        if row.op == "..":
            if ".." not in value:
                raise ValueError(tr("intervalle attendu, ex. « 1..5 GiB »"))
            return value
        return f"{row.op} {value}"
    values = [v.strip() for v in value.split(",") if v.strip()]
    return values if len(values) > 1 else values[0]


def _text(form: Mapping[str, Any], key: str) -> str:
    return str(form.get(key) or "").strip()


def from_form(form: Mapping[str, Any], section: str) -> tuple[dict, list[tuple[str, str]]]:
    """(rule dict, errors keyed "name", "rows", "rows[i]", "advanced" or an option name)."""
    errors: list[tuple[str, str]] = []
    rule: dict = {"name": _text(form, "name")}
    action = _text(form, "action") or "propose"
    if section == "rules":
        if action != "propose":  # the default, left out like rulesedit does
            rule["action"] = action
        if action == "watch":
            rule["level"] = _text(form, "level") or "warning"
            rule["notify"] = bool(form.get("notify"))

    when: dict = {}
    if _text(form, "mode") == "advanced":
        try:
            when = yaml.safe_load(str(form.get("advanced") or "")) or {}
        except yaml.YAMLError as exc:
            errors.append(("advanced", tr("YAML invalide : {error}", error=getattr(exc, "problem", exc))))
        if problem := check_structure(when):
            errors.append(("advanced", problem))
            when = {}
        elif not isinstance(when, dict):
            errors.append(("advanced", tr("un dictionnaire de conditions est attendu")))
            when = {}
        rows: list[Row] = []
    else:
        fields, ops, values = (form.getlist(k) if hasattr(form, "getlist") else [] for k in ("field", "op", "value"))
        rows = [Row(f, o, v) for f, o, v in zip(fields, ops, values, strict=False)]
        for i, row in enumerate(rows):
            if not row.field:
                continue
            if row.field not in FIELDS or row.op not in operators(FIELDS[row.field]):
                errors.append((f"rows[{i}]", tr("condition invalide")))
            elif row.field in when:
                errors.append((f"rows[{i}]", tr("une seule condition par champ ; utilise le YAML pour combiner")))
            else:
                try:
                    when[row.field] = _encode(row)
                except ValueError as exc:
                    errors.append((f"rows[{i}]", str(exc)))
    if not when and not errors:
        errors.append(
            ("rows" if _text(form, "mode") != "advanced" else "advanced", tr("ajoute au moins une condition"))
        )
    rule["when"] = when

    if section == "rules":
        if _text(form, "keep") and _has_duplicate(when):
            rule["keep"] = _text(form, "keep")
        if action in ("propose", "auto"):
            select = {}
            if order_by := _text(form, "select_order_by"):
                select["order_by"] = order_by
            if until_free := _text(form, "select_until_free"):
                select["until_free"] = until_free
            if limit := _text(form, "select_limit"):
                select["limit"] = int(limit) if limit.isdigit() else limit
            if select:
                rule["select"] = select
            if _text(form, "delete_files") == "false":
                rule["delete_files"] = False
        if action == "auto" and (grace := _text(form, "grace")):
            rule["grace"] = grace

    if not errors:
        errors = _validate(rule, section, rows)
    return rule, errors


def _has_duplicate(when) -> bool:
    """A `duplicate` condition anywhere in the condition tree (keep applies to nested ones too)."""
    if isinstance(when, dict):
        return "duplicate" in when or any(_has_duplicate(v) for v in when.values())
    if isinstance(when, list):
        return any(_has_duplicate(v) for v in when)
    return False


def _validate(rule: dict, section: str, rows: list[Row]) -> list[tuple[str, str]]:
    """Run the real parser on a one-rule file and map its error paths back to the form."""
    try:
        parse(yaml.safe_dump({section: [rule]}, sort_keys=False, allow_unicode=True))
    except RuleSetError as exc:
        prefix = f"{section}[0]"
        mapped = []
        for where, message in exc.errors:
            m = re.match(rf"{re.escape(prefix)}\.when\.(\w+)", where)
            if m and rows:
                index = next((i for i, r in enumerate(rows) if r.field == m.group(1)), None)
                mapped.append((f"rows[{index}]" if index is not None else "rows", message))
            elif where.startswith(f"{prefix}.when"):
                mapped.append(("advanced" if not rows else "rows", message))
            else:
                mapped.append((where.removeprefix(prefix + ".") or "name", message))
        return mapped
    return []


def echo(form: Mapping[str, Any]) -> dict:
    """The submitted form in `to_form` shape, to show it again with its errors."""
    getlist = form.getlist if hasattr(form, "getlist") else (lambda _: [])
    rows = [Row(f, o, v) for f, o, v in zip(getlist("field"), getlist("op"), getlist("value"), strict=False)]
    advanced = str(form.get("advanced") or "") if _text(form, "mode") == "advanced" else None
    keys = ("name", "action", "level", "keep", "select_order_by", "select_until_free", "select_limit", "grace")
    return {k: _text(form, k) for k in keys} | {
        "action": _text(form, "action") or "propose",
        "level": _text(form, "level") or "warning",
        "notify": bool(form.get("notify")),
        "delete_files": "false" if _text(form, "delete_files") == "false" else "true",
        "rows": rows,
        "advanced": advanced,
    }
