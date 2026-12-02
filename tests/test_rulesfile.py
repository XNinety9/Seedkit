from seedkit import engine, rulesfile, trackers
from seedkit.collector import store
from seedkit.db import KeyValue
from seedkit.ruleset import RuleSet, parse
from tests.conftest import DAY, NOW, torrent

OLD = {"added_on": NOW - 90 * DAY, "completion_on": NOW - 90 * DAY, "seeding_time": 90 * DAY}
DOWNLOADING = {"amount_left": 5, "completion_on": 0, "seeding_time": 0}

LEGACY = """\
version: 1
protect:
  - name: Keep
    when: { tag: keep }
rules:
  - name: Retirés du tracker
    when: { unregistered: true }
  - name: Dormants
    when: { seed_time: ">= 60d" }
"""


def problem_library(session):
    items = [
        torrent("1" * 40, state="error", seeding_time=DAY),  # H&R at risk (error, not met yet)
        torrent("2" * 40, tracker_msg="Unregistered torrent", **OLD),
        torrent("3" * 40, state="error", tracker="free.acme.org", **OLD),
        torrent("4" * 40, state="missingFiles", tracker="free.acme.org", **OLD),
        torrent("5" * 40, tracker_status=4, tracker="free.acme.org", **OLD),
        torrent("6" * 40, state="metaDL", added_on=NOW - 2 * 3600, **DOWNLOADING),
        torrent("7" * 40, state="stalledDL", num_complete=0, last_activity=NOW - 8 * DAY, **DOWNLOADING),
        torrent("8" * 40, state="pausedDL", num_complete=0, last_activity=NOW - 8 * DAY, **DOWNLOADING),
        torrent("9" * 40, state="stoppedUP", tracker="free.acme.org", **OLD),  # paused, no H&R rule
        torrent("0" * 40, **OLD),  # healthy
    ]
    store(session, items, now=NOW)
    trackers.set_rule(session, "tracker.example.org", 72, None, "any", "")


def watched(session, rules) -> set[str]:
    ev = engine.evaluate(session, RuleSet(rules=rules), now=NOW)
    return {m.torrent.hash for r in ev.watch for m in r.matches}


def test_defaults_match_old_watchlist(session):
    problem_library(session)
    expected = {c * 40 for c in "1234567"}  # what the hard-coded watch list (before watch rules) reported
    for lang in ("fr", "en"):
        assert watched(session, rulesfile.default_watch(lang)) == expected


def test_templates_parse_with_six_watch_rules():
    for lang in ("fr", "en"):
        rules = parse(rulesfile.template(lang)).rules
        assert [r.name for r in rules[:6]] == [r.name for r in rulesfile.default_watch(lang)]
        assert all(r.watch and r.notify for r in rules[:6])
        assert [r.level for r in rules[:2]] == ["critical", "critical"]
        assert not any(r.watch for r in rules[6:])


def test_missing_file_uses_template_without_writing(settings):
    text, ruleset, errors = rulesfile.load(settings, create=False)
    assert (text, errors) == ("", [])
    assert sum(r.watch for r in ruleset.rules) == 6
    assert not settings.seedkit_rules.exists()


def test_effective_prepends_defaults_until_migrated(settings, session):
    settings.seedkit_rules.write_text(LEGACY)
    ruleset, errors = rulesfile.effective(settings, session)
    assert errors == []
    assert [r.watch for r in ruleset.rules] == [True] * 6 + [False, False]
    session.add(KeyValue(key=rulesfile.MIGRATED_KEY, value="true", ts=NOW))
    session.commit()
    ruleset, _ = rulesfile.effective(settings, session)
    assert not any(r.watch for r in ruleset.rules)


def test_migrate_once_and_respects_deletion(settings, session):
    path = settings.seedkit_rules
    path.write_text(LEGACY)
    assert rulesfile.migrate(settings, session) is True
    rules = parse(path.read_text()).rules
    assert sum(r.watch for r in rules) == 6 and rules[0].watch
    assert path.with_suffix(".yaml.bak").read_text() == LEGACY
    path.write_text(LEGACY.replace("Retirés du tracker", "Retirés du tracker (suppression)"))
    assert rulesfile.migrate(settings, session) is False
    ruleset, _ = rulesfile.effective(settings, session)
    assert not any(r.watch for r in ruleset.rules)


def test_migrate_renames_colliding_rule(settings, session):
    settings.seedkit_rules.write_text(LEGACY)
    rulesfile.migrate(settings, session)
    names = [r.name for r in parse(settings.seedkit_rules.read_text()).rules]
    assert "Retirés du tracker (suppression)" in names and names.count("Retirés du tracker") == 1


def test_migrate_skips_invalid_or_missing_file(settings, session):
    assert rulesfile.migrate(settings, session) is False
    assert not settings.seedkit_rules.exists()
    settings.seedkit_rules.write_text("rules: [oops")
    assert rulesfile.migrate(settings, session) is False
    assert settings.seedkit_rules.read_text() == "rules: [oops"


def test_migrate_marks_files_that_already_watch(settings, session):
    settings.seedkit_rules.write_text(rulesfile.template("fr"))
    assert rulesfile.migrate(settings, session) is False
    assert session.get(KeyValue, rulesfile.MIGRATED_KEY) is not None


def test_migrate_survives_unwritable_file(settings, session, monkeypatch):
    settings.seedkit_rules.write_text(LEGACY)

    def refuse(*_):
        raise PermissionError("read-only")

    monkeypatch.setattr(rulesfile, "save", refuse)
    assert rulesfile.migrate(settings, session) is False
    ruleset, _ = rulesfile.effective(settings, session)
    assert sum(r.watch for r in ruleset.rules) == 6  # defaults still apply in memory


def test_migrate_keeps_a_one_off_copy_of_the_original(settings, session):
    path = settings.seedkit_rules
    path.write_text(LEGACY)
    rulesfile.migrate(settings, session)
    copy = path.with_suffix(".yaml.pre-watch")
    assert copy.read_text() == LEGACY
    rulesfile.save(settings, path.read_text())  # a later save rotates .bak but never touches the copy
    assert copy.read_text() == LEGACY


def test_legacy_file_is_renamed(settings):
    legacy = settings.seedkit_rules.with_name("cleanup-rules.yaml")
    legacy.write_text(LEGACY)
    legacy.with_name("cleanup-rules.yaml.bak").write_text("old")
    assert rulesfile.path(settings) == settings.seedkit_rules
    assert settings.seedkit_rules.read_text() == LEGACY and not legacy.exists()
    assert settings.seedkit_rules.with_name("rules.yaml.bak").read_text() == "old"


def test_legacy_file_left_alone_when_rules_yaml_exists(settings):
    legacy = settings.seedkit_rules.with_name("cleanup-rules.yaml")
    legacy.write_text("rules: []\n")
    settings.seedkit_rules.write_text(LEGACY)
    assert rulesfile.read(settings) == LEGACY and legacy.exists()


def test_old_setting_name_and_path_still_work(tmp_path, monkeypatch):
    from seedkit.config import Settings

    monkeypatch.setenv("SEEDKIT_CLEANUP_RULES", str(tmp_path / "cleanup-rules.yaml"))
    settings = Settings(qbit_url="http://qbit.invalid", seedkit_db=tmp_path / "db.sqlite")
    (tmp_path / "cleanup-rules.yaml").write_text(LEGACY)
    assert rulesfile.path(settings) == tmp_path / "rules.yaml"
    assert (tmp_path / "rules.yaml").read_text() == LEGACY
