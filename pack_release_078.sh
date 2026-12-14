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
mkdir -p release-v078
cp release-local/Install-PulseBench release-v078/
cp README-078.txt release-v078/README.txt
# A fresh ZIP prevents files from an earlier build leaking into a new release.
tmp=$(mktemp -d "$PWD/.build/zip.XXXXXXXX")
trap 'rm -r -- "$tmp"' EXIT
archive=PulseBench-0.7.8-Linux-x86_64.zip
(cd release-v078 && zip -q -X -0 "$tmp/$archive" Install-PulseBench README.txt)
unzip -tq "$tmp/$archive"
mv "$tmp/$archive" .
sha256sum "$archive" > "$archive.sha256"
cat "$archive.sha256"
