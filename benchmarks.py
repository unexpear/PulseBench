# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline, allowlisted Phoronix benchmark runner. No shell or third-party uploads."""
import json, math, os, re, shutil, signal, subprocess, sys, threading, time
from pathlib import Path
from xml.sax.saxutils import escape
from urllib.parse import urlsplit
from openbench import PROFILE_ID,xml_file
from preflight import stage

PROFILES = {
    "smallpt": ("Smallpt · CPU render", "pts/smallpt-1.2.1", "", "Short render test · 128 samples"),
    "c-ray": ("C-Ray · CPU render", "pts/c-ray-2.0.0", "c-ray.resolution=1080p;c-ray.rays=16", "Sustained CPU load · 1080p, 16 rays per pixel"),
}
REV = 'pts-10.8.6-v1'
COMPARABLE = ('Complete', 'Results saved')

def bundle_dir():
    if getattr(sys,'frozen',False): return Path(sys.executable).resolve().parent/'benchmark'
    source=Path(__file__).resolve().parent
    dev=source/'bundle-benchmark'
    return dev if dev.is_dir() else source.parent/'benchmark'

def prepare(bundle,base,online=False,seed_ident=None):
    php=bundle/'php'
    if not php.is_file() or not (bundle/'pts/phoronix-test-suite').is_file():
        raise RuntimeError('The benchmark bundle is missing. Run the full PulseBench installer.')
    b=base/'phoronix'/REV
    for path in (b,b/'home',b/'installed-tests',b/'test-results',b/'download-cache',b/'profiling-state',b/'php-conf'):
        path.mkdir(parents=True,exist_ok=True)
    if seed_ident:
        dst=b/'installed-tests'/seed_ident
        if not (dst/'pts-install.json').is_file():
            shutil.copytree(bundle/'seed/installed-tests'/seed_ident,dst,dirs_exist_ok=True)
    with (b/'php-conf/extensions.ini').open('w', encoding='utf-8') as f:
        for name in ('simplexml','dom','xml','ctype','posix','curl','sockets'):
            f.write('extension="'+str(bundle/'extensions'/f'{name}.so').replace('"','\\"')+'"\n')
    cfg=b/'user-config.xml'
    network='FALSE' if online else 'TRUE'
    proxy=''
    if online:
        value=os.environ.get('https_proxy') or os.environ.get('HTTPS_PROXY') or ''
        if value:
            parsed=urlsplit(value)
            if parsed.scheme=='http' and parsed.hostname and parsed.port and not parsed.username:
                proxy=f'<ProxyAddress>{escape(parsed.hostname)}</ProxyAddress><ProxyPort>{parsed.port}</ProxyPort>'
    def d(x): return escape(str(b/x) + '/')
    cfg.write_text(f'''<?xml version="1.0"?>
<PhoronixTestSuite><Options>
<OpenBenchmarking><AnonymousUsageReporting>FALSE</AnonymousUsageReporting><AllowResultUploadsToOpenBenchmarking>FALSE</AllowResultUploadsToOpenBenchmarking><AlwaysUploadSystemLogs>FALSE</AlwaysUploadSystemLogs></OpenBenchmarking>
<Installation><EnvironmentDirectory>{d('installed-tests')}</EnvironmentDirectory><CacheDirectory>{d('download-cache')}</CacheDirectory><SearchMediaForCache>FALSE</SearchMediaForCache></Installation>
<Testing><ResultsDirectory>{d('test-results')}</ResultsDirectory><AlwaysUploadResultsToOpenBenchmarking>FALSE</AlwaysUploadResultsToOpenBenchmarking><SaveSystemLogs>FALSE</SaveSystemLogs><SaveTestLogs>TRUE</SaveTestLogs><SleepTimeBetweenTests>6</SleepTimeBetweenTests></Testing>
<BatchMode><SaveResults>TRUE</SaveResults><OpenBrowser>FALSE</OpenBrowser><UploadResults>FALSE</UploadResults><PromptForTestIdentifier>FALSE</PromptForTestIdentifier><PromptForTestDescription>FALSE</PromptForTestDescription><PromptSaveName>FALSE</PromptSaveName><RunAllTestCombinations>FALSE</RunAllTestCombinations><Configured>TRUE</Configured></BatchMode>
<TestResultValidation><DynamicRunCount>FALSE</DynamicRunCount><MinimalTestTime>1</MinimalTestTime></TestResultValidation>
<Networking><NoInternetCommunication>{network}</NoInternetCommunication><NoNetworkCommunication>{network}</NoNetworkCommunication>{proxy}</Networking>
<Server><PhoromaticStorage>{d('profiling-state')}</PhoromaticStorage></Server>
</Options></PhoronixTestSuite>''',encoding='utf-8')
    return b

