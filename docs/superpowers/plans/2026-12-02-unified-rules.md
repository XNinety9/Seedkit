# Unified Rules Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One list of rules with an effect (`watch` / `propose` / `auto`). Watch rules feed the "À surveiller"
page, and a "Règles" page manages every rule through a form, with YAML kept for advanced editing.

**Architecture:** `ruleset.py` learns the `action`, `level` and `notify` keys. `engine.evaluate` evaluates watch
rules without the safety gates, in a separate `Evaluation.watch` list. A new `watch.py` replaces
`analytics.watchlist` for every consumer. `rulesedit.py` edits one rule in the YAML text, and `rulesform.py`
converts between the HTML form and a rule dict. The rules file stays the single source of truth.

**Tech Stack:** Python 3, FastAPI + Jinja + HTMX, SQLAlchemy/SQLite, PyYAML, pytest, ruff (lines of 120).

**Spec:** `docs/superpowers/specs/2026-12-01-rules-watch-design.md`

## Global Constraints

- Every user-facing text: French source in `_("…")` (templates) or `tr("…")` (Python, imported `t as tr`),
  English added to `src/seedkit/i18n_en.py` (`tests/test_i18n.py` checks completeness).
- Code and comments in English. No real tracker names or contents anywhere: use `acme.org`, `tracker.example.org`.
- Tests never write to `data/`: use the `settings` fixture (`tmp_path`), and `tests/fakes.FakeClient` for writes.
- A `watch` rule never feeds `Evaluation.candidates`, `autoclean` or `cleanup.delete`.
- `propose` / `auto` behaviour is unchanged: protections, `cleanup.eligible`, first matching rule claims the torrent.
- Every save goes through `rulesfile.save` (validation + `.bak`).
- Default watch rules: `level` and `notify` values exactly as in the spec table; user-created rules default to
  `notify: false` and `level: warning`.
- `uv run ruff check . && uv run ruff format .` and `uv run pytest` clean at the end of every task.

## Review Focus

1. **Rules file with errors:** the watch page and the nav badge must not crash. Show an error banner linking to
   `/rules/yaml`, with an empty list and a count of 0. Test in Task 4.
2. **Rule edited concurrently or renamed while open** (form posted for an index whose name changed): refuse with a
   toast, never overwrite another rule. Test in Task 6.
3. **Watch rule with a global condition** (`disk_free`) when the free space is unknown: the rule is idle
   (`inactive`), not an error. Test in Task 2.
4. **A torrent matching several watch rules:** it is listed in each group, but the nav badge and the API count it
   once. Test in Task 4.
5. **Advanced conditions (`any` / `not`) opened in the form:** they stay in the per-rule YAML box and round-trip
   unchanged when the rule is saved. Test in Task 7.

---

### Task 1: Rule format: `action`, `level`, `notify` and the new fields

**Files:**
- Modify: `src/seedkit/ruleset.py`
- Test: `tests/test_ruleset.py`

**Interfaces:**
- Produces:
  - `ACTIONS = ("watch", "propose", "auto")` and `LEVELS = ("warning", "critical")`;
  - `Rule` gains `action: str = "propose"`, `level: str = "warning"`, `notify: bool = False`;
  - `Rule.auto` becomes a property (`action == "auto"`) and `Rule.watch` is a new property
    (`action == "watch"`);
  - `TORRENT_FIELDS` gains `"tracker_error": "bool"` and `"complete": "bool"`.

- [ ] **Step 1: Write the failing tests**

```python
def test_action_and_legacy_auto():
    rs = parse("rules:\n  - {name: A, when: {ratio: '< 0.1'}, action: watch}\n"
               "  - {name: B, when: {ratio: '< 0.1'}, auto: true}\n  - {name: C, when: {ratio: '< 0.1'}}")
    assert [r.action for r in rs.rules] == ["watch", "auto", "propose"]
    assert rs.rules[0].watch and rs.rules[1].auto and not rs.rules[2].auto

def test_watch_rejects_cleanup_keys_and_accepts_level_notify():
    with pytest.raises(RuleSetError) as exc:
        parse("rules:\n  - {name: A, action: watch, when: {ratio: '< 1'}, grace: 2d, select: {limit: 1}, delete_files: false}")
    where = [p for p, _ in exc.value.errors]
    assert {"rules[0].grace", "rules[0].select", "rules[0].delete_files"} <= set(where)
    r = parse("rules:\n  - {name: A, action: watch, level: critical, notify: true, when: {complete: false}}").rules[0]
    assert (r.level, r.notify) == ("critical", True)

def test_action_errors():
    for bad, path in (("action: nope", "rules[0].action"), ("action: propose\n    auto: true", "rules[0].action"),
                      ("level: high", "rules[0].level"), ("notify: 1", "rules[0].notify")):
        with pytest.raises(RuleSetError) as exc:
            parse(f"rules:\n  - name: A\n    when: {{ tracker_error: true }}\n    {bad}")
        assert path in [p for p, _ in exc.value.errors]
```

