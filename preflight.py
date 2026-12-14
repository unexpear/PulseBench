# SPDX-License-Identifier: GPL-3.0-or-later
"""Static Phoronix metadata checks and guarded per-profile cleanup.

A compatibility check never runs a profile, support-check.sh, package
manager, or download listed in downloads.xml. Its only remote input is
the signed-transport official profile/suite metadata archive.
"""
import base64,glob,hashlib,io,os,platform,re,shutil,stat,tempfile,zipfile
from pathlib import Path,PurePosixPath
from dataclasses import dataclass,field
import xml.etree.ElementTree as ET
from openbench import api,PROFILE_ID,REPOS,catalog

MAX_CONTENT=4*1024*1024
MAX_PROFILES=45
GENERIC=re.compile(r'[A-Za-z0-9][A-Za-z0-9+_.-]{0,100}')
BARE=re.compile(r'(?:pts|system)/[a-z0-9][a-z0-9-]{0,75}')

def strings(v):
    return [x.strip() for x in (v or '').split(',') if x.strip()]

def safe_xml(buf):
    if len(buf)>MAX_CONTENT or re.search(br'<!\s*(?:ENTITY|DOCTYPE)|<\s*(?:[a-z]+:)?include\b',buf,re.I):
        raise ValueError('Unsafe or unusually large profile XML.')
    return ET.fromstring(buf)

def read_archive(archive,expected):
    files={}
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        total=0
        for n in z.infolist():
            p=PurePosixPath(n.filename)
            mode=n.external_attr>>16
            if (p.is_absolute() or '..' in p.parts or '\\' in n.filename or len(p.parts)!=1
                or not GENERIC.fullmatch(p.name) or n.is_dir()
                or stat.S_IFMT(mode) not in (0,stat.S_IFREG) or p.name in files):
                raise ValueError('Unexpected file layout in official metadata archive.')
            total+=n.file_size
            if len(files)>=48 or total>MAX_CONTENT:raise ValueError('Profile metadata archive is too large.')
            buf=z.read(n)
            if p.suffix.lower()=='.xml':safe_xml(buf)
            files[p.name]=buf
    if expected not in files:raise ValueError('The official profile definition is missing.')
    return files

def acquire(ident,kind):
    key='suite' if kind=='Suite' else 'test'
    data=api('acquire_'+key,i=ident)['openbenchmarking'][key]
    if not isinstance(data,dict) or 'zip' not in data:raise ValueError('The selected metadata is unavailable from OpenBenchmarking.')
    archive=base64.b64decode(data['zip'],validate=True)
    if len(archive)>MAX_CONTENT or hashlib.sha1(archive).hexdigest()!=data.get('sha1_hash'):
        raise ValueError('Official metadata archive did not match its checksum.')
    return read_archive(archive,'suite-definition.xml' if key=='suite' else 'test-definition.xml')

def has_file(name):
    name=name.strip()
    if not name or ('..' in PurePosixPath(name).parts) or len(name)>250:return False
    if name.startswith('/'):
        return any(name.startswith(x) for x in ('/usr/','/lib/','/lib64/','/opt/','/etc/','/dev/')) and bool(glob.glob(name))
    if name.endswith(('.h','.hpp')):
        roots=['/usr/include','/usr/local/include',*glob.glob('/usr/include/*-linux-gnu')]
    elif '.so' in name or name.endswith('.a'):
        roots=['/usr/lib','/usr/lib64','/usr/local/lib',*glob.glob('/usr/lib/*-linux-gnu')]
    elif '/' not in name:
        return bool(shutil.which(name,path='/usr/bin:/bin'))
    else:return False
    return any(glob.glob(os.path.join(p,name)) for p in roots)

def release_family():
    try: report=platform.freedesktop_os_release()
    except OSError:return None
    names=set((report.get('ID','')+' '+report.get('ID_LIKE','')).split())
    for id_,ids in [('fedora',{'bazzite','fedora','rhel','centos','nobara','ublue'}),
                    ('ubuntu',{'ubuntu','debian','linuxmint','pop'}),
                    ('arch',{'arch','manjaro','endeavouros','steamos'}),
                    ('opensuse',{'opensuse','suse','opensuse-tumbleweed'}),
                    ('alpine',{'alpine'})]:
        if names&ids:return id_
    return None

def dep_map(bundle,family):
    folder=bundle/'pts'/'pts-core'/'external-test-dependencies'/'xml'
    def read(tag):
        p=folder/f'{tag}-packages.xml'
        if not p.is_file():return {}
        return {e.findtext('GenericName'):{k.tag:k.text for k in e}
                for e in ET.parse(p).findall('./ExternalDependencies/Package') if e.findtext('GenericName')}
    return read('generic'),read(family) if family else {}

