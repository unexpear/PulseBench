# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the optional PTS bundle as a desktop user. Only --fetch uses the network."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

from openbench import REPOS, api, catalog_entries
from preflight import acquire

CACHE = Path('phoronix-prep')
TARGET = Path('bundle-benchmark')
COMMIT = '4ec0f4a83b702a6f38f4f660fcb2a53597f8ad2a'
ARCHIVES = {
    'pts.tar.gz': ('https://codeload.github.com/phoronix-test-suite/phoronix-test-suite/tar.gz/'+COMMIT,
                   '1c4a8c6ba52e91eccf9fd4f21df2b3b8b6eb9ca71004d25084c858c3a0f172d0'),
    'smallpt-1.tar.gz': ('https://www.phoronix-test-suite.com/benchmark-files/smallpt-1.tar.gz',
                         '74a6bc8cfd2d2e6269d7b4f323c65345e37fb0950a750a9aefed4b86bf473f68'),
    'c-ray-2.0.tar.gz': ('https://github.com/jtsiomb/c-ray/releases/download/v2.0/c-ray-2.0.tar.gz',
                         '76c1e5f3b1fa49c450cf96d587c14d7ec7d139b7b672633b0f49259119358ad9')}
PROFILE_FILES = ('downloads.xml','install.sh','results-definition.xml','test-definition.xml')
PROFILES = {
    'c-ray-2.0.0': '19523ce92e4bfb27cd2233372c3cf2ffecd0d9ec8da8aa8b9358a515f32b45e5',
    'smallpt-1.2.1': 'd1b1da20fd3ed3b346f2f02fc83708a1ee84d82388cacafa69b0061532c6bace'}

def verify(data, digest, name):
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f'SHA-256 mismatch for {name}')

def packages():
    for line in Path('licenses/debian/matches.tsv').read_text().splitlines():
        target, pkg, version, url, sha, debsha, member, notice, notice_sha, source = line.split('\t')
        if not url.startswith('https://deb.debian.org/') or Path(target).parent not in (Path('.'), Path('lib'), Path('extensions')):
            raise ValueError('Unexpected Debian inventory entry')
        yield target, url, sha, debsha, member, notice, notice_sha

def profile_hash(folder, ident):
    verify(b''.join((folder/name).read_bytes() for name in PROFILE_FILES), PROFILES[ident], ident)

def fetch():
    CACHE.mkdir(exist_ok=True)
    downloads = dict(ARCHIVES)
    for _, url, _, digest, *_ in packages():
        downloads[Path(url).name] = (url, digest)
    for name, (url, digest) in downloads.items():
        path = CACHE/name
        if path.exists():
            verify(path.read_bytes(), digest, name)
            continue
        print('Downloading', name, flush=True)
        data = subprocess.check_output(['curl','--disable','--proto','=https','--max-time','90',
            '--max-filesize','67108864','--retry','2','--fail','--silent','--show-error','--location',url])
        verify(data, digest, name)
        path.write_bytes(data)
    for ident in PROFILES:
        folder = CACHE/ident
        if not folder.exists():
            files = acquire('pts/'+ident, 'Test')
            verify(b''.join(files[n] for n in PROFILE_FILES), PROFILES[ident], ident)
            folder.mkdir()
            for name in PROFILE_FILES:
                (folder/name).write_bytes(files[name])
        profile_hash(folder, ident)
    for repo in REPOS:
        dest = CACHE/(repo+'.index')
        if not dest.exists():
            data = api('repo_index', repo=repo)
            if not catalog_entries(data, repo):
                raise ValueError('Empty catalog for '+repo)
            dest.write_text(json.dumps(data, separators=(',',':')))

def runtime(out):
    # Read only the individually pinned files. No maintainer scripts or system installs.
    for target, url, sha, debsha, member, notice, notice_sha in packages():
        deb = CACHE/Path(url).name
        verify(deb.read_bytes(), debsha, deb.name)
        payload, = (key for key in subprocess.check_output(['ar','t',deb],text=True).splitlines()
                    if key.startswith('data.tar.'))
        blob = subprocess.check_output(['ar','p',deb,payload])
        with tarfile.open(fileobj=io.BytesIO(blob)) as archive:
            info = archive.getmember(member)
            if not info.isfile():
                raise ValueError('Invalid archive member '+member)
            data = archive.extractfile(info).read()
        verify(data, sha, target)
        (out/target).write_bytes(data)
        if target=='php':
            (out/target).chmod(0o755)
        license_path = Path('licenses/debian')/(notice+'.txt')
        verify(license_path.read_bytes(), notice_sha, notice)
        shutil.copy2(license_path, out/'licenses')

