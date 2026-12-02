# YAML Rules Editor Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A CodeMirror 6 editor for rules YAML (file page and rule-form condition) with syntax colouring, line
numbers, server-side validation and lint shown on the right line, context-aware completion and a help panel.

**Architecture:**
- `rulesdoc.py` documents every field and key, served as `/rules/schema.json`.
- `ruleslint.py` turns `ruleset.parse` errors and extra lint warnings into line/column diagnostics, served as
  `/rules/lint`.
- `web/static/rules-editor.js` is an ES module on top of CodeMirror 6. Its packages are vendored as plain ESM
  files and resolved by an import map (no build). It consumes both endpoints.

**Tech Stack:** Python 3, FastAPI + Jinja, PyYAML (`yaml.compose` for positions), CodeMirror 6 (vendored ESM + import
map), pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-12-02-yaml-editor-design.md`

## Global Constraints

- No CDN, no build step: the CodeMirror 6 ESM files are committed under `src/seedkit/web/static/vendor/codemirror6/`
  (one directory per package, with its `LICENSE`). They are fetched by `scripts/vendor_codemirror.py` (stdlib only,
  pinned versions, sha512 integrity check). The server never downloads anything.
- The validation shown never diverges from saving: lint errors come from `ruleset.parse`. Lint **warnings** never
  block a save.
- French source text via `tr()` / `_()`, English in `i18n_en.py` (completeness test). Strings used by JS go through
  `js_strings()` or the schema JSON.
- Without JS the `<textarea>` stays usable and visible.
- Diagnostics use 0-based `line` / `col` (CodeMirror convention).
- `uv run ruff check . && uv run ruff format src tests` and `uv run pytest -q` are clean after every task.
  Do not run `ruff format` on `docs/`.

## Review Focus

1. **Error path that points to a missing node** (`rules[3].when` when `when:` is absent, `rules` as a whole):
   fall back to the nearest existing parent, or line 0, and never crash. Test in Task 2.
2. **Condition scope with leading blank lines or comments:** positions stay relative to the condition text.
   Test in Task 2.
3. **Non-mapping YAML** (`- a`, a scalar, an empty text): one error, no 500. Test in Task 2.
4. **Lint request on a very large or binary-ish paste:** limit the text to 200 KB, return a single error, never
   a 500. Test in Task 2.
5. **Out-of-order lint responses:** an older response must not overwrite a newer one (request counter in JS).
   Manual check in Task 4.
6. **Browser without import maps, or a vendored file missing:** the plain textarea stays usable. Test in
   Task 3: every import-map target exists on disk.

---

### Task 1: Field documentation and `/rules/schema.json`

**Files:**
- Create: `src/seedkit/rulesdoc.py`
- Modify: `src/seedkit/web/app.py` (route), `src/seedkit/i18n_en.py`, `tests/test_i18n.py` (keys from `rulesdoc`)
- Test: `tests/test_rulesdoc.py`

**Interfaces:**
- Produces:
  - `rulesdoc.FIELD_HELP: dict[str, tuple[str, str]]`: field → (French help sentence, example value as YAML text,
    e.g. `'"< 0.1"'`, `'"> 7d"'`, `"at_risk"`, `"true"`);
  - `rulesdoc.KEY_HELP: dict[str, str]`: rule / select / top keys → French help;
  - `rulesdoc.COMBINATOR_HELP: dict[str, str]`;
  - `rulesdoc.schema() -> dict`, translated with `tr()` in the current language.

    Shape:

    ```
    {"fields": {name: {"kind", "label", "help", "example", "operators": [...], "values": [...] | None,
                       "global": bool}},
     "combinators": {name: help},
     "rule_keys": {key: {"help", "values": [...] | None, "actions": [...]}},   # actions where the key is allowed
     "protect_keys": [...],
     "select_keys": {key: help},
     "top_keys": {key: help}}
    ```

  - `values`: `hnr` → `HNR_VALUES`; `duplicate` → `DUPLICATE_KINDS`; bool → `["true", "false"]`.
  - Rule key values: `action` → `ACTIONS`, `level` → `LEVELS`, `keep` → `KEEP_STRATEGIES`.
  - `actions` per key: `select`, `grace`, `delete_files` → `["propose", "auto"]` (`grace` → `["auto"]`);
    `level`, `notify` → `["watch"]`; others → all.
  - `GET /rules/schema.json` → `JSONResponse(rulesdoc.schema())`.

- [ ] **Step 1: Write the failing tests**
  - `test_every_field_and_key_documented`:
    - `set(FIELD_HELP) == set(ruleset.FIELDS)`;
    - every key accepted by `ruleset._rule` (the `allowed` set: name, when, enabled, delete_files, keep, select,
      auto, grace, action, level, notify) is in `KEY_HELP`;
    - `{"any", "all", "not"} == set(COMBINATOR_HELP)`.
  - `test_examples_are_valid`: for each field, `ruleset.parse(f"rules:\n  - name: x\n    when: {{ {field}:
    {example} }}")` does not raise.
  - `test_schema_operators_match_the_form`: `schema()["fields"][f]["operators"] ==
    list(rulesform.operators(kind))`.
  - `test_schema_endpoint_in_english`: `GET /rules/schema.json` with cookie / `lang=en` returns English help for
    `ratio`. Check how `/lang/{code}` sets the language in `tests/test_i18n.py` and reuse that.