`level` and `notify` on a `propose` / `auto` rule are errors too (`rules[i].level`).

- [ ] **Step 2: Run them and check they fail**

Run: `uv run pytest tests/test_ruleset.py -q`. Expected: the 3 new tests fail.

- [ ] **Step 3: Implement in `ruleset.py`**

`_rule` validates:
- `action` (in `ACTIONS`). With `auto` also given: `auto: true` + `action` other than `auto`, or `auto: false` +
  `action: auto`, is an error on `rules[i].action`.
- For watch: `select`, `grace` and `delete_files` each give an error ("non utilisable avec action: watch").
- `level` / `notify` are allowed only for watch.

Update the module docstring example and `allowed` keys. Add the French messages and their English to
`i18n_en.py`.

- [ ] **Step 4: Run the tests and check they pass**

Run: `uv run pytest -q`. Expected: all pass (the existing `auto` tests included).

- [ ] **Step 5: Commit** — `git commit -m "Add the action, level and notify keys to cleanup rules"`

---

### Task 2: The engine evaluates watch rules separately

**Files:**
- Modify: `src/seedkit/engine.py` (`FIELD_LABELS`, `_facts`, `Evaluation`, `evaluate`), `src/seedkit/service.py:82`
- Test: `tests/test_engine.py`

**Interfaces:**
- Consumes: `Rule.watch`, `Rule.auto` (Task 1).
- Produces:
  - `Evaluation.watch: list[RuleResult]` (default empty), one entry per watch rule in file order, `blocked`
    always empty;
  - `Evaluation.results` keeps only the `propose` / `auto` rules;
  - facts `tracker_error` (`t.tracker_status in TRACKER_ERROR_STATUSES`) and `complete` (`t.amount_left == 0`);
  - `FIELD_LABELS["tracker_error"] = "tracker en erreur"` and `FIELD_LABELS["complete"] = "terminé"`.

- [ ] **Step 1: Write the failing tests** (reuse `library()` from `tests/test_engine.py`)

```python
WATCH = RULES + """
  - name: Low ratio
    action: watch
    when: { ratio: "< 0.1" }
"""

def test_watch_ignores_gates_and_never_proposes(session):
    library(session, extra=[torrent("z" * 40, tracker="other.acme.org", ratio=0.0, **OLD)])  # tracker without H&R rule
    ev = engine.evaluate(session, parse(WATCH), now=NOW)
    watched = {m.torrent.hash for m in ev.watch[0].matches}
    assert {"z" * 40, "k" * 40, "n" * 40} <= watched  # no H&R rule, protected, H&R not met
    assert "z" * 40 not in {m.torrent.hash for m in ev.candidates}
    assert all(r.rule.name != "Low ratio" for r in ev.results)
    assert ev.watch[0].blocked == {}

def test_watch_global_condition_unknown_is_idle(session):
    library(session)  # no free space stored
    rs = parse("rules:\n  - {name: Disk, action: watch, when: {disk_free: '< 1 TiB'}}")
    ev = engine.evaluate(session, rs, now=NOW)
    assert ev.watch[0].inactive and not ev.watch[0].matches

def test_new_fields(session):
    library(session, extra=[torrent("e" * 40, tracker_status=4, amount_left=5, **OLD)])
    rs = parse("rules:\n  - {name: T, action: watch, when: {tracker_error: true, complete: false}}")
    assert [m.torrent.hash for m in engine.evaluate(session, rs, now=NOW).watch[0].matches] == ["e" * 40]
```