def results(result_dir):
    scores=[]
    for path in sorted(result_dir.glob('test-logs/**/*.log')):
        s=path.read_text(errors='replace')
        for number in re.findall(r'Rendering took:\s*[0-9.]+\s*seconds\s*\(([0-9.]+) milliseconds\)',s):
            scores.append(float(number)/1000)
    if scores:return scores
    # Result XML is the benchmark suite's fallback for profiles with different log output.
    import xml.etree.ElementTree as ET
    f=result_dir/'composite.xml'
    if f.is_file():
        try:
            for value in ET.parse(f).findall('.//Result/Data/Entry/Value'):
                score=float(value.text)
                if score>0:scores.append(score)
        except (ValueError,TypeError,ET.ParseError):pass
    return scores

def official_result(result_dir, ident):
    """PTS preserves the per-pass values in RawString, even without a Samples line."""
    import xml.etree.ElementTree as ET
    try:
        root=ET.parse(result_dir/'composite.xml')
        for result in root.findall('Result'):
            if result.findtext('Identifier') != ident or result.findtext('Scale') != 'Seconds':
                continue
            entry=result.find('Data/Entry')
            if entry is None: continue
            avg=float(entry.findtext('Value'))
            raw=[float(i) for i in entry.findtext('RawString','').split(':')]
            if all(math.isfinite(v) and v>0 for v in [avg,*raw]):
                return avg,len(raw)
    except (OSError,ValueError,TypeError,ET.ParseError):
        pass
    return None