- [ ] **Step 2: Run and check they fail** — `uv run pytest tests/test_rulesdoc.py -q`
- [ ] **Step 3: Implement** — `rulesdoc.py`, the route, the EN strings, and add
  `{h for h, _ in FIELD_HELP.values()} | set(KEY_HELP.values()) | set(COMBINATOR_HELP.values())` to `used_keys()`
  in `tests/test_i18n.py`.
- [ ] **Step 4: Run all tests** — `uv run pytest -q`
- [ ] **Step 5: Commit** — `"Document every rule field and serve the rules schema"`

---

### Task 2: Line-accurate validation and lint, `/rules/lint`

**Files:**
- Create: `src/seedkit/ruleslint.py`
- Modify: `src/seedkit/web/app.py` (route), `src/seedkit/ruleset.py` (suggestion for unknown fields),
  `src/seedkit/i18n_en.py`
- Test: `tests/test_ruleslint.py`

**Interfaces:**
- Consumes: `ruleset.parse`, `RuleSetError.errors` (path, message).
- Produces:

```python
@dataclass(frozen=True)
class Diagnostic:
    line: int; col: int; end_line: int; end_col: int
    severity: str   # "error" | "warning"
    message: str

MAX_TEXT = 200_000
def lint(text: str, scope: str = "file") -> list[Diagnostic]   # scope: "file" | "condition"
```

- `POST /rules/lint` (form `text`, `scope`) → `{"ok": not any error, "diagnostics": [asdict(d) …]}`.
- Path → position:
  1. parse the error path (`rules[2].when.ratio`, `protect[0].name`, `rules`, `version`, `ligne 4` / `line 4`
     from a YAML error) into segments;
  2. walk the `yaml.compose` node tree. A mapping segment matches a key node by value, and an index segment
     indexes a sequence;
  3. the last segment highlights the **key** node when the message comes from an unknown field or key, and the
     **value** node otherwise;
  4. a missing segment falls back to the deepest node found; an unparsable path falls back to (0, 0).

  YAML syntax errors use `exc.problem_mark` (and `context_mark` when there is no problem mark).
- Condition scope: build `{"rules": [{"name": "_", "when": <condition>}]}` in memory. Parse the condition text
  with `yaml.compose` on its own and map paths under `rules[0].when` onto the condition's own nodes, so positions
  are relative to what the user typed.
- Warnings:
  - duplicate key in a mapping: walk the composed tree and compare key values per mapping. Message: "clé en
    double : « {key} » (seule la dernière compte)";
  - empty or missing `when` on a rule whose action is propose/auto. Message: "cette règle vise tous les
    torrents";
  - a tab in indentation: "tabulation dans l'indentation (utilise des espaces)".