Check that `4` is in `qbit.TRACKER_ERROR_STATUSES`, and adjust the value if not.

- [ ] **Step 2: Run and check they fail** — `uv run pytest tests/test_engine.py -q`

- [ ] **Step 3: Implement**

In `evaluate`, watch rules go through `_global_gate` and `_eval` on every torrent. They skip `protected`,
`eligible` and `claimed`. `_select` keeps the default sort (size, largest first). In `service._autoclean`,
`r.auto` keeps working thanks to the property.

- [ ] **Step 4: Run all tests** — `uv run pytest -q`, all pass.

- [ ] **Step 5: Commit** — `"Evaluate watch rules without the cleanup safety gates"`

---

### Task 3: Default watch rules, fallback and migration

**Files:**
- Modify: `src/seedkit/rulesfile.py`
- Test: `tests/test_rulesfile.py` (create)

**Interfaces:**
- Consumes: Tasks 1 and 2.
- Produces:
  - `rulesfile.WATCH_FR` / `rulesfile.WATCH_EN`: YAML list items (text) of the six default watch rules. They are
    inserted at the top of `rules:` in `TEMPLATE_FR` / `TEMPLATE_EN`, and the template header explains `action`.
  - `rulesfile.default_watch(lang: str) -> tuple[Rule, ...]`.
  - `rulesfile.load(settings, create=False)`: a missing file returns `("", parse(template of get_lang()), [])`
    instead of an empty `RuleSet`. Nothing is written.
  - `rulesfile.effective(settings, session) -> tuple[RuleSet | None, list[tuple[str, str]]]`: `load(create=False)`.
    If the file exists, has no watch rule, and `KeyValue("rules.watch_migrated")` is unset, the default watch
    rules are prepended in memory.
  - `rulesfile.migrate(settings, session) -> bool`: the same condition, but it rewrites the file through
    `rulesedit.prepend` (Task 5 — until then, insert the text block right after the `rules:` line) and
    `save`, then sets the flag. When the file has no watch rule but the flag is set, it does nothing. Returns
    True when it wrote.

Default rules (FR names / EN names):

| FR | EN | when | level |
|---|---|---|---|
| H&R en danger | H&R at risk | `{hnr: at_risk}` | critical |
| Retirés du tracker | Removed from the tracker | `{unregistered: true}` | critical |
| Erreurs qBittorrent | qBittorrent errors | `{state: [error, missingFiles]}` | warning |
| Tracker en erreur | Tracker errors | `{tracker_error: true}` | warning |
| Bloqués sur les métadonnées | Stuck on metadata | `{state: metaDL, age: "> 1h"}` | warning |
| Téléchargements morts | Dead downloads | `{complete: false, seeders: 0, inactive: "> 7d"}` | warning |

All six have `action: watch` and `notify: true`. The existing "Retirés du tracker" propose rule is kept: one
name per rule is enforced, so the propose rule keeps its name and the watch rule is named as above. The
propose rule in the templates is renamed "Retirés du tracker (suppression)" / "Removed from the tracker
(delete)". The migration applies to the old propose rule only when its name collides: it renames it with the
same suffix.

- [ ] **Step 1: Write the failing tests**
  - `test_defaults_match_old_watchlist`: build a library covering each `analytics.problem` case:
    - at risk;
    - unregistered;
    - `state="error"`;
    - `state="missingFiles"`;
    - `tracker_status` in error;
    - `metaDL` added 2 h ago;
    - dead download (`amount_left>0`, `num_complete=0`, `last_activity` 8 days ago);
    - plus a paused torrent that is not at risk, and a healthy one.

    Assert that the set of hashes matched by the default watch rules equals
    `{t.hash for t, _, _ in analytics.watchlist(session, NOW)}`. This test is deleted in Task 4 along with
    `watchlist`.
  - `test_missing_file_uses_template_without_writing`.
  - `test_effective_prepends_defaults_until_migrated`.
  - `test_migrate_once_and_respects_deletion`: migrate → the file has the 6 watch rules plus a `.bak`; remove
    them all, then `migrate` again → returns False, and `effective` has no watch rule.
  - `test_migrate_renames_colliding_rule`: a file with a propose rule named "Retirés du tracker" → after
    migration it is named "Retirés du tracker (suppression)" and still parses.
  - `test_migrate_skips_invalid_file`: a file with errors → `migrate` returns False and writes nothing.

