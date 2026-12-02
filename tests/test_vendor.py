import json
import re
from pathlib import Path

from seedkit.web import codemirror

STATIC = Path(codemirror.__file__).parent / "static"
VENDOR = STATIC / "vendor" / "codemirror6"
IMPORT = re.compile(r"""^\s*(?:import|export)\b[^'"]*?\bfrom\s*['"]([^'"./][^'"]*)['"]""", re.M)


def test_import_map_targets_exist():
    for pkg, url in codemirror.import_map()["imports"].items():
        path = STATIC / url.removeprefix("/static/")
        assert path.is_file(), pkg
        assert any((VENDOR / pkg / name).is_file() for name in ("LICENSE", "LICENSE.md", "LICENSE.txt")), pkg


def test_versions_file_matches_pins():
    assert json.loads((VENDOR / "versions.json").read_text()) == codemirror.VERSIONS
    assert set(codemirror.VERSIONS) == set(codemirror.PACKAGES)


def test_every_import_is_mapped():
    mapped = set(codemirror.import_map()["imports"])
    for pkg, entry in codemirror.PACKAGES.items():
        source = (VENDOR / pkg / entry).read_text()
        assert set(IMPORT.findall(source)) <= mapped, pkg
