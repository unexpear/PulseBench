# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate an offline inventory of shipped ELF files and their notice references."""
import argparse
from hashlib import sha256
from pathlib import Path


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def table(path, width):
    for line_no, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        fields = line.split('\t')
        if len(fields) != width:
            raise ValueError(f'{path.name} line {line_no} needs {width} fields')
        yield fields


def components(licenses):
    """Release inputs identified by path *and* SHA-256, independent of host packages."""
    for path, checksum, name, references in table(licenses/'runtime.tsv', 4):
        yield '_internal/'+path, checksum, name, references.split()
    for path, pkg, version, _, checksum, _, _, notice, notice_hash, _ in table(licenses/'debian/matches.tsv', 10):
        ref = 'debian/'+notice+'.txt'
        if digest(licenses/ref) != notice_hash:
            raise ValueError(f'Notice checksum mismatch for {pkg}')
        yield 'benchmark/'+path, checksum, f'Debian {pkg} {version}', [ref]


# These executables are built locally from source. Paths describe their intended
# provenance. The build scripts check inputs, and the inventory records outputs.
LOCAL = {
    'PulseBench': ('PulseBench and PyInstaller bootloader', ['LICENSE', 'licenses/PyInstaller.txt']),
    'benchmark/quick-probe': ('PulseBench quick probe', ['LICENSE']),
    'benchmark/graphics-probe': ('PulseBench graphics probe', ['LICENSE']),
    'net-accounting/traffic': ('Traffic helper', ['licenses/GPL-2']),
    'net-accounting/traffic.bpf.o': ('Traffic eBPF program', ['licenses/GPL-2']),
    'benchmark/seed/installed-tests/pts/c-ray-2.0.0/c-ray-2.0/c-ray-fast':
        ('C-Ray 2.0', ['licenses/GPL-3', 'benchmark/source/c-ray-2.0.tar.gz']),
    'benchmark/seed/installed-tests/pts/smallpt-1.2.1/smallpt-renderer':
        ('Smallpt', ['benchmark/licenses/smallpt.txt', 'benchmark/source/smallpt-1.tar.gz']),
}


def collect(root, strict=False):
    root = Path(root)
    licenses = root/'licenses'
    expected = {}
    for path, checksum, name, references in components(licenses):
        if path in expected:
            raise ValueError(f'Duplicate manifest entry for {path}')
        expected[path] = checksum, name, ['licenses/'+s for s in references]
    issues, records, found = [], [], set()
    for path in sorted(root.rglob('*')):
        if path.is_symlink():
            if not path.resolve().is_relative_to(root.resolve()) or not path.exists():
                issues.append(f'External or dangling link {path.relative_to(root)}')
            continue
        if not path.is_file():
            continue
        with path.open('rb') as f:
            if f.read(4) != b'\x7fELF':
                continue
        rel = str(path.relative_to(root))
        found.add(rel)
        checksum = digest(path)
        if rel in LOCAL:
            name, references = LOCAL[rel]
            status = 'Build output'
        elif rel in expected and checksum == expected[rel][0]:
            _, name, references = expected[rel]
            status = 'SHA-256 match'
        else:
            name, references, status = 'Unverified component', [], 'Review'
            issues.append(f'Unknown file or changed checksum for {rel}')
        for ref in references:
            target = root/ref
            if not target.is_file() or target.is_symlink() or target.stat().st_size == 0:
                issues.append(f'Missing notice or source {ref} for {rel}')
        records.append(f'{rel} • {name} • {status} • {checksum} • '+', '.join(references))
    required = {'PulseBench', 'benchmark/quick-probe', 'benchmark/graphics-probe'}
    if any(p.startswith(('benchmark/lib/', 'benchmark/extensions/', 'benchmark/seed/'))
           or p == 'benchmark/php' for p in found):
        required.update(p for p in (*expected, *LOCAL) if p.startswith('benchmark/'))
        for ref in ('benchmark/pts/COPYING', 'licenses/debian/sources.tsv'):
            if not (root/ref).is_file():
                issues.append('Missing benchmark notice or metadata '+ref)
    if any(p.startswith('net-accounting/') for p in found):
        required.update(p for p in LOCAL if p.startswith('net-accounting/'))
    if not any(p.startswith('_internal/') for p in found):
        issues.append('No runtime libraries found')
    issues.extend('Missing executable or library '+p for p in sorted(required-found))
    lines = ['PulseBench native binary inventory', '',
             'Checksums match the reference files in licenses/runtime.tsv and licenses/debian/matches.tsv.',
             'Build outputs are listed by role with their calculated hash. Their source inputs are checked separately.',
             'See LICENSES.txt for scripts, source references and software notices.', '',
             f'{len(records)} ELF files. {len(issues)} items requiring review.', *issues, '', *records]
    (licenses/'INVENTORY.txt').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    print(lines[6])
    if strict and issues:
        raise SystemExit('\n'.join(issues))
    return issues


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path, help='PulseBench onedir application folder')
    parser.add_argument('--strict', action='store_true', help='Fail for unmapped binaries or missing notices')
    opts = parser.parse_args()
    collect(opts.root, opts.strict)