- `ruleset._condition`'s unknown-field message gains a suggestion when
  `difflib.get_close_matches(key, FIELDS, n=1, cutoff=0.6)` finds one: "champ inconnu : tu voulais dire
  « {match} » ?". Otherwise it keeps the current message.
- Text over `MAX_TEXT` → a single error at (0, 0): "texte trop long".

- [ ] **Step 1: Write the failing tests** (each asserts exact `line` / `col`):
  - `test_unknown_field_points_to_key_with_suggestion`: line 6 is `    when: { ratoi: "< 1" }` → error at
    `(6, 12)` (the key position — compute the expected column from the test text with `.index("ratoi")`), and
    the message contains "ratio";
  - `test_bad_value_points_to_value`;
  - `test_yaml_syntax_error_position`;
  - `test_duplicate_key_warning` (and `ok` stays True through the route);
  - `test_empty_when_warning_only_for_cleanup` (none for watch);
  - `test_tab_warning`;
  - `test_condition_scope_positions` (leading comment line + `ratio: oops` on line 1 → line 1);
  - `test_missing_node_falls_back` (`rules: [{name: x}]` → "condition manquante" on the rule item's line, no
    crash);
  - `test_non_mapping_and_empty_text` (`- a`, `42`, `""` → no exception; `""` in file scope is valid);
  - `test_too_long`;
  - `test_lint_route_shape`;
  - `test_warnings_do_not_block_save` (POST `/rules/yaml` with a duplicate key file → saved).
- [ ] **Step 2: Run and check they fail** — `uv run pytest tests/test_ruleslint.py -q`
- [ ] **Step 3: Implement**
- [ ] **Step 4: Run all tests** — `uv run pytest -q`
- [ ] **Step 5: Commit** — `"Lint rules YAML with line-accurate diagnostics"`

---

### Task 3: Vendor CodeMirror 6, import map, theme, visible fallback

