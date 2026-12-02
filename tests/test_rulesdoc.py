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