def requirements(needed,generic,vendor,match=has_file):
    missing=[];unknown=[]
    for key in sorted(needed):
        common,specific=generic.get(key,{}),vendor.get(key,{})
        check=(common.get('FileCheck') if key=='build-utilities' else None) or specific.get('FileCheck') or common.get('FileCheck') or ''
        groups=strings(check)
        # Distro package strings are display-only, never passed to a shell or installer.
        packages=specific.get('PackageName') or ''
        if groups:
            gaps=[group for group in groups if not any(match(t) for t in re.split(r'\s+OR\s+',group))]
            if gaps:missing.append(f'{key}: '+', '.join(gaps)+(f' (distro package names: {packages})' if packages else ''))
        else:
            unknown.append(f'{key}'+(f' (distro package names: {packages})' if packages else ''))
    return missing,unknown

@dataclass
class Report:
    target:str
    checked:int=0
    downloads:int=0
    installed_mib:float=0
    metadata:dict=field(default_factory=dict)
    issues:list=field(default_factory=list)
    unknown:list=field(default_factory=list)
    @property
    def allowed(self):return bool(self.checked and not self.issues and self.target in self.metadata)

def check(ident,kind,bundle,base,entries=None,fetch=acquire):
    report=Report(ident)
    if not PROFILE_ID.fullmatch(ident) or kind not in ('Test','Suite'):
        report.issues.append('Select an official versioned test or suite.');return report
    if not shutil.which('setpriv',path='/usr/bin:/bin'):
        report.issues.append('Missing util-linux setpriv; cannot block privilege elevation.')
    rows=entries if entries is not None else catalog(bundle)[0]
    versions={re.sub(r'-[0-9]+(?:\.[0-9]+)*$','',r[0]):(r[0],r[3]) for r in rows}
    arch=platform.machine().lower()
    requested=set();seen=set();stack=set();size_unknown=False

    def choose(name,default='Test'):
        if PROFILE_ID.fullmatch(name):
            stem=re.sub(r'-[0-9]+(?:\.[0-9]+)*$','',name)
            return name,versions.get(stem,(None,default))[1]
        if BARE.fullmatch(name) and name in versions:return versions[name]
        raise ValueError(f'Cannot resolve required official profile: {name}. Refresh the catalog and check again.')

    def visit(name,k):
        nonlocal size_unknown
        if name in stack:raise ValueError('The Phoronix suite has a dependency cycle.')
        if name in seen:return
        if len(seen)>=MAX_PROFILES:raise ValueError(f'This suite exceeds the {MAX_PROFILES}-profile preflight limit.')
        seen.add(name);stack.add(name)
        data=fetch(name,k)
        tag='suite-definition.xml' if k=='Suite' else 'test-definition.xml'
        root=safe_xml(data[tag])
        if k=='Suite':
            info=root.find('SuiteInformation')
            refs=root.findall('./Execute/Test')
            if not refs:raise ValueError(f'{name} lists no invocations.')
            for el in refs:
                pin,sub=choose((el.text or '').strip())
                visit(pin,sub)
                el.text=pin
        else:
            info=root.find('TestProfile')
            if info is None:raise ValueError(f'{name} lacks profile metadata.')
            report.checked+=1
            oses=strings(info.findtext('SupportedPlatforms'))
            cpus=strings(info.findtext('SupportedArchitectures'))
            if oses and platform.system().casefold() not in {v.casefold() for v in oses}:
                report.issues.append(f'{name}: supported OS: '+', '.join(oses))
            norm=lambda s: {'amd64':'x86_64','arm64':'aarch64'}.get(s.casefold(),s.casefold())
            if cpus and arch not in {norm(x) for x in cpus}:
                report.issues.append(f'{name}: supported CPU architectures: '+', '.join(cpus))
            for tag, phase in (('RequiresRootInstall','install'),('RequiresRoot','run')):
                if info.findtext(tag,'').strip().casefold() in ('true','1','yes','on'):
                    report.issues.append(f'{name}: requires administrator access to {phase}; PulseBench will not run it.')
            requested.update(strings(info.findtext('ExternalDependencies')))
            for resource in strings(info.findtext('SystemDependencies')):
                if not has_file(resource):report.unknown.append(f'{name}: could not verify required file {resource}')
            if any(p=='support-check.sh' or p.startswith('support-check_') for p in data): report.unknown.append(f'{name}: has an additional check that only runs during installation.')
            if (info.findtext('RequiresDisplay','').strip().casefold() in ('true','1','yes','on') or
                ((info.findtext('TestType') or '').strip().casefold()=='graphics' and
                 info.findtext('RequiresDisplay','').strip().casefold() not in ('false','0','no','off'))):
                if not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')):
                    report.issues.append(f'{name}: no graphical session detected.')
                elif not glob.glob('/dev/dri/renderD*') and not glob.glob('/dev/nvidia[0-9]*'):
                    report.unknown.append(f'{name}: no GPU render device detected.')
            for size in safe_xml(data['downloads.xml']).findall('.//Package/FileSize') if 'downloads.xml' in data else ():
                try:report.downloads+=max(0,int(size.text))
                except (ValueError,TypeError):size_unknown=True
            if 'downloads.xml' in data and not safe_xml(data['downloads.xml']).findall('.//Package/FileSize'):size_unknown=True
            try:report.installed_mib+=max(0,float(info.findtext('EnvironmentSize','0')))
            except ValueError:size_unknown=True
            extender=info.find('Extends')
            if extender is not None and (extender.text or '').strip():
                pin,sub=choose(extender.text.strip());visit(pin,sub);extender.text=pin
        if info is not None:
            lo=info.findtext('RequiresCoreVersionMin','0').strip()
            hi=info.findtext('RequiresCoreVersionMax','0').strip()
            if (lo.isdigit() and int(lo)>10860) or (hi.isdigit() and 0<int(hi)<=10860):
                report.issues.append(f'{name}: requires a different Phoronix engine version.')
        data[tag]=ET.tostring(root,encoding='utf-8',xml_declaration=True)
        report.metadata[name]=(k,data)
        stack.remove(name)

    try:visit(ident,kind)
    except (ValueError,TypeError,KeyError,OSError,ET.ParseError,zipfile.BadZipFile) as exc:
        report.issues.append(str(exc))
    generic,vendor=dep_map(bundle,release_family())
    missing,unverified=requirements(requested,generic,vendor)
    report.issues.extend(missing)
    report.unknown.extend(unverified)
    if size_unknown:report.unknown.append('Some downloads do not declare their size.')
    free=shutil.disk_usage(base).free
    needed=report.downloads+report.installed_mib*1048576
    if needed>free:report.issues.append(f'Declared download plus install size exceeds free space ({free/1048576:.0f} MiB).')
    return report

