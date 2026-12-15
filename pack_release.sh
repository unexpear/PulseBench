#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Build the complete release from the prepared inputs documented in BUILD.md.
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1
export LC_ALL=C.UTF-8
for tool in zip unzip; do command -v "$tool" >/dev/null; done
bash build_desktop.sh --with-benchmarks --with-helper
.venv/bin/python portable_runtime.py dist-local/PulseBench --check-only --max-glibc 2.41
.venv/bin/python collect_notices.py dist-local/PulseBench --strict
cp USAGE.txt release-local/README.txt
# A fresh ZIP prevents files from an earlier build leaking into a new release.
tmp=$(mktemp -d "$PWD/.build/zip.XXXXXXXX")
trap 'rm -r -- "$tmp"' EXIT
version=$(.venv/bin/python - <<'PY'
import ast, re
from pathlib import Path
version, = [ast.literal_eval(x.value) for x in ast.parse(Path('pulsebench.py').read_text()).body
            if isinstance(x,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='VERSION' for t in x.targets)]
if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+',version):
    raise SystemExit('Expected a numeric release version.')
if not Path('USAGE.txt').read_text().startswith('PULSEBENCH '+version+' ') or (
        f'/download/v{version}/PulseBench-{version}-Linux-x86_64.zip' not in Path('README.md').read_text()):
    raise SystemExit('Check guide version and download links before packaging.')
print(version)
PY
)
archive="PulseBench-$version-Linux-x86_64.zip"
(cd release-local && zip -q -X -0 "$tmp/$archive" Install-PulseBench README.txt)
unzip -tq "$tmp/$archive"
mv "$tmp/$archive" .
sha256sum "$archive" > "$archive.sha256"
cat "$archive.sha256"
