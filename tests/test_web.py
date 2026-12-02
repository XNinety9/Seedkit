from urllib.parse import unquote_plus

import pytest
from fastapi.testclient import TestClient

from seedkit.collector import store
from seedkit.config import Settings
from seedkit.db import Torrent
from seedkit.web.app import create_app
from tests.conftest import DAY, NOW, torrent
from tests.fakes import FakeClient

GB = 1024**3


def make_client(settings, fake=None):
    app = create_app(settings, start_jobs=False, client=fake or FakeClient())
    with app.state.sessions() as session:
        store(
            session,
            [torrent("a" * 40, tracker="acme.org", uploaded=5 * GB), torrent("b" * 40, tracker="tk.acme.net")],
            now=NOW - DAY,
        )
        store(
            session,
            [
                torrent("a" * 40, tracker="acme.org", uploaded=7 * GB),
                torrent("b" * 40, tracker="tk.acme.net", tracker_msg="Unregistered torrent"),
            ],
            now=NOW,
        )
    return TestClient(app)


PAGES = [
    "/",
    "/?window=all",
    "/torrents",
    "/torrents?q=torrent&tracker=acme.org&status=no_rule&sort=size&desc=false&page=1",
    "/watch",
    "/trackers",
    "/cleanup",
    "/rules",
    "/rules/yaml",
    "/files",
    "/journal",
    "/api/status",
    "/api/dashboard",
    "/api/torrents",
    "/api/watch",
    "/static/seedkit.js",
]


@pytest.mark.parametrize("url", PAGES)
def test_pages_render(settings, url):
    with make_client(settings) as client:
        assert client.get(url).status_code == 200


def test_htmx_partials(settings):
    with make_client(settings) as client:
        perf = client.get("/?window=7d", headers={"HX-Request": "true"})
        assert perf.status_code == 200 and "<html" not in perf.text and "Carte du seed" in perf.text
        table = client.get("/torrents?q=zzz", headers={"HX-Request": "true"})
        assert "Aucun torrent" in table.text


def test_merge_rule_and_cleanup_flow(settings):
    with make_client(settings) as client:
        assert "semblent être le même tracker" in client.get("/trackers").text
        client.post("/trackers/merge", data={"tracker": "tk.acme.net", "into": "acme.org", "name": "Acme"})
        client.post("/trackers/rule", data={"tracker": "Acme", "min_seed_hours": "72", "min_ratio": "1,5"})
        exported = client.get("/rules.yaml").text
        assert "Acme:" in exported and "min_ratio: 1.5" in exported
        page = client.get("/cleanup")
        assert "Suppression verrouillée" in page.text and "Retirés du tracker" in page.text


def test_delete_locked_sends_nothing(settings):
    fake = FakeClient()
    with make_client(settings, fake) as client:
        client.post("/trackers/rule", data={"tracker": "tk.acme.net", "min_seed_hours": "1"})
        r = client.post("/cleanup/delete", data={"hashes": ["b" * 40], "delete_files": "true"}, follow_redirects=False)
        assert r.status_code == 303
        assert "SEEDKIT_ALLOW_DELETE" in unquote_plus(r.headers["location"])
    assert fake.calls == []


def test_delete_unlocked(settings):
    fake = FakeClient()
    unlocked = Settings(**(settings.model_dump() | {"seedkit_allow_delete": True}))
    with make_client(unlocked, fake) as client:
        client.post("/trackers/rule", data={"tracker": "tk.acme.net", "min_seed_hours": "1"})
        client.post("/cleanup/delete", data={"hashes": ["b" * 40]})
        with client.app.state.sessions() as session:
            assert session.get(Torrent, "b" * 40).removed_at is not None
        assert "suppression" in client.get("/journal").text
    # selected by the default "unregistered" rule, which deletes the data
    assert fake.calls == [("torrents_delete", {"delete_files": True, "torrent_hashes": ["b" * 40]})]


def test_actions_locked(settings):
    fake = FakeClient()
    with make_client(settings, fake) as client:
        r = client.post("/watch/action", data={"action": "reannounce", "hashes": ["b" * 40]}, follow_redirects=False)
        assert r.status_code == 303
    assert fake.calls == []


def test_import_rejects_garbage(settings):
    with make_client(settings) as client:
        assert client.post("/rules/import", files={"file": ("r.yaml", "- a\n- b")}).status_code == 400