def compile_profiles(out, work):
    # Build only the two pinned programs. Never execute downloaded profile scripts.
    for ident in PROFILES:
        name, version = ident.rsplit('-',1)
        profile = CACHE/ident
        profile_hash(profile, ident)
        dest = out/'pts/ob-cache/test-profiles/pts'/ident
        dest.mkdir()
        for filename in PROFILE_FILES:
            shutil.copy2(profile/filename, dest)
        seed = out/'seed/installed-tests/pts'/ident
        seed.mkdir()
        if name=='c-ray':
            src = work/'c-ray-2.0'
            (seed/'c-ray-2.0').mkdir()
            subprocess.run(['gcc','-O3','-ffast-math',src/'c-ray-fast.c','-lpthread','-lm',
                            '-o',seed/'c-ray-2.0/c-ray-fast'],check=True)
            shutil.copy2(src/'sphfract.scn', seed/'c-ray-2.0')
            cmd = 'cd c-ray-2.0 || exit 1\n./c-ray-fast "$@" -i sphfract.scn -o output.ppm'
        else:
            subprocess.run(['g++','-fopenmp','-O3',work/'smallpt.cpp','-o',seed/'smallpt-renderer'],check=True)
            shutil.copy2(work/'LICENSE.txt',out/'licenses/smallpt.txt')
            cmd = './smallpt-renderer 128'
        (seed/name).write_text('#!/bin/sh\n'+cmd+' > "$LOG_FILE" 2>&1\necho $? > ~/test-exit-status\n')
        (seed/name).chmod(0o755)
        # PTS expects the MD5 of install.sh in its local format. SHA-256 is checked above.
        env = {'test_identifier':'pts/'+ident,'test_version':version,
               'install_checksum':hashlib.md5((profile/'install.sh').read_bytes(),usedforsecurity=False).hexdigest()}
        (seed/'pts-install.json').write_text(json.dumps({'test_installation':{'status':'INSTALLED','environment':env}}))

def check(out):
    for target, _, sha, *_ in packages():
        verify((out/target).read_bytes(),sha,target)
    for ident in PROFILES:
        profile_hash(out/'pts/ob-cache/test-profiles/pts'/ident,ident)
    for name in ('php','pts/phoronix-test-suite','seed/installed-tests/pts/c-ray-2.0.0/c-ray-2.0/c-ray-fast',
                 'seed/installed-tests/pts/smallpt-1.2.1/smallpt-renderer'):
        if not os.access(out/name,os.X_OK):
            raise ValueError('Missing executable '+name)
    for repo in REPOS:
        if not catalog_entries(json.loads((out/'pts/ob-cache/openbenchmarking.org'/(repo+'.index')).read_bytes()),repo):
            raise ValueError('Missing catalog '+repo)
    print('Verified PHP inventory, profile inputs, executables and catalog presence.')

def build(work):
    if TARGET.exists() or TARGET.is_symlink():
        raise ValueError('Move the existing bundle-benchmark folder aside before rebuilding.')
    out = work/'bundle'
    for folder in ('pts/ob-cache/test-profiles/pts','pts/ob-cache/openbenchmarking.org',
                   'seed/installed-tests/pts','lib','extensions','licenses','source'):
        (out/folder).mkdir(parents=True)
    for name, (_,digest) in ARCHIVES.items():
        path = CACHE/name
        verify(path.read_bytes(), digest, name)
        with tarfile.open(path) as archive:
            archive.extractall(work, filter='data')
        if name!='pts.tar.gz':
            shutil.copy2(path, out/'source')
    pts = work/('phoronix-test-suite-'+COMMIT)
    for patch in ('paths','tls'):
        subprocess.run(['git','apply',Path('patches',f'phoronix-{patch}.patch').resolve()],
                       cwd=pts,env={**os.environ,'GIT_CEILING_DIRECTORIES':str(work.resolve())},check=True)
    shutil.copytree(pts/'pts-core',out/'pts/pts-core')
    for name in ('phoronix-test-suite','COPYING','README.md'):
        shutil.copy2(pts/name, out/'pts')
    for repo in REPOS:
        shutil.copy2(CACHE/(repo+'.index'), out/'pts/ob-cache/openbenchmarking.org')
    compile_profiles(out, work)
    runtime(out)
    (out/'BUILD-INFO.txt').write_text('Phoronix Test Suite 10.8.6, commit '+COMMIT+
        '\nPHP 8.4.28 from Debian 13. C-Ray 2.0 and Smallpt 1.2.1. See BUILD.md.\n')
    check(out)
    out.rename(TARGET)

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--fetch', action='store_true',help='Download benchmark inputs to phoronix-prep only')
    modes.add_argument('--check', action='store_true',help='Check an existing bundle-benchmark only')
    args = parser.parse_args()
    try:
        if args.fetch: fetch()
        elif args.check: check(TARGET)
        else:
            with tempfile.TemporaryDirectory(dir='.') as tmp:
                build(Path(tmp))
    except (OSError,ValueError,KeyError,subprocess.CalledProcessError,tarfile.TarError) as error:
        raise SystemExit(f'Benchmark bundle unavailable. {error} See BUILD.md.') from error
