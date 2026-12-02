"""CodeMirror 6, vendored as plain ES modules under static/vendor/codemirror6 and resolved by an import map.

Update with `scripts/vendor_codemirror.py` after changing VERSIONS (no build step, nothing fetched at runtime).
"""

VERSIONS = {
    "@codemirror/autocomplete": "6.20.4",
    "@codemirror/commands": "6.11.1",
    "@codemirror/lang-yaml": "6.1.3",
    "@codemirror/language": "6.13.1",
    "@codemirror/lint": "6.9.8",
    "@codemirror/search": "6.7.2",
    "@codemirror/state": "6.7.6",
    "@codemirror/streamparser": "6.0.0",
    "@codemirror/view": "6.43.15",
    "@lezer/common": "1.5.5",
    "@lezer/highlight": "1.2.5",
    "@lezer/lr": "1.4.12",
    "@lezer/yaml": "1.0.4",
    "@marijn/find-cluster-break": "1.0.4",
    "crelt": "1.0.7",
    "style-mod": "4.1.4",
    "w3c-keyname": "2.2.8",
}

# package → its ES module entry point, relative to the package directory
PACKAGES = {pkg: "dist/index.js" for pkg in VERSIONS if pkg.startswith(("@codemirror/", "@lezer/"))} | {
    "@marijn/find-cluster-break": "src/index.js",
    "crelt": "index.js",
    "style-mod": "src/style-mod.js",
    "w3c-keyname": "index.js",
}

BASE = "/static/vendor/codemirror6"


def import_map() -> dict:
    return {"imports": {pkg: f"{BASE}/{pkg}/{entry}" for pkg, entry in PACKAGES.items()}}