def test_rules_editor_check_and_save(settings):
    with make_client(settings) as client:
        page = client.get("/rules/yaml").text
        assert "Retirés du tracker" in page  # default template created on first visit
        bad = client.post("/rules/yaml/check", data={"text": "rules: [{name: x, when: {seed_time: 45d}}]"}).text
        assert "opérateur manquant" in bad and "rules[0].when.seed_time" in bad
        good = client.post("/rules/yaml/check", data={"text": "rules: [{name: Gone, when: {unregistered: true}}]"})
        assert "Règles valides" in good.text and "Gone" in good.text

        # an invalid file is never written
        r = client.post("/rules/yaml", data={"text": "rules: [{when: {}}]"})
        assert "chaque règle doit avoir un nom" in r.text
        assert "Retirés du tracker" in settings.seedkit_rules.read_text()

        r = client.post("/rules/yaml", data={"text": "rules: [{name: Gone, when: {unregistered: true}}]"})
        assert r.status_code == 200 and "Gone" in r.text
        assert settings.seedkit_rules.read_text().startswith("rules: [{name: Gone")
        assert settings.seedkit_rules.with_suffix(".yaml.bak").exists()


def test_cleanup_page_with_broken_rules_file(settings):
    settings.seedkit_rules.write_text("rules: oops")
    with make_client(settings) as client:
        page = client.get("/cleanup").text
        assert "aucune règle n'est appliquée" in page
        r = client.post("/cleanup/delete", data={"hashes": ["b" * 40]}, follow_redirects=False)
        assert "erreurs" in unquote_plus(r.headers["location"])


RULES_FILE = """\
version: 1
protect:
  - name: Keep
    when: { tag: keep }
rules:
  - name: Low ratio
    action: watch
    when: { ratio: "< 0.5" }
  - name: Gone
    when: { unregistered: true }
  - name: Fast
    action: auto
    grace: 2d
    when: { ratio: "> 100" }
"""


def rules_client(settings):
    settings.seedkit_rules.write_text(RULES_FILE)
    return make_client(settings)


def file_rules(settings, section="rules"):
    from seedkit.ruleset import parse

    return getattr(parse(settings.seedkit_rules.read_text()), section)


def test_rules_page_lists_rules_with_effects(settings):
    with rules_client(settings) as client:
        page = client.get("/rules").text
    for text in ("Keep", "Low ratio", "Gone", "Fast", "Surveiller", "Proposer", "Auto · 2 j", "ratio &lt; 0,50"):
        assert text in page, text
    assert 'href="/rules/rules/1"' in page and 'href="/rules/protect/0"' in page


def test_toggle_move_delete_write_the_file(settings):
    with rules_client(settings) as client:
        client.post("/rules/rules/1/toggle", data={"name": "Gone"})
        assert not file_rules(settings)[1].enabled
        client.post("/rules/rules/1/toggle", data={"name": "Gone"})
        assert file_rules(settings)[1].enabled
        client.post("/rules/rules/0/move", data={"name": "Low ratio", "delta": "1"})
        assert [r.name for r in file_rules(settings)] == ["Gone", "Low ratio", "Fast"]
        client.post("/rules/protect/0/delete", data={"name": "Keep"})
        assert file_rules(settings, "protect") == ()
        assert settings.seedkit_rules.with_suffix(".yaml.bak").exists()


def test_stale_index_refused(settings):
    with rules_client(settings) as client:
        r = client.post("/rules/rules/1/delete", data={"name": "Low ratio"}, follow_redirects=False)
        assert r.status_code == 303 and "toast=" in r.headers["location"]
    assert settings.seedkit_rules.read_text() == RULES_FILE


