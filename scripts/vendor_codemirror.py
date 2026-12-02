"""Fetch the pinned CodeMirror 6 packages from the npm registry into src/seedkit/web/static/vendor/codemirror6.

Usage: uv run python -I scripts/vendor_codemirror.py
Only each package's ES module entry point and its license are copied. Tarballs are checked against the registry's
sha512 integrity before anything is extracted.
"""

import base64
import hashlib
import io
import json
import shutil
import tarfile
import urllib.request
from pathlib import Path

from seedkit.web import codemirror

REGISTRY = "https://registry.npmjs.org"
TARGET = Path(codemirror.__file__).parent / "static" / "vendor" / "codemirror6"
LICENSES = ("LICENSE", "LICENSE.md", "LICENSE.txt")


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "seedkit-vendor-script"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def vendor(pkg: str, version: str, entry: str) -> None:
    meta = json.loads(fetch(f"{REGISTRY}/{pkg}/{version}"))
    tarball = fetch(meta["dist"]["tarball"])
    algorithm, expected = meta["dist"]["integrity"].split("-", 1)
    if algorithm != "sha512" or base64.b64encode(hashlib.sha512(tarball).digest()).decode() != expected:
        raise SystemExit(f"{pkg}@{version}: integrity check failed")
    wanted = {f"package/{entry}": entry} | {f"package/{name}": name for name in LICENSES}
    out = TARGET / pkg
    with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as archive:
        for member in archive.getmembers():
            if member.isfile() and member.name in wanted:
                dest = out / wanted[member.name]
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(archive.extractfile(member).read())
    if not (out / entry).is_file():
        raise SystemExit(f"{pkg}@{version}: {entry} not found in the tarball")
    print(f"{pkg}@{version}")


def main() -> None:
    if TARGET.exists():
        shutil.rmtree(TARGET)
    for pkg, version in codemirror.VERSIONS.items():
        vendor(pkg, version, codemirror.PACKAGES[pkg])
    (TARGET / "versions.json").write_text(json.dumps(codemirror.VERSIONS, indent=2) + "\n")


if __name__ == "__main__":
    main()