- [ ] **Step 2: Run and check they fail** — `uv run pytest tests/test_rulesfile.py -q`

- [ ] **Step 3: Implement**

- [ ] **Step 4: Run all tests** — `uv run pytest -q`

- [ ] **Step 5: Commit** — `"Ship default watch rules and migrate existing rules files"`

---

### Task 4: `watch.py` replaces `analytics.watchlist` everywhere

**Files:**
- Create: `src/seedkit/watch.py`
- Modify:
  - `src/seedkit/views.py` (`dashboard`, `watch_groups`);
  - `src/seedkit/web/app.py` (`render`: nav badge + `rulesfile.migrate`; `/watch`);
  - `src/seedkit/web/api.py` (`/watch`, dashboard `watch_count`);
  - `src/seedkit/notify.py` (`check_alerts`, `summary_text`, `maybe_send_summary`);
  - `src/seedkit/analytics.py` (delete `problem` and `watchlist`, plus their now-unused constants and imports);
  - `src/seedkit/web/templates/watch.html`;
  - `tests/test_analytics.py`, `tests/test_notify.py`, `tests/test_web.py`, `tests/test_rulesfile.py`.
- Test: `tests/test_watch.py` (create)

**Interfaces:**
- Consumes: `rulesfile.effective` (Task 3), `engine.evaluate` / `Evaluation.watch` (Task 2).
- Produces:

```python
@dataclass
class WatchItem:
    torrent: Torrent
    tracker: str          # display name (Catalog.name)
    hnr: HnrResult
    reasons: list[str]    # Match.reasons

@dataclass
class WatchView:
    groups: list[WatchGroup]   # enabled watch rules with ≥1 match; critical first, then file order
    errors: list[tuple[str, str]]  # rules file errors (empty when valid)
    @property
    def count(self) -> int: ...   # distinct torrent hashes

@dataclass
class WatchGroup:
    rule: Rule
    index: int            # position in `rules:` (link to /rules/rules/{index})
    items: list[WatchItem]
    @property
    def critical(self) -> bool: ...   # rule.level == "critical"

def evaluate(session: Session, settings: Settings, now: int | None = None) -> WatchView
```

- `evaluate` caches its result in the process when `now is None`. The cache key is the language, the rules
  file `st_mtime_ns` (or None), `max(Snapshot.ts)`, the migration flag and `int(time.time()) // 300`. This keeps
  the nav badge cheap (one full evaluation costs ~0.2 s on 340 torrents).
- `views.watch_groups` is removed. Templates, the API and `notify` use `WatchView`.
- API `/api/watch` keeps its list shape:
  `[{"reason": rule.name, "critical": bool, "rule": index, "items": [...]}]`. Nothing changes in the TUI.
- `notify.check_alerts(session, settings, now)`: only groups whose `rule.notify` is true; key
  `f"{hash}|{rule.name}"`, label `f"{torrent.name} — {rule.name}"`.
- `notify.summary_text(session, settings, now=None)` gains `settings`; "À surveiller : {n}" uses `view.count`.
- `watch.html`:
  - group title = rule name, linking to `/rules/rules/{index}`;
  - subtitle = `engine._summary(rule.when)` (rename it `summary` and make it public);
  - an error banner linking to `/rules/yaml` when `view.errors` is not empty;
  - the empty state links to `/rules`;
  - the reannounce / recheck forms are unchanged.
- `render()` calls `rulesfile.migrate(settings, session)` before computing the badge. It is cheap once the flag
  is set: return right after reading `KeyValue`.

- [ ] **Step 1: Write the failing tests** in `tests/test_watch.py`:
  - `test_groups_follow_rules`: two watch rules, with a torrent matching both → it is in both groups, and
    `view.count` counts it once. Critical groups come first.
  - `test_disabled_and_empty_rules_hidden`.
  - `test_invalid_file_gives_errors_not_crash`: write invalid YAML → `view.groups == []`, `view.errors` is
    non-empty, and `GET /watch` (TestClient, `create_app(settings, start_jobs=False, client=FakeClient())`)
    returns 200 with a link to `/rules/yaml`.
  - `test_alerts_only_for_notify_rules`: a `notify: false` watch rule never triggers `send` (monkeypatch
    `notify.send`). A `notify: true` rule triggers once, not at the second call.
  - `test_api_watch_shape`: `reason` / `critical` / `rule` / `items`.