def test_old_editor_url_redirects(settings):
    with make_client(settings) as client:
        r = client.get("/cleanup/rules", follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "/rules/yaml"


def test_rules_page_with_broken_file(settings):
    settings.seedkit_rules.write_text("rules: oops")
    with make_client(settings) as client:
        page = client.get("/rules").text
    assert 'href="/rules/yaml"' in page and "/toggle" not in page


def test_yaml_check_lists_watch_rules(settings):
    with make_client(settings) as client:
        r = client.post("/rules/yaml/check", data={"text": RULES_FILE}).text
    assert "Low ratio" in r and "Gone" in r


def test_create_watch_rule_from_form(settings):
    with rules_client(settings) as client:
        assert client.get("/rules/new").status_code == 200
        data = {"name": "Tiny ratio", "action": "watch", "field": ["ratio"], "op": ["<"], "value": ["0.01"]}
        r = client.post("/rules/new", data=data, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/rules")
        rule = file_rules(settings)[-1]
        assert (rule.name, rule.action) == ("Tiny ratio", "watch")
        assert "Tiny ratio" in client.get("/watch").text  # both torrents have ratio 0


def test_form_errors_are_shown_and_nothing_written(settings):
    with rules_client(settings) as client:
        data = {"name": "Gone", "action": "watch", "field": ["size"], "op": [">"], "value": ["lots"]}
        r = client.post("/rules/new", data=data)
        assert r.status_code == 200 and "taille invalide" in r.text
        data["value"] = ["1 GiB"]
        r = client.post("/rules/new", data=data)  # "Gone" already exists
        assert r.status_code == 200 and "nom de règle en double" in r.text
    assert settings.seedkit_rules.read_text() == RULES_FILE


def test_edit_keeps_position_and_unknown_keys(settings):
    with rules_client(settings) as client:
        page = client.get("/rules/rules/1").text
        assert 'value="Gone"' in page
        data = {
            "name": "Gone now",
            "expected": "Gone",
            "action": "propose",
            "field": ["unregistered"],
            "op": ["is"],
            "value": [""],
        }
        client.post("/rules/rules/1", data=data)
        assert [r.name for r in file_rules(settings)] == ["Low ratio", "Gone now", "Fast"]
        r = client.post("/rules/rules/1", data=data | {"expected": "Gone"}, follow_redirects=False)
        assert "toast=" in r.headers["location"]  # stale: the rule is now named "Gone now"
        assert client.get("/rules/rules/9").status_code == 404


def test_preview_shows_matches(settings):
    with rules_client(settings) as client:
        data = {"section": "rules", "name": "P", "action": "watch", "field": ["ratio"], "op": ["<"], "value": ["1"]}
        r = client.post("/rules/preview", data=data).text
        assert "Torrent aaaa" in r and "Torrent bbbb" in r
        r = client.post("/rules/preview", data=data | {"value": ["oops"]}).text
        assert "Torrent aaaa" not in r


def test_delete_confirmation_is_valid_javascript(settings):
    settings.seedkit_rules.write_text(RULES_FILE.replace("name: Gone", "name: A&B"))
    with make_client(settings) as client:
        page = client.get("/rules").text
    assert "onsubmit='return confirm(" in page and 'onsubmit="return confirm(' not in page
    assert "A\\u0026B" in page and "&amp;amp;" not in page


def test_editor_assets_only_on_editor_pages(settings):
    with make_client(settings) as client:
        for url in ("/rules/yaml", "/rules/new"):
            page = client.get(url).text
            assert 'type="importmap"' in page and "rules-editor.js" in page, url
        assert 'type="importmap"' not in client.get("/").text


def test_static_is_gzipped(settings):
    with make_client(settings) as client:
        r = client.get("/static/vendor/codemirror6/@codemirror/view/dist/index.js", headers={"accept-encoding": "gzip"})
    assert r.status_code == 200 and r.headers.get("content-encoding") == "gzip"


def test_yaml_page_has_editor_and_help(settings):
    with make_client(settings) as client:
        page = client.get("/rules/yaml").text
    for marker in ('data-editor="file"', "data-help-panel", "data-help-card", "data-help-fields", "data-diagnostics"):
        assert marker in page, marker
    assert "Aide-mémoire" not in page


def test_rule_form_has_condition_editor(settings):
    with make_client(settings) as client:
        page = client.get("/rules/new").text
    for marker in ('data-editor="condition"', "data-help-panel", "data-diagnostics", "SeedkitEditor"):
        assert marker in page, marker


def test_examples_and_tracker_values_on_editor_pages(settings):
    with make_client(settings) as client:
        assert "data-examples" in client.get("/rules/yaml").text
        page = client.get("/rules/new").text
    assert "data-examples" in page
    assert '<datalist id="tracker-values"><option value="acme.org"><option value="tk.acme.net"></datalist>' in page


def test_yaml_editor_shows_the_file_name(settings):
    with make_client(settings) as client:
        page = client.get("/rules/yaml").text
    assert "<h2>rules.yaml</h2>" in page and "cleanup-rules.yaml" not in page
