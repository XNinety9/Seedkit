"""Run the Node check of the rules editor module (cursor context, and that every vendored import resolves)."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from seedkit.web import codemirror

HERE = Path(__file__).parent / "js"
WEB = Path(codemirror.__file__).parent


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_editor_module(tmp_path):
    work = tmp_path / "js"
    shutil.copytree(HERE, work)
    imports = {k: (WEB / v.lstrip("/")).as_uri() for k, v in codemirror.import_map()["imports"].items()}
    (work / "map.json").write_text(json.dumps(imports))
    editor = (WEB / "static" / "rules-editor.js").as_uri()
    check = (
        (work / "check_editor.mjs")
        .read_text()
        .replace('new URL("../../src/seedkit/web/static/rules-editor.js", import.meta.url)', json.dumps(editor))
    )
    (work / "check_editor.mjs").write_text(check)
    result = subprocess.run(
        ["node", "--import", "./register.mjs", "check_editor.mjs"], cwd=work, capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stdout + result.stderr