- [ ] **Step 2: Run and check they fail** — `uv run pytest tests/test_watch.py -q`

- [ ] **Step 3: Implement**, then update every caller. Delete `test_defaults_match_old_watchlist` and the
  `watchlist` / `problem` tests in `tests/test_analytics.py`, and update the `notify` tests to the new signatures.

- [ ] **Step 4: Run all tests** — `uv run pytest -q`; and check `grep -rn "watchlist\|analytics.problem" src`
  is empty.

- [ ] **Step 5: Commit** — `"Build the watch page from watch rules"`

---

### Task 5: `rulesedit.py`: edit one rule in the YAML text

**Files:**
- Create: `src/seedkit/rulesedit.py`
- Test: `tests/test_rulesedit.py`

**Interfaces:**
- Produces (every function takes and returns the whole file text, `section` is `"protect"` or `"rules"`, and
  `IndexError` / `LookupError` mean "no such rule"):

```python
KEY_ORDER = ("name", "action", "enabled", "level", "notify", "when", "keep", "select", "delete_files", "grace")
def rules_of(text: str, section: str) -> list[dict]
def upsert(text: str, section: str, rule: dict, index: int | None = None, expected_name: str | None = None) -> str
def remove(text: str, section: str, index: int, expected_name: str) -> str
def move(text: str, index: int, delta: int, expected_name: str) -> str          # rules section only
def set_enabled(text: str, section: str, index: int, enabled: bool, expected_name: str) -> str
def prepend(text: str, rules: list[dict]) -> str                                  # used by rulesfile.migrate
class StaleRule(Exception): ...   # the rule at `index` is no longer named `expected_name`
```

- Output: the header comment of the current language's template, followed by
  `yaml.safe_dump({"version": 1, "protect": ..., "rules": ...}, sort_keys=False, allow_unicode=True, width=120)`.
- Each rule's keys are written in `KEY_ORDER` order, and unknown keys go after them in their original order.
- `enabled: true` and `action: propose` are omitted, so the output stays close to what people write by hand.
- `upsert` with `index=None` appends. `move` clamps to the bounds.
- `rulesfile.migrate` (Task 3) switches to `prepend`.

- [ ] **Step 1: Write the failing tests**
  - `test_round_trip_parses_identically`: for each template (FR/EN), `parse(upsert(t, "rules", rules_of(t,
    "rules")[1], 1, name))` equals `parse(t)`.
  - `test_upsert_append_and_replace`.
  - `test_move_and_clamp`.
  - `test_remove`.
  - `test_set_enabled`.
  - `test_stale_rule_refused`: `expected_name` that does not match → `StaleRule`.
  - `test_unknown_keys_kept`.

- [ ] **Step 2: Run and check they fail**

- [ ] **Step 3: Implement**, then switch `rulesfile.migrate` to `prepend`.

- [ ] **Step 4: Run all tests** — `uv run pytest -q`

- [ ] **Step 5: Commit** — `"Add helpers that edit a single rule in the rules file"`

---

### Task 6: The "Règles" page: list, toggle, order, delete, YAML

**Files:**
- Modify:
  - `src/seedkit/web/app.py`: new routes; move `/cleanup/rules*` to `/rules/yaml*`; `GET /cleanup/rules`
    answers 301 → `/rules/yaml`.
  - `src/seedkit/web/templates/base.html`: nav entry
    `("rules", "/rules", "list", _("Règles"))` in "Outils" before Nettoyage. Pick a different existing icon
    from `icons.html` if one fits better.
  - `src/seedkit/web/templates/cleanup.html`: "Modifier les règles" links to `/rules`.
  - `src/seedkit/web/templates/rules_editor.html`: form actions point to `/rules/yaml`.
  - `src/seedkit/web/static/seedkit.css`.
- Create: `src/seedkit/web/templates/rules.html`
- Test: `tests/test_web.py`

