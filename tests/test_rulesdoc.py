from fastapi.testclient import TestClient

from seedkit import rulesdoc, ruleset, rulesform
from seedkit.web.app import create_app
from tests.fakes import FakeClient

RULE_KEYS = {"name", "when", "enabled", "delete_files", "keep", "select", "auto", "grace", "action", "level", "notify"}


def test_every_field_and_key_documented():
    assert set(rulesdoc.FIELD_HELP) == set(ruleset.FIELDS)
    assert RULE_KEYS <= set(rulesdoc.KEY_HELP)
    assert {"order_by", "until_free", "limit", "version", "protect", "rules"} <= set(rulesdoc.KEY_HELP)
    assert set(rulesdoc.COMBINATOR_HELP) == {"any", "all", "not"}


def test_examples_are_valid():
    for field, (_, example) in rulesdoc.FIELD_HELP.items():
        ruleset.parse(f"rules:\n  - name: x\n    when: {{ {field}: {example} }}")


def test_schema_operators_match_the_form():
    schema = rulesdoc.schema()
    for name, kind in ruleset.FIELDS.items():
        doc = schema["fields"][name]
        assert doc["kind"] == kind and doc["operators"] == list(rulesform.operators(kind))
        assert doc["help"] and doc["example"] and doc["label"]
    assert schema["fields"]["hnr"]["values"] == list(ruleset.HNR_VALUES)
    assert schema["fields"]["disk_free"]["global"] is True
    assert schema["rule_keys"]["action"]["values"] == list(ruleset.ACTIONS)
    assert schema["rule_keys"]["grace"]["actions"] == ["auto"]
    assert schema["rule_keys"]["notify"]["actions"] == ["watch"]


def test_schema_endpoint_in_english(settings):
    app = create_app(settings.model_copy(update={"seedkit_lang": "en"}), start_jobs=False, client=FakeClient())
    data = TestClient(app).get("/rules/schema.json").json()
    assert data["fields"]["ratio"]["label"] == "ratio"
    assert "upload" in data["fields"]["ratio"]["help"].lower() and "é" not in data["fields"]["ratio"]["help"]


def test_examples_are_valid_in_both_editors():
    from seedkit import ruleslint

    for lang in ("fr", "en"):
        from seedkit import i18n

        with i18n.using(lang):
            examples = rulesdoc.schema()["examples"]
        assert {e["group"] for e in examples} == {"simple", "advanced"}
        assert len(examples) >= 6
        for e in examples:
            assert e["title"] and e["help"]
            assert ruleslint.lint("rules:\n" + e["rule"]) == [], e["title"]
            assert ruleslint.lint(e["when"], "condition") == [], e["title"]


def test_tracker_suggestions_come_from_the_database(settings):
    from seedkit.collector import store
    from tests.conftest import NOW, torrent

    app = create_app(settings, start_jobs=False, client=FakeClient())
    with app.state.sessions() as session:
        store(session, [torrent("a" * 40, tracker="acme.org"), torrent("b" * 40, tracker="tk.example.net")], now=NOW)
        from seedkit import trackers

        trackers.rename(session, "acme.org", "Acme")
    data = TestClient(app).get("/rules/schema.json").json()
    assert data["fields"]["tracker"]["suggestions"] == ["Acme", "tk.example.net"]
    assert "suggestions" not in data["fields"]["ratio"] or data["fields"]["ratio"]["suggestions"] is None
