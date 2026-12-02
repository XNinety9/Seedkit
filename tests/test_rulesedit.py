import pytest

from seedkit import rulesedit, rulesfile
from seedkit.ruleset import parse

TEXT = """\
version: 1
protect:
  - name: Keep
    when: { tag: keep }
rules:
  - name: A
    action: watch
    when: { ratio: "< 0.1" }
  - name: B
    when: { seed_time: ">= 60d" }
    custom: 1
  - name: C
    when: { unregistered: true }
"""


def names(text, section="rules"):
    return [r["name"] for r in rulesedit.rules_of(text, section)]


@pytest.mark.parametrize("lang", ["fr", "en"])
def test_round_trip_parses_identically(lang):
    t = rulesfile.template(lang)
    rule = rulesedit.rules_of(t, "rules")[1]
    out = rulesedit.upsert(t, "rules", rule, 1, rule["name"], lang=lang)
    assert parse(out) == parse(t)
    assert out.startswith("# ")  # the template header is kept


def test_key_order_and_defaults_omitted():
    out = rulesedit.upsert(TEXT, "rules", {"when": {"x": 1}, "enabled": True, "action": "propose", "name": "D"})
    d = rulesedit.rules_of(out, "rules")[-1]
    assert list(d) == ["name", "when"]
    out = rulesedit.upsert(TEXT, "rules", {"grace": "2d", "when": {}, "action": "auto", "name": "E", "enabled": False})
    assert list(rulesedit.rules_of(out, "rules")[-1]) == ["name", "action", "enabled", "when", "grace"]


def test_upsert_append_and_replace():
    out = rulesedit.upsert(TEXT, "rules", {"name": "D", "when": {"ratio": "< 1"}})
    assert names(out) == ["A", "B", "C", "D"]
    out = rulesedit.upsert(out, "rules", {"name": "B2", "when": {"ratio": "< 2"}}, 1, "B")
    assert names(out) == ["A", "B2", "C", "D"]
    out = rulesedit.upsert(TEXT, "protect", {"name": "Fav", "when": {"tag": "fav"}})
    assert names(out, "protect") == ["Keep", "Fav"]


def test_move_and_clamp():
    assert names(rulesedit.move(TEXT, 0, 1, "A")) == ["B", "A", "C"]
    assert names(rulesedit.move(TEXT, 0, -1, "A")) == ["A", "B", "C"]
    assert names(rulesedit.move(TEXT, 2, 5, "C")) == ["A", "B", "C"]


def test_remove():
    assert names(rulesedit.remove(TEXT, "rules", 1, "B")) == ["A", "C"]
    assert names(rulesedit.remove(TEXT, "protect", 0, "Keep"), "protect") == []


def test_set_enabled():
    out = rulesedit.set_enabled(TEXT, "rules", 2, False, "C")
    assert rulesedit.rules_of(out, "rules")[2]["enabled"] is False
    out = rulesedit.set_enabled(out, "rules", 2, True, "C")
    assert "enabled" not in rulesedit.rules_of(out, "rules")[2]


def test_stale_rule_refused():
    with pytest.raises(rulesedit.StaleRule):
        rulesedit.remove(TEXT, "rules", 1, "C")
    with pytest.raises(rulesedit.StaleRule):
        rulesedit.upsert(TEXT, "rules", {"name": "X", "when": {}}, 7, "X")
    with pytest.raises(rulesedit.StaleRule):
        rulesedit.move(TEXT, 9, 1, "A")


def test_unknown_keys_kept():
    out = rulesedit.set_enabled(TEXT, "rules", 1, False, "B")
    assert list(rulesedit.rules_of(out, "rules")[1]) == ["name", "enabled", "when", "custom"]


def test_prepend():
    out = rulesedit.prepend(TEXT, [{"name": "W", "action": "watch", "when": {"complete": False}}])
    assert names(out) == ["W", "A", "B", "C"]