**Interfaces:**
- Consumes: `rulesedit.*` (Task 5), `rulesfile.effective` / `save`, `engine.evaluate`, `engine.summary`.
- Routes:
  - `GET /rules`;
  - `POST /rules/{section}/{index}/toggle`;
  - `POST /rules/{section}/{index}/delete`;
  - `POST /rules/rules/{index}/move` (form `delta`: -1 or 1);
  - every POST carries a hidden `name` (expected name);
  - `GET /rules/yaml`, `POST /rules/yaml`, `POST /rules/yaml/check`.
- Page content:
  - two sections, Protections and Règles, in file order;
  - per rule:
    - its name;
    - an effect badge: "Surveiller" (neutral), "Proposer" (info), "Auto · {grace}" (warning colour);
    - `engine.summary(rule.when)`;
    - the current count: watch → `len(matches)`; propose/auto → `len(matches)` plus "{n} écartés" from
      `sum(blocked.values())`; protect → number of hashes in `evaluation.protected` with that name;
    - `inactive` shown when set;
    - an enabled switch, ↑/↓ (rules only), "Modifier" (`/rules/{section}/{index}`) and "Supprimer" (with
      `hx-confirm` or a JS `confirm`).
  - Header buttons: "Nouvelle règle" (`/rules/new`), "Nouvelle protection" (`/rules/new?section=protect`) and
    "Éditer le YAML".
  - If the file has errors: only a banner with a link to `/rules/yaml` (the form-based actions are hidden).
- `StaleRule` / `IndexError` → redirect back to `/rules` with the toast "La règle a changé entre-temps,
  recharge la page." Nothing is written.

- [ ] **Step 1: Write the failing tests** (TestClient, `settings` fixture):
  - `test_rules_page_lists_rules_with_effects`;
  - `test_toggle_move_delete_write_the_file` (re-parse the file after each call);
  - `test_stale_index_refused` (post with a wrong `name` → file unchanged, toast);
  - `test_old_editor_url_redirects` (`GET /cleanup/rules` → 301 to `/rules/yaml`);
  - `test_yaml_editor_still_saves`.

- [ ] **Step 2: Run and check they fail**

- [ ] **Step 3: Implement**

- [ ] **Step 4: Run all tests + look at it**

Run `uv run pytest -q`. Then run `uv run seedkit serve` against a copy of the database
(`SEEDKIT_DB=<scratch copy> SEEDKIT_CLEANUP_RULES=<scratch copy>`, write locks left off) and check `/rules` in
both themes and in EN.

- [ ] **Step 5: Commit** — `"Add a rules page to list, enable, order and delete rules"`

---

### Task 7: Rule form with live preview

**Files:**
- Create: `src/seedkit/rulesform.py`, `src/seedkit/web/templates/rule_form.html`,
  `src/seedkit/web/templates/partials/rule_preview.html`
- Modify: `src/seedkit/web/app.py`, `src/seedkit/web/static/seedkit.css`
- Test: `tests/test_rulesform.py`, `tests/test_web.py`

**Interfaces:**
- Consumes: `ruleset.FIELDS`, `ACTIONS`, `LEVELS`, `KEEP_STRATEGIES`, `DUPLICATE_KINDS`, `HNR_VALUES`;
  `engine.FIELD_LABELS`; `rulesedit.upsert`; `engine.evaluate`.
- Produces:

```python
@dataclass
class Row:
    field: str
    op: str
    value: str   # op ∈ (">=", "<=", ">", "<", "==", "!=", "..", "in", "contains", "regex", "is", "is_not")

def operators(kind: str) -> tuple[str, ...]
# numeric kinds: >= <= > < == != ..  · str/tags/hnr/duplicate: in · text: contains regex · bool: is is_not

def to_form(rule: dict) -> dict
# {"name", "action", "level", "notify", "keep", "select", "delete_files", "grace", "rows": list[Row], "advanced": str | None}
# `advanced` holds the YAML of `when` when it uses any/all/not; `rows` is then empty

def from_form(form: Mapping[str, Any]) -> tuple[dict, list[tuple[str, str]]]
# form keys: name, action, level, notify, keep, select_order_by, select_until_free, select_limit,
#            delete_files, grace, field[], op[], value[], advanced
# returns (rule dict ready for rulesedit.upsert, errors keyed "name", "rows[i]", "advanced", …)
```

