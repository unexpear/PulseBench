#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Local desktop build from a clean source checkout. No installation or downloads.
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1
export XDG_CACHE_HOME="$PWD/.build/cache"
py=.venv/bin/python
benchmarks=0
helper=0
for opt in "$@"; do
    case "$opt" in
        --with-benchmarks) benchmarks=1 ;;
        --with-helper) helper=1 ;;
        *) echo "Usage: bash build_desktop.sh [--with-helper] [--with-benchmarks]" >&2; exit 2 ;;
    esac
done
if [[ ! -x "$py" || ! -f sources.txt ]]; then
    echo 'Run in a clean source checkout with a prepared .venv. See BUILD.md.' >&2
    exit 1
fi
for tool in gcc readelf tar gzip sha256sum; do
    command -v "$tool" >/dev/null || { echo "Missing build tool: $tool" >&2; exit 1; }
done
if (( benchmarks )); then
    "$py" pack_benchmark.py --check
fi
if (( helper )); then
    "$py" - <<'PY'
from pathlib import Path
from setup_actions import helper_action
try:
    helper_action(Path('net-accounting'))
except (ValueError, OSError) as e:
    raise SystemExit(f'{e} See the optional helper build in BUILD.md.') from e
PY
fi
mkdir -p .build release-local
work=$(mktemp -d .build/desktop.XXXXXXXX)
trap 'rm -r -- "$work"' EXIT
"$py" -m PyInstaller --name PulseBench --onedir --noconfirm --log-level WARN \
    --add-data "$PWD/report_template.html":. --specpath "$work" --workpath "$work" \
    --distpath dist-local "$PWD/pulsebench.py"
app=dist-local/PulseBench
mkdir -p "$app"/{benchmark,source,licenses}
if (( benchmarks )); then
    cp -a bundle-benchmark/. "$app/benchmark/"
fi
bash build_probes.sh "$app/benchmark"
if (( helper )); then
    mkdir -p "$app/net-accounting"
    cp net-accounting/{traffic,traffic.bpf.o,traffic.c,traffic.bpf.c,pulsebench-traffic@.service,pulsebench-traffic@.socket,build.sh} "$app/net-accounting/"
fi
cp README-078.txt "$app/README.txt"
cp LICENSE LICENSES.txt "$app/"
# Limit the export to reviewed files, including the native Steam launcher.
"$py" - "$app/source" <<'PYTHON'
from pathlib import Path
import shutil, sys
root = Path.cwd()
out = Path(sys.argv[1])
names = set(Path('sources.txt').read_text().splitlines())
required = {'LICENSE', 'sources.txt', 'README.md', 'BUILD.md', 'pulsebench-game',
            'pack_release_078.sh', 'build_desktop.sh', 'portable_runtime.py', 'LICENSES.txt'}
if missing := required - names:
    raise SystemExit(f'Missing source entries: {sorted(missing)}')
for name in sorted(names):
    src = Path(name)
    if src.is_absolute() or '..' in src.parts or not src.is_file() or src.resolve()!=root/src:
        raise SystemExit(f'Unexpected source path: {name}')
    (out/src).parent.mkdir(exist_ok=True, parents=True)
    shutil.copy2(src, out/src)
PYTHON
cp -a "$app/source/licenses/." "$app/licenses/"
"$py" portable_runtime.py "$app"
"$py" collect_notices.py "$app"
tar -C "$app" --sort=name --owner=0 --group=0 --numeric-owner \
    --mtime="@${SOURCE_DATE_EPOCH:-0}" -cf - . | gzip -n > "$work/payload.tar.gz"
digest=$(sha256sum "$work/payload.tar.gz" | cut -d' ' -f1)
bytes=$(wc -c < "$work/payload.tar.gz")
gcc -std=c11 -Wall -Wextra -O2 -DBUNDLE_BYTES="$bytes" "-DBUNDLE_SHA=\"$digest\"" \
    installer.c -o "$work/Install-PulseBench"
cat "$work/payload.tar.gz" >> "$work/Install-PulseBench"
mv "$work/Install-PulseBench" release-local/Install-PulseBench
sha256sum release-local/Install-PulseBench
