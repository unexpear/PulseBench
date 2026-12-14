# SPDX-License-Identifier: GPL-3.0-or-later
"""Read public Phoronix catalog metadata and reference results, not user uploads."""
from dataclasses import dataclass
import json, math, os, platform, re, shutil, subprocess, urllib.request, urllib.parse
from pathlib import Path
import xml.etree.ElementTree as ET

ENDPOINT='https://openbenchmarking.org/f/client.php'
REPOS=('pts','system')
RESULT_ID=re.compile(r'[0-9]{7,10}-[A-Z0-9][A-Z0-9-]{4,85}',re.I)
PROFILE_ID=re.compile(r'(?:pts|system)/[a-z0-9][a-z0-9-]{0,72}-[0-9]+(?:\.[0-9]+){0,4}')
MAX_BYTES=12*1024*1024
EXAMPLES=('2611113-NE-SONU2657583','2603239-NE-9800X3D3943')

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def api(action, **fields):
    if action not in ('repo_index','clone_openbenchmarking_result','acquire_test','acquire_suite'):
        raise ValueError('Only public metadata and results can be requested.')
    if action=='repo_index' and (set(fields)!={'repo'} or fields['repo'] not in REPOS):
        raise ValueError('Unknown official catalog.')
    if action=='clone_openbenchmarking_result' and (set(fields)!={'i'} or not RESULT_ID.fullmatch(fields['i'])):
        raise ValueError('Invalid public result ID.')
    if action in ('acquire_test','acquire_suite') and (set(fields)!={'i'} or not PROFILE_ID.fullmatch(fields['i'])):
        raise ValueError('Invalid official profile ID.')
    req=urllib.request.Request(ENDPOINT,urllib.parse.urlencode(
        {'r':action,'client_version':10860,**fields}).encode('ascii'),
        headers={'User-Agent':'PhoronixTestSuite/Nesseby','Content-Type':'application/x-www-form-urlencoded','Accept':'application/json'})
    try:
        with urllib.request.build_opener(NoRedirect()).open(req,timeout=18) as response:
            buf=response.read(MAX_BYTES+1)
    except OSError as original:
        # Some systems' bundled Qt/Python OpenSSL builds cannot resolve the
        # host trust store. Retry the same read using host curl with TLS on.
        curl=shutil.which('curl',path='/usr/bin:/bin')
        if not curl:raise
        host_env=os.environ.copy()
        host_env.pop('LD_LIBRARY_PATH',None);host_env.pop('LD_LIBRARY_PATH_ORIG',None)
        clean=subprocess.run([curl,'--disable','--silent','--show-error','--fail','--proto','=https',
            '--max-redirs','0','--max-time','18','--max-filesize',str(MAX_BYTES),
            '--user-agent','PhoronixTestSuite/Nesseby','--data-binary',req.data.decode('ascii'),ENDPOINT],
            env=host_env,capture_output=True,timeout=22,check=False)
        if clean.returncode!=0:raise OSError('Could not reach OpenBenchmarking securely with Python or the host HTTPS client.') from original
        buf=clean.stdout
    if len(buf)>MAX_BYTES:raise ValueError('OpenBenchmarking response is too large.')
    try:data=json.loads(buf)
    except (ValueError,UnicodeError):raise ValueError('OpenBenchmarking did not return public data. You can import a saved Phoronix XML file instead.') from None
    if not isinstance(data,dict):raise ValueError('Unexpected OpenBenchmarking response.')
    return data

def result_id(value):
    value=value.strip()
    if value.lower().startswith('https://'):
        u=urllib.parse.urlsplit(value)
        if u.netloc!='openbenchmarking.org' or not u.path.startswith('/result/'):
            raise ValueError('Use a public OpenBenchmarking.org result link or ID.')
        value=u.path[len('/result/'):].strip('/')
    if not RESULT_ID.fullmatch(value):raise ValueError('Use a public OpenBenchmarking.org result link or ID.')
    return value.upper()

@dataclass(frozen=True)
class Score:
    profile:str
    description:str
    args:str
    units:str
    direction:str
    system:str
    hardware:str
    software:str
    value:float
    passes:tuple=()
    def key(self):
        norm=lambda s:' '.join(s.casefold().split())
        return (norm(self.profile),norm(self.description),self.args.strip(),norm(self.units),norm(self.direction))

