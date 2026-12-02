import pytest
from starlette.datastructures import FormData

from seedkit import rulesform
from seedkit.rulesform import Row


def form(rule_form: dict) -> FormData:
    """What the browser posts for a `to_form` result."""
    items = [(k, str(v)) for k, v in rule_form.items() if k not in ("rows", "advanced", "notify") and v is not None]
    if rule_form.get("notify"):
        items.append(("notify", "on"))
    if rule_form.get("advanced") is not None:
        items += [("mode", "advanced"), ("advanced", rule_form["advanced"])]
    for row in rule_form["rows"]:
        items += [("field", row.field), ("op", row.op), ("value", row.value)]
    return FormData(items)


def test_round_trip_simple_rule():
    rule = {
        "name": "Low",
        "action": "watch",
        "level": "critical",
        "notify": True,
        "when": {"ratio": "< 0.1", "seed_time": ">= 45d"},
    }
    f = rulesform.to_form(rule)
    assert f["rows"] == [Row("ratio", "<", "0.1"), Row("seed_time", ">=", "45d")]
    out, errors = rulesform.from_form(form(f), "rules")
    assert errors == [] and out == rule


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        (Row("ratio", "<", "0.1"), {"ratio": "< 0.1"}),
        (Row("size", "..", "1 GiB..5 GiB"), {"size": "1 GiB..5 GiB"}),
        (Row("tracker", "in", "Acme, Other"), {"tracker": ["Acme", "Other"]}),
        (Row("tracker", "in", "Acme"), {"tracker": "Acme"}),
        (Row("name", "regex", "1080p"), {"name": "~1080p"}),
        (Row("name", "contains", "1080p"), {"name": "1080p"}),
        (Row("unregistered", "is", ""), {"unregistered": True}),
        (Row("complete", "is_not", ""), {"complete": False}),
        (Row("duplicate", "in", "same_title"), {"duplicate": "same_title"}),
        (Row("hnr", "in", "at_risk, pending"), {"hnr": ["at_risk", "pending"]}),
        (Row("seeders", "==", "0"), {"seeders": "== 0"}),
    ],
)
def test_each_kind_encodes(row, expected):
    out, errors = rulesform.from_form(form({"name": "R", "action": "watch", "rows": [row]}), "rules")
    assert errors == [] and out["when"] == expected
    assert rulesform.to_form(out)["rows"][0].op == row.op


def test_advanced_condition_round_trips():
    rule = {"name": "Mix", "when": {"any": [{"ratio": "< 0.1"}, {"not": {"tag": "keep"}}]}}
    f = rulesform.to_form(rule)
    assert f["rows"] == [] and "any" in f["advanced"]
    out, errors = rulesform.from_form(form(f), "rules")
    assert errors == [] and out == rule


def test_errors_point_to_rows():
    f = {"name": "R", "action": "watch", "rows": [Row("ratio", "<", "0.1"), Row("size", ">", "lots")]}
    _, errors = rulesform.from_form(form(f), "rules")
    assert [where for where, _ in errors] == ["rows[1]"]


def test_duplicate_field_refused():
    f = {"name": "R", "action": "watch", "rows": [Row("ratio", "<", "1"), Row("ratio", ">", "0")]}
    _, errors = rulesform.from_form(form(f), "rules")
    assert "rows[1]" in [where for where, _ in errors]


def test_a_rule_needs_a_condition():
    _, errors = rulesform.from_form(form({"name": "All", "action": "propose", "rows": []}), "rules")
    assert [where for where, _ in errors] == ["rows"]


def test_cleanup_options_only_for_cleanup_effects():
    f = {
        "name": "R",
        "action": "auto",
        "grace": "2d",
        "delete_files": "false",
        "select_limit": "3",
        "rows": [Row("ratio", "<", "1")],
    }
    out, errors = rulesform.from_form(form(f), "rules")
    assert errors == [] and (out["grace"], out["delete_files"], out["select"]) == ("2d", False, {"limit": 3})
    out, _ = rulesform.from_form(form(f | {"action": "watch"}), "rules")
    assert not {"grace", "delete_files", "select"} & set(out)


def test_protect_section_keeps_only_name_and_when():
    f = {"name": "Fav", "action": "auto", "notify": True, "rows": [Row("tag", "in", "fav")]}
    out, errors = rulesform.from_form(form(f), "protect")
    assert errors == [] and out == {"name": "Fav", "when": {"tag": "fav"}}


def test_keep_survives_nested_duplicate():
    rule = {"name": "Dup", "keep": "newest", "when": {"any": [{"duplicate": "same_files"}, {"ratio": "< 1"}]}}
    out, errors = rulesform.from_form(form(rulesform.to_form(rule)), "rules")
    assert errors == [] and out["keep"] == "newest"