**Files:**
- Create:
  - `scripts/vendor_codemirror.py`;
  - `src/seedkit/web/static/vendor/codemirror6/**` (the script's output, plus `versions.json`);
  - `src/seedkit/web/codemirror.py`.
- Modify:
  - `src/seedkit/web/templates/base.html` (`{% block head %}{% endblock %}` before `</head>`);
  - `src/seedkit/web/templates/macros.html` (macro `editor_assets()`);
  - `src/seedkit/web/app.py` (`GZipMiddleware(minimum_size=1024)`; the Jinja global `IMPORT_MAP`);
  - `src/seedkit/web/static/seedkit.css` (`.code-editor` fallback with a border and a `--surface-2` background).
- Test: `tests/test_web.py`, `tests/test_vendor.py`

**Interfaces:**
- Produces:
  - `seedkit.web.codemirror.PACKAGES: dict[str, str]`: package name → path of its ESM entry relative to its package
    directory. Values:
    - `"@codemirror/state": "dist/index.js"`, and the same for every `@codemirror/*` and `@lezer/*` package;
    - `"@marijn/find-cluster-break": "src/index.js"`;
    - `"style-mod": "src/style-mod.js"`;
    - `"crelt": "index.js"`;
    - `"w3c-keyname": "index.js"`.
  - `seedkit.web.codemirror.VERSIONS: dict[str, str]`, pinned:

    | package | version | package | version |
    |---|---|---|---|
    | `@codemirror/autocomplete` | 6.20.4 | `@codemirror/view` | 6.43.15 |
    | `@codemirror/commands` | 6.11.1 | `@lezer/common` | 1.5.5 |
    | `@codemirror/language` | 6.13.1 | `@lezer/highlight` | 1.2.5 |
    | `@codemirror/lang-yaml` | 6.1.3 | `@lezer/lr` | 1.4.12 |
    | `@codemirror/lint` | 6.9.8 | `@lezer/yaml` | 1.0.4 |
    | `@codemirror/search` | 6.7.2 | `@marijn/find-cluster-break` | 1.0.4 |
    | `@codemirror/state` | 6.7.6 | `style-mod` | 4.1.4 |
    | `@codemirror/streamparser` | 6.0.0 | `crelt` | 1.0.7 |
    |  |  | `w3c-keyname` | 2.2.8 |

  - `seedkit.web.codemirror.import_map() -> dict`:
    `{"imports": {pkg: f"/static/vendor/codemirror6/{pkg}/{entry}"}}`.
  - The macro `editor_assets()` writes `<script type="importmap">{{ IMPORT_MAP | tojson }}</script>`, then
    `<script type="module" src="/static/rules-editor.js"></script>`.
  - `scripts/vendor_codemirror.py` imports `PACKAGES` / `VERSIONS` from `seedkit.web.codemirror`. For each
    package it:
    - fetches `https://registry.npmjs.org/<pkg>/<version>` (with `dist.tarball`, `dist.integrity`);
    - downloads the tarball and checks the sha512;
    - extracts the entry file and `LICENSE` (or `LICENSE.md` / `LICENSE.txt`) into
      `static/vendor/codemirror6/<pkg>/`.

    It also writes `versions.json`. It runs from a scratch directory with `python -I`.

- [ ] **Step 1: Write the failing tests**
  - `tests/test_vendor.py::test_import_map_targets_exist`: every path of `import_map()` exists under
    `src/seedkit/web/static`, and has a license next to it.
  - `tests/test_vendor.py::test_versions_file_matches_pins`: `versions.json` equals `VERSIONS`.
  - `tests/test_vendor.py::test_every_import_is_mapped`: for each vendored file, every bare `import … from '<name>'`
    / `from "<name>"` specifier is a key of `import_map()["imports"]`. Use a regex on the source and ignore
    comments, i.e. lines starting with `*` or `//`.
  - `tests/test_web.py::test_editor_assets_only_on_editor_pages`: `/rules/yaml` and `/rules/new` contain
    `type="importmap"` and `rules-editor.js`; `/` does not.
  - `tests/test_web.py::test_static_is_gzipped`: `GET /static/vendor/codemirror6/@codemirror/view/dist/index.js`
    with `Accept-Encoding: gzip` → `content-encoding: gzip`.
- [ ] **Step 2: Run and check they fail**
- [ ] **Step 3: Implement** — module, script (run it once to vendor the files), macro, head block, gzip, fallback CSS.
  `rules-editor.js` does not exist yet: create it with `export {}` so the page does not 404.
- [ ] **Step 4: Run all tests** — `uv run pytest -q`
- [ ] **Step 5: Commit** — `"Vendor CodeMirror 6 as ES modules with an import map"`

---

### Task 4: `rules-editor.js`: editor, lint, completion, help panel

**Files:**
- Modify: `src/seedkit/web/static/rules-editor.js`, `src/seedkit/web/app.py` (`js_strings()`: editor UI strings),
  `src/seedkit/i18n_en.py`, `src/seedkit/web/static/seedkit.css` (`.cm-*` theme, `tok-*` colours, help panel,
  diagnostics list, completion info)

**Interfaces:**
- Consumes: `/rules/schema.json`, `/rules/lint` (Tasks 1–2), the import map (Task 3).
- Produces: the module auto-attaches to every `textarea[data-editor]` on load (`data-editor="file"` |
  `"condition"`). It finds its help panel (`[data-help-panel]`) and diagnostics list (`[data-diagnostics]`) in the
  same `[data-editor-root]` container.
  - It mirrors the document into the textarea and dispatches `input` on it (300 ms debounce), so htmx previews and
    `syncKeep` keep working.
  - It exposes `window.SeedkitEditor.refresh()` for the rule form (when the YAML box becomes visible).

The behaviour follows the spec's "Éditeur (client)" section:
- **Extensions**:
  - `lineNumbers`, `highlightActiveLine`, `highlightActiveLineGutter`, `history`, `foldGutter`, `bracketMatching`;
  - `indentUnit.of("  ")`;
  - `keymap.of([indentWithTab, ...defaultKeymap, ...historyKeymap, ...searchKeymap, ...completionKeymap,
    ...lintKeymap])`;
  - `yaml()`;
  - `syntaxHighlighting(HighlightStyle.define(…, {all: …}))`, using `tags` → classes `tok-key`, `tok-string`,
    `tok-number`, `tok-bool`, `tok-comment`, `tok-punct`;
  - `EditorView.updateListener` (mirror the textarea);
  - a `Mod-s` key that calls `form.requestSubmit()`.
- **Context** `context(state, pos) -> {where: "when" | "rule" | "select" | "top" | "protect", key, isValue}`. It
  walks `syntaxTree(state).resolveInner(pos, -1)` up through `Pair` / `BlockMapping` / `FlowMapping` /
  `BlockSequence` and reads the `Key` text of each enclosing pair, so it knows e.g. `rules > [] > when > any > []`.
  Check the exact node names in `@lezer/yaml`'s `dist/index.js` (`nodeNames`). In condition scope, the root mapping
  is `when`.
- **Completion** source `(ctx) => CompletionResult`:
  - each option has `info` (help, kind, operators, example), rendered as a DOM node;
  - choosing a field inserts `field: example` and selects the example (`apply` callback with a selection);
  - values for enum keys and fields; operator-prefixed examples for numeric fields.
- **Lint**: `linter(async view => …, {delay: 400})` with a request counter that returns the previous diagnostics
  when a response is stale. Diagnostics are mapped from line/col to offsets with `state.doc.line(n + 1).from +
  col`, clamped. The list under the editor shows "n erreur(s) · n avertissement(s)"; a click dispatches a
  selection and focus.
- **Help panel**: the current card (from the context, updated on selection change, 150 ms), then a search box and
  the grouped field list (click = insert at the nearest key position).

- [ ] **Step 1: Implement** (no JS test infrastructure in this project: verification is manual, see Step 2).
- [ ] **Step 2: Check it by hand** on a test server, `127.0.0.1:8339`, running on a copy of `data/`. Kill it by
  PID, never with `pkill`.
  - `node --check` cannot resolve bare imports: instead run
    `node --input-type=module -e "import('…/rules-editor.js')"` with a throwaway import-map loader, or at least
    `node --check` on the file for syntax.
  - Read `/rules/schema.json` and `/rules/lint` with curl.
  - Write down what could not be checked without a browser, for the user.
- [ ] **Step 3: Run all tests** — `uv run pytest -q`
- [ ] **Step 4: Commit** — `"Add the rules editor: completion, lint and help panel"`

---

### Task 5: Use the editor on the YAML page and in the rule form

**Files:**
- Modify:
  - `src/seedkit/web/templates/rules_editor.html` (editor on the left, help panel + `rules_check` preview on the
    right, replacing the static "Aide-mémoire"; diagnostics list under the editor; script attach);
  - `src/seedkit/web/templates/rule_form.html` (advanced box: editor, collapsible help panel under it, "tous les
    champs" link; `SeedkitEditor.refresh()` on switching to YAML);
  - `src/seedkit/web/static/seedkit.css`.
- Test: `tests/test_web.py`

- [ ] **Step 1: Write the failing tests**
  - `test_yaml_page_has_editor_and_help`: the page contains `data-editor="file"`, `data-help-panel` and
    `data-diagnostics`, and no longer the static `Aide-mémoire` table;
  - `test_rule_form_has_condition_editor`: `/rules/new` contains `data-editor="condition"`.
- [ ] **Step 2: Run and check they fail**
- [ ] **Step 3: Implement**
- [ ] **Step 4: Run all tests + manual check** (same test server as Task 4; then kill it by PID).
- [ ] **Step 5: Commit** — `"Use the rules editor on the YAML page and in the rule form"`

---

### Task 6: Docs and final checks

**Files:** `README.md` (rules section: the editor, completion, lint, Ctrl-Space), `CLAUDE.md` (architecture:
`rulesdoc.py`, `ruleslint.py`, `web/static/rules-editor.js`, `vendor/codemirror6` + `scripts/vendor_codemirror.py`).

- [ ] **Step 1:** `uv run ruff check . && uv run ruff format --check src tests && uv run pytest -q`, all clean.
- [ ] **Step 2:** Update the docs. No personal data.
- [ ] **Step 3: Commit** — `"Document the rules editor"`