def managed(root,parts):
    root=Path(root).resolve(strict=True);p=root
    for stem in parts:
        if not GENERIC.fullmatch(stem):raise ValueError('Invalid app data path.')
        p=p/stem
        if p.is_symlink():raise ValueError('Refusing to follow a symbolic link in benchmark data.')
    return p

def stage(report,root):
    if not report.allowed:raise ValueError('Compatibility check did not pass.')
    for ident,(kind,files) in report.metadata.items():
        if not PROFILE_ID.fullmatch(ident):raise ValueError('Invalid checked profile name.')
        folder='test-suites' if kind=='Suite' else 'test-profiles'
        out=managed(root,(folder,*ident.split('/')))
        out.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.checked-profile-',dir=out.parent) as temp:
            root_temp=Path(temp); fresh=root_temp/'new'
            fresh.mkdir(mode=0o700)
            for name,buf in files.items():
                if not GENERIC.fullmatch(name):raise ValueError('Invalid test metadata name.')
                p=fresh/name;p.write_bytes(buf);p.chmod(0o700 if p.suffix=='.sh' else 0o600)
            previous=root_temp/'previous'
            if out.exists():os.rename(out,previous)
            try:os.rename(fresh,out)
            except OSError:
                if previous.exists():os.rename(previous,out)
                raise

def installed(root):
    if not Path(root).exists():return []
    out=[]
    for repo in REPOS:
        parent=managed(root,('installed-tests',repo))
        if not parent.is_dir():continue
        for p in parent.iterdir():
            ident=repo+'/'+p.name
            if PROFILE_ID.fullmatch(ident) and not p.is_symlink() and p.is_dir():
                out.append(ident)
    return sorted(out)

def remove(root,ident):
    if not PROFILE_ID.fullmatch(ident):raise ValueError('Choose one versioned installed benchmark.')
    p=managed(root,('installed-tests',*ident.split('/')))
    if not p.is_dir():raise FileNotFoundError('This benchmark is not installed.')
    if not shutil.rmtree.avoids_symlink_attacks:raise RuntimeError('Safe folder removal is not available here.')
    shutil.rmtree(p)
