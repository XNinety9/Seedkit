import pytest
from fastapi.testclient import TestClient

from seedkit import notify, watch
from seedkit.collector import store
from seedkit.config import Settings
from seedkit.web.app import create_app
from tests.conftest import NOW, torrent
from tests.fakes import FakeClient

RULES = """\
rules:
  - name: Low ratio
    action: watch
    when: { ratio: "< 0.5" }
  - name: Gone
    action: watch
    level: critical
    notify: true
    when: { unregistered: true }
  - name: Disabled
    action: watch
    enabled: false
    when: { ratio: "< 100" }
  - name: Nothing
    action: watch
    when: { ratio: "> 1000" }
  - name: Cleanup
    when: { ratio: "< 100" }
"""


@pytest.fixture
def rules(settings):
    settings.seedkit_cleanup_rules.write_text(RULES)
    return settings


def library(session):
    store(
        session,
        [
            torrent("a" * 40, ratio=0.1, tracker_msg="Unregistered torrent"),  # both watch rules
            torrent("b" * 40, ratio=0.2),
            torrent("c" * 40, ratio=2.0),
        ],
        now=NOW,
    )


def test_groups_follow_rules(rules, session):
    library(session)
    view = watch.evaluate(session, rules, now=NOW)
    assert [g.rule.name for g in view.groups] == ["Gone", "Low ratio"]  # critical first
    assert [g.index for g in view.groups] == [1, 0]
    assert {i.torrent.hash for i in view.groups[1].items} == {"a" * 40, "b" * 40}
    assert view.count == 2 and view.errors == []
    assert view.groups[0].critical and not view.groups[1].critical


def test_disabled_and_empty_rules_hidden(rules, session):
    library(session)
    names = {g.rule.name for g in watch.evaluate(session, rules, now=NOW).groups}
    assert names.isdisjoint({"Disabled", "Nothing", "Cleanup"})


def test_invalid_file_gives_errors_not_crash(settings, session):
    settings.seedkit_cleanup_rules.write_text("rules: [oops")
    library(session)
    view = watch.evaluate(session, settings, now=NOW)
    assert view.groups == [] and view.errors and view.count == 0
    client = TestClient(create_app(settings, start_jobs=False, client=FakeClient()))
    r = client.get("/watch")
    assert r.status_code == 200 and 'href="/rules/yaml"' in r.text


def test_alerts_only_for_notify_rules(rules, session, monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "send", lambda settings, title, message, urgent=False: sent.append(message))
    library(session)
    s = Settings(**(rules.model_dump() | {"seedkit_ntfy_url": "https://ntfy.invalid/x"}))
    assert len(notify.check_alerts(session, s, NOW)) == 1  # "Gone" only: "Low ratio" does not notify
    assert notify.check_alerts(session, s, NOW) == []
    assert len(sent) == 1 and "Gone" in sent[0]


def test_api_watch_shape(rules):
    app = create_app(rules, start_jobs=False, client=FakeClient())
    with app.state.sessions() as session:
        library(session)
    groups = TestClient(app).get("/api/watch").json()
    assert [(g["reason"], g["critical"], g["rule"]) for g in groups] == [("Gone", True, 1), ("Low ratio", False, 0)]
    assert {i["hash"] for i in groups[1]["items"]} == {"a" * 40, "b" * 40}


def test_cache_cleared_between_check_and_read(rules, session, monkeypatch):
    class Vanishing(dict):  # another request cleared the cache between `in` and `[]`
        def __contains__(self, key):
            return True

        def __getitem__(self, key):
            raise KeyError(key)

        def get(self, key, default=None):
            return default

    monkeypatch.setattr(watch, "_cache", Vanishing())
    library(session)
    assert watch.evaluate(session, rules).count == 2