def run(name, repetitions, base, run_id, cancelled, bundle=None, *, catalog=False, preflight=None):
    if catalog:
        if not PROFILE_ID.fullmatch(name):raise ValueError('Choose an official, versioned test or suite.')
        if os.geteuid()==0:raise RuntimeError('Catalog benchmarks are not supported as root.')
        if preflight is None or not preflight.allowed or preflight.target!=name:
            raise ValueError('Run the compatibility check before starting this official profile.')
        ident,preset=name,''
    else:
        _,ident,preset,_=PROFILES[name]
        if repetitions not in (1,3):raise ValueError('Choose one or three passes.')
    bundle=(bundle or bundle_dir()).resolve()
    b=prepare(bundle,Path(base).resolve(),online=catalog,seed_ident=ident if not catalog else None)
    if catalog:stage(preflight,b)
    run_slug='pulsebench-'+str(run_id)
    logdir=b/'logs';logdir.mkdir(exist_ok=True)
    log=logdir/(run_slug+'.log')
    env={
        'HOME':str(b/'home'), 'PATH':'/usr/bin:/bin', 'LC_ALL':'C.UTF-8',
        'XDG_CONFIG_HOME':str(b/'home/.config'),'XDG_CACHE_HOME':str(b/'home/.cache'),
        'LD_LIBRARY_PATH':str(bundle/'lib'),
        'PHP_BIN':str(bundle/'php'),'PHPRC':str(b/'php-conf'),'PHP_INI_SCAN_DIR':str(b/'php-conf'),
        'PTS_USER_PATH_OVERRIDE':str(b)+'/', 'PTS_TEST_INSTALL_ROOT_PATH':str(b/'installed-tests')+'/',
        'NO_EXTERNAL_DEPENDENCIES':'1','PTS_SILENT_MODE':'1',
        'TEST_RESULTS_NAME':run_slug,
    }
    if not catalog:env['FORCE_TIMES_TO_RUN']=str(repetitions)
    else:
        env['PULSEBENCH_PROFILE_DEFAULTS']='1'
        for key in ('DISPLAY','WAYLAND_DISPLAY','XDG_RUNTIME_DIR','XAUTHORITY','DBUS_SESSION_BUS_ADDRESS','SSL_CERT_FILE'):
            if key in os.environ:env[key]=os.environ[key]
    if preset:env['PRESET_OPTIONS']=preset
    result_dir=b/'test-results'/run_slug
    status='Failed';summary='No score was returned.';started=time.time()
    if cancelled.is_set():return 'Cancelled','Stopped before benchmark launch.',str(log),started
    from quick_tests import thermal
    from telemetry import Sensors
    monitor=Sensors()
    def guard():
        try:return thermal(monitor.temperatures())
        except Exception:return 'Temperature monitor unavailable'
    warning=guard()
    if warning:return 'Stopped',warning,'',started
    with log.open('w',encoding='utf-8') as f:
        f.write(f'PulseBench local benchmark: {ident} | '+('profile defaults' if catalog else f'requested passes: {repetitions}')+'\n')
        f.flush()
        cmd=[str(bundle/'pts/phoronix-test-suite'),'batch-benchmark' if catalog else 'batch-run',ident]
        if catalog:
            limiter=shutil.which('setpriv',path='/usr/bin:/bin')
            if not limiter:raise RuntimeError('The catalog runner needs the system setpriv program (util-linux) to block privilege elevation.')
            cmd=[limiter,'--no-new-privs','--',*cmd]
        proc=subprocess.Popen(cmd,cwd=b,env=env,stdin=subprocess.DEVNULL,stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
        deadline=time.monotonic()+(7200 if catalog else 1800)
        while proc.poll() is None:
            warning=guard()
            if warning or cancelled.wait(.25) or time.monotonic()>=deadline or os.fstat(f.fileno()).st_size>16*1024*1024:
                status='Stopped' if warning else 'Cancelled' if cancelled.is_set() else 'Timed out' if time.monotonic()>=deadline else 'Log limit reached'
                try:os.killpg(proc.pid,signal.SIGTERM)
                except ProcessLookupError:pass
                try:proc.wait(3)
                except subprocess.TimeoutExpired:pass
                # The suite's parent can exit before its renderer does.
                try:os.killpg(proc.pid,signal.SIGKILL)
                except ProcessLookupError:pass
                proc.wait()
                break
        scores=results(result_dir)
        with log.open(encoding='utf-8',errors='replace') as output_file:output=output_file.read(18*1024*1024)
        formal_avg=re.findall(r'Average:\s*([0-9.]+) Seconds',output)
        formal_n=re.findall(r'Samples:\s*(\d+)',output)
        score=official_result(result_dir,ident)
        if score is None and formal_avg and formal_n:
            score=float(formal_avg[-1]),int(formal_n[-1])
        if status=='Stopped':summary=warning
        elif status=='Log limit reached':
            summary='Stopped after unusually large output. Check the log before retrying.'
        elif status in ('Timed out','Cancelled'):
            summary='Stopped without a finished benchmark result.' if not scores else f'Stopped after {len(scores)} scored pass(es).'
        elif catalog:
            try: values=xml_file(result_dir/'composite.xml')
            except (OSError,ValueError,TypeError,SyntaxError): values=[]
            if proc.returncode==0 and values:
                status='Complete' if len(values)==1 and values[0].profile==ident else 'Results saved'
                summary=' · '.join(filter(None,(f'{values[0].value:g} {values[0].units}'.strip(),values[0].description))) if len(values)==1 else f'{len(values)} numeric results saved'
                if status=='Results saved':summary+=' · check log for skipped tests or expanded profiles'
            else:summary='No numeric results. Open the log for missing dependencies or an incompatible workload.'
        elif proc.returncode==0 and score is not None:
            avg,count=score
            status='Complete' if count==repetitions else 'Partial'
            if count==1:summary=f'{avg:.3f} s · {count} pass'
            else:summary=f'{avg:.3f} s average · {count} passes'
            if count!=repetitions:summary+=f' of {repetitions} requested'
        elif proc.returncode==0 and scores:
            status='Complete' if len(scores)==repetitions and repetitions==1 else 'Partial'
            summary=f'{scores[0]:.3f} s reported · pass count not confirmed' if repetitions!=1 else f'{scores[0]:.3f} s · 1 pass'
        if scores and not catalog:f.write('\nPulseBench parsed seconds: '+json.dumps(scores)+'\n')
        if status=='Failed':f.write(f'\nPulseBench: benchmark exit={proc.returncode}; no valid score.\n')
    return status,summary,str(log),started
