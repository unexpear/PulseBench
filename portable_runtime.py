# SPDX-License-Identifier: GPL-3.0-or-later
"""Prepare a PyInstaller onedir tree for Linux. Never modify system libraries."""
import argparse
from pathlib import Path
import re
import subprocess

# Desktop graphics, libc and friends must come from one coherent distribution.
# CPython, its extension modules and the Qt wheel stay in the application.
def strip_host_libs(app):
    root = app / '_internal'
    if not (app / 'PulseBench').is_file() or root.is_symlink() or not (root / 'PySide6').is_dir():
        raise ValueError('Expected a PulseBench PyInstaller onedir build')
    removed = []
    for path in root.glob('*.so*'):
        if path.name.startswith(('libpython3.', 'libQt6', 'libpyside6.', 'libshiboken6.')):
            continue
        removed.append(path.name)
        path.unlink()
    print(f'Using system versions of {len(removed)} host libraries')

def requirements(app):
    # Include executables, Python extensions, plugins, optional probes and helpers.
    for path in app.rglob('*'):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open('rb') as f:
            if f.read(4) != b'\x7fELF':
                continue
        info = subprocess.check_output(['readelf','-W','--version-info',str(path)],env={'LC_ALL':'C','PATH':'/usr/bin:/bin'})
        versions = [tuple(map(int, v.split(b'.'))) for v in re.findall(rb'Name: GLIBC_([0-9.]+)', info)]
        if versions:
            yield max(versions), path.relative_to(app)

if __name__ == '__main__':
    args = argparse.ArgumentParser()
    args.add_argument('app', type=Path)
    args.add_argument('--check-only', action='store_true')
    args.add_argument('--max-glibc', help='Fail if a binary needs a newer glibc symbol')
    opts = args.parse_args()
    if not opts.check_only:
        strip_host_libs(opts.app)
    entries = sorted(requirements(opts.app), reverse=True)
    if not entries:
        raise SystemExit('No versioned ELF runtime found')
    print('Highest GLIBC symbol version', '.'.join(map(str,entries[0][0])), 'in', entries[0][1])
    if opts.max_glibc:
        limit = tuple(map(int, opts.max_glibc.split('.')))
        failed = [str(p) for v,p in entries if v>limit]
        if failed:
            raise SystemExit('Above target glibc version: '+', '.join(failed))