def run_context():
    try: release=platform.freedesktop_os_release()
    except OSError: release={}
    return {k:v for k,v in {
        'OS': release.get('PRETTY_NAME') or release.get('NAME'),
        'Image': release.get('IMAGE_ID') or release.get('OSTREE_VERSION') or release.get('BUILD_ID') or release.get('IMAGE_VERSION'),
        'Kernel': platform.release(), 'Session': os.environ.get('XDG_SESSION_TYPE'),
    }.items() if v}

def context_lines(context):
    return ' · '.join(f'{k}: {context[k]}' for k in ('OS','Image','Kernel','Session') if context.get(k)) or 'Not recorded'

def context_changes(a,b):
    return [k for k in ('OS','Image','Kernel','Session') if a.get(k) and b.get(k) and a[k]!=b[k]]

def pass_details(score):
    if not score.passes:return 'Individual pass values unavailable.'
    vals=', '.join(format(v,'.6g') for v in score.passes)
    n=len(score.passes)
    if n==1:return f'1 recorded pass: {vals}. No repeatability estimate.'
    return f'{n} recorded passes: {vals}. Range: {min(score.passes):.6g}–{max(score.passes):.6g} {score.units}.'

def unpack(buf):
    if isinstance(buf,str):buf=buf.encode()
    if len(buf)>MAX_BYTES or re.search(br'<!\s*(?:DOCTYPE|ENTITY)',buf,re.I):
        raise ValueError('Unsafe or unusually large result XML.')
    root=ET.fromstring(buf)
    if root.tag!='PhoronixTestSuite':raise ValueError('Not a Phoronix composite.xml result.')
    sys={s.findtext('Identifier',''):(s.findtext('Hardware',''),s.findtext('Software','')) for s in root.findall('System')}
    out=[]
    for r in root.findall('Result'):
        ident=r.findtext('Identifier','')
        if not ident:continue
        for e in r.findall('Data/Entry'):
            try: value=float(e.findtext('Value'))
            except (TypeError,ValueError):continue
            if not math.isfinite(value):continue
            label=e.findtext('Identifier','')
            hw,sw=sys.get(label,('',''))
            try: raw=tuple(float(i) for i in e.findtext('RawString','').split(':') if i)
            except ValueError:raw=()
            out.append(Score(ident,r.findtext('Description',''),r.findtext('Arguments',''),r.findtext('Scale',''),r.findtext('Proportion',''),label,hw,sw,value,raw if all(math.isfinite(i) for i in raw) else ()))
    return out

def xml_file(path):
    with Path(path).open('rb') as f:return unpack(f.read(MAX_BYTES+1))

def public(value):
    ident=result_id(value)
    response=api('clone_openbenchmarking_result',i=ident)
    try: xml=response['openbenchmarking']['result']['composite_xml']
    except (KeyError,TypeError):raise ValueError('No public result found for this ID.') from None
    if not isinstance(xml,str):raise ValueError('Public result is not valid XML.')
    return unpack(xml)

def compatible(local,reference):
    choices={}
    for s in reference:choices.setdefault(s.key(),[]).append(s)
    return [(s,r) for s in local for r in choices.get(s.key(),())]

def catalog_entries(data,repo):
    out=[]
    for group,kind in (('tests','Test'),('suites','Suite')):
        source=data.get(group,{})
        if not isinstance(source,dict):continue
        for k,v in source.items():
            if not isinstance(v,dict):continue
            versions=v.get('versions',[])
            if not versions:continue
            ident=f'{repo}/{k}-{versions[0]}'
            if not PROFILE_ID.fullmatch(ident):continue
            platforms=v.get('supported_platforms',[])
            available=(not platforms or 'Linux' in platforms) and v.get('status') not in ('Deprecated','Broken')
            out.append((ident,v.get('title') or k,v.get('test_type','Suite' if kind=='Suite' else 'Other'),kind,v.get('description',''),available))
    return out

def catalog(bundle,refresh=False):
    out=[];fresh=False
    for repo in REPOS:
        if refresh:
            try:
                rows=catalog_entries(api('repo_index',repo=repo),repo)
                if not rows:raise ValueError('Catalog is empty.')
                out.extend(rows);fresh=True;continue
            except (OSError,ValueError,TypeError,KeyError):pass
        p=bundle/'pts'/'ob-cache'/'openbenchmarking.org'/f'{repo}.index'
        if p.is_file():out.extend(catalog_entries(json.loads(p.read_text(encoding='utf-8')),repo))
    return sorted(out,key=lambda row:(row[3],row[1].casefold())),fresh
