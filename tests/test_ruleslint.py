from fastapi.testclient import TestClient

from seedkit import ruleslint
from seedkit.web.app import create_app
from tests.fakes import FakeClient

FILE = """\
version: 1
protect:
  - name: Keep
    when: { tag: keep }
rules:
  - name: Low
    when: { ratoi: "< 1" }
  - name: Big
    when:
      size: "> lots"
"""


def where(text, needle, line):
    return line, text.splitlines()[line].index(needle)


def errors(diags):
    return [d for d in diags if d.severity == "error"]


def warnings(diags):
    return [d for d in diags if d.severity == "warning"]


def test_unknown_field_points_to_key_with_suggestion():
    d = errors(ruleslint.lint(FILE))
    first = next(x for x in d if "ratio" in x.message)
    assert (first.line, first.col) == where(FILE, "ratoi", 6)
    assert first.end_col == first.col + len("ratoi")


def test_bad_value_points_to_value():
    d = next(x for x in errors(ruleslint.lint(FILE)) if "taille" in x.message)
    assert (d.line, d.col) == where(FILE, '"> lots"', 9)


def test_yaml_syntax_error_position():
    text = "rules:\n  - name: x\n    when: { ratio: '< 1'\n"
    (d,) = errors(ruleslint.lint(text))
    assert d.line in (2, 3) and "YAML" in d.message


def test_duplicate_key_warning():
    text = "rules:\n  - name: A\n    action: watch\n    when: { ratio: '< 1', ratio: '< 2' }\n"
    (w,) = warnings(ruleslint.lint(text))
    assert w.line == 3 and "ratio" in w.message
    assert errors(ruleslint.lint(text)) == []


def test_empty_when_warning_only_for_cleanup():
    text = "rules:\n  - name: A\n    when: {}\n  - name: B\n    action: watch\n    when:\n"
    w = warnings(ruleslint.lint(text))
    assert [x.line for x in w] == [2]


def test_tab_warning():
    text = "rules:\n\t- name: A\n"
    assert any(x.line == 1 and x.col == 0 for x in warnings(ruleslint.lint(text)))


def test_condition_scope_positions():
    text = "# low ratio\nratio: oops\n"
    (d,) = errors(ruleslint.lint(text, "condition"))
    assert (d.line, d.col) == (1, 7)
    assert ruleslint.lint("ratio: '< 1'\n", "condition") == []
    assert errors(ruleslint.lint("", "condition"))  # a condition is required


def test_condition_scope_nested():
    text = "any:\n  - ratio: '< 1'\n  - not: { seedrs: 3 }\n"
    (d,) = errors(ruleslint.lint(text, "condition"))
    assert (d.line, d.col) == where(text, "seedrs", 2) and "seeders" in d.message


def test_missing_node_falls_back():
    text = "rules:\n  - name: x\n"
    (d,) = errors(ruleslint.lint(text))
    assert d.line == 1


def test_non_mapping_and_empty_text():
    for text in ("- a\n", "42\n"):
        assert errors(ruleslint.lint(text))
    assert ruleslint.lint("") == []
    assert errors(ruleslint.lint("- a\n", "condition"))


def test_too_long():
    (d,) = ruleslint.lint("#" * (ruleslint.MAX_TEXT + 1))
    assert (d.line, d.col, d.severity) == (0, 0, "error")


def test_lint_route_shape(settings):
    client = TestClient(create_app(settings, start_jobs=False, client=FakeClient()))
    data = client.post("/rules/lint", data={"text": FILE, "scope": "file"}).json()
    assert data["ok"] is False
    assert set(data["diagnostics"][0]) == {"line", "col", "end_line", "end_col", "severity", "message"}
    ok = client.post("/rules/lint", data={"text": "ratio: '< 1'", "scope": "condition"}).json()
    assert ok == {"ok": True, "diagnostics": []}


def test_warnings_do_not_block_save(settings):
    client = TestClient(create_app(settings, start_jobs=False, client=FakeClient()))
    text = "rules:\n  - name: A\n    action: watch\n    when: { ratio: '< 1', ratio: '< 2' }\n"
    r = client.post("/rules/yaml", data={"text": text}, follow_redirects=False)
    assert r.status_code == 303 and settings.seedkit_cleanup_rules.read_text() == text


LAUGHS = (
    "a: &a [x, x, x, x, x, x, x, x, x]\n"
    + "".join(f"{n}: &{n} [{', '.join(['*' + p] * 9)}]\n" for p, n in zip("abcdefgh", "bcdefghi", strict=True))
    + "rules: []\n"
)


def test_alias_bomb_is_rejected_quickly():
    import time

    start = time.perf_counter()
    diags = ruleslint.lint(LAUGHS)
    assert time.perf_counter() - start < 2
    assert errors(diags)


def test_recursive_anchor_is_an_error_not_a_crash():
    for text in ("a: &a [*a]\nrules: []\n", "rules:\n- &r {name: x, when: {tracker: A}, sub: *r}\n"):
        assert errors(ruleslint.lint(text))
    assert errors(ruleslint.lint("&w {any: [*w]}\n", "condition"))


def test_parse_rejects_alias_bombs_and_cycles():
    import pytest

    from seedkit.ruleset import RuleSetError, parse

    for text in (LAUGHS, "rules:\n  - name: x\n    when: &w {any: [*w]}\n"):
        with pytest.raises(RuleSetError):
            parse(text)


def test_duplicate_key_error_points_to_the_last_one():
    text = 'rules:\n  - name: A\n    when:\n      size: "> 1 GiB"\n      size: lots\n'
    (d,) = errors(ruleslint.lint(text))
    assert (d.line, d.col) == where(text, "lots", 4)