Value encoding back to the YAML condition:
- numeric: `f"{op} {value}"`, or `value` as typed for `..` (it must contain `..`);
- `in`: comma-separated → a list when there are several values, a scalar otherwise;
- `contains`: `value`;
- `regex`: `"~" + value`;
- `is` / `is_not`: `True` / `False`.

Two rows on the same field are an error ("une seule condition par champ ; utilise le YAML pour combiner"). After
encoding, `from_form` validates by calling `ruleset.parse` on a one-rule document and maps parse errors back to
the right key.

- Routes:
  - `GET /rules/new[?section=protect]`;
  - `GET /rules/{section}/{index}`;
  - `POST /rules/{section}/{index}` and `POST /rules/new` (save: on errors, re-render with the messages next to
    the fields, status 200; on success, redirect to `/rules` with the toast "Règle enregistrée");
  - `POST /rules/preview` (HTMX, `hx-trigger="input changed delay:500ms, load"`).
- Preview: evaluate a `RuleSet` made of the file's protections plus this single rule. Show:
  - for watch, the matched torrents (name, tracker, size, reasons);
  - for propose/auto, the matches plus the blocked reasons with counts;
  - for protect, the number of protected torrents.

  Limit the list to 50 rows, with "et {n} autres".
- Form UI:
  - the fields for `name`, then the effect as radio buttons (hidden for protect);
  - `level` / `notify` shown only for watch; `select` / `delete_files` / `grace` shown only for propose/auto,
    using a few lines of inline JS that toggle the visibility;
  - the auto reminder text: "Suppression automatique après le délai de grâce, seulement si
    SEEDKIT_ALLOW_DELETE=true. Les garde-fous s'appliquent toujours.";
  - `keep` shown when a row has `field == "duplicate"`;
  - the field selector lists `FIELD_LABELS` and changes the operator list (operators per kind embedded as JSON);
  - "+ Condition" clones a row template; "×" removes a row;
  - advanced mode: a `<textarea name="advanced">` replaces the rows, with a link "Revenir aux lignes" disabled
    when the YAML uses any/all/not.

- [ ] **Step 1: Write the failing tests** in `tests/test_rulesform.py`:
  - `test_round_trip_simple_rule` (dict → `to_form` → simulated form → `from_form` gives the same dict);
  - `test_each_kind_encodes`: one row per kind — `ratio < 0.1`, `size 1..5 GiB`, `tracker in "A, B"`,
    `name regex 1080p`, `unregistered is`, `duplicate in same_title`, `hnr in at_risk`;
  - `test_advanced_condition_round_trips`: `when: {any: [{ratio: "< 0.1"}, {not: {tag: keep}}]}` →
    `advanced` set, rows empty, saved back unchanged;
  - `test_errors_point_to_rows`: a bad size on row 1 → an error keyed `rows[1]`;
  - `test_duplicate_field_refused`.

  In `tests/test_web.py`:
  - `test_create_watch_rule_from_form` (POST /rules/new → the file contains it with `action: watch`, and the
    `/watch` page shows the group);
  - `test_edit_keeps_position`;
  - `test_preview_shows_matches`.

- [ ] **Step 2: Run and check they fail**

- [ ] **Step 3: Implement**

- [ ] **Step 4: Run all tests + look at it** (same manual check as Task 6: create a `ratio < 0.1` watch rule
  against the database copy and see it on `/watch`).

- [ ] **Step 5: Commit** — `"Edit rules with a form and a live preview"`

---

### Task 8: Docs, translations, final checks

**Files:**
- Modify: `README.md` (cleanup rules section → "Règles": `action`, `level`, `notify`, `tracker_error`,
  `complete`, the Règles page, the default watch rules), `CLAUDE.md` (architecture: `watch.py`,
  `rulesedit.py`, `rulesform.py`; the watch page = watch rules), `src/seedkit/i18n_en.py`.

- [ ] **Step 1:** `uv run pytest tests/test_i18n.py -q`, and add any missing English.
- [ ] **Step 2:** `uv run ruff check . && uv run ruff format --check .` → clean; `uv run pytest -q` → all pass.
- [ ] **Step 3:** Update README and CLAUDE.md. No real tracker names.
- [ ] **Step 4: Commit** — `"Document rules with effects and the rules page"`
