# SPDX-License-Identifier: GPL-3.0-or-later
import temp_units as tu
"""Manually started, time-bounded component probes. No device configuration writes."""
import json,math,os,shutil,statistics,subprocess,sys,tempfile,time
from pathlib import Path
from telemetry import Sensors
PROBES={
 'gpu':('GPU · raster throughput','800 × 600 offscreen OpenGL · 200 paced batches, first 20 warm up. Active render time only.'),
 'memory':('Memory · copy and latency','16 MiB buffers · dependent access latency includes cache effects.'),
 'disk':('Storage · write and read','16 MiB temporary file per pass in the recording folder. Cache and filesystem affect results.'),
 'combined':('Combined · CPU + GPU','Same graphics workload with one paced CPU worker.')}
UNITS={'memory':('GiB/s copy','ns latency'),'disk':('MiB/s write','MiB/s read'),
       'gpu':('batches/s',),'combined':('batches/s',)}

def thermal(data,graphics=False):
    for kind,required in [('CPU ',True),('GPU ',graphics)]:
        temps=[v for k,v in data.items() if k.startswith(kind) and k.endswith(' °C') and math.isfinite(v) and v>0]
        if required and not temps:return 'No readable '+kind+'temperature'
        if temps and max(temps)>=80:return f'{kind}temperature reached {tu.absolute(max(temps)):g} {tu.symbol()}'
    return ''

def probe_path(name):
    folder=Path(sys.executable).parent/'benchmark' if getattr(sys,'frozen',False) else Path(__file__).parent/'.build/probes'
    return folder/('graphics-probe' if name in ('gpu','combined') else 'quick-probe')

def run_probe(name,reps,base,cancelled):
    if name not in PROBES or reps not in (1,3):raise ValueError('Invalid probe')
    graphics=name in ('gpu','combined')
    exe=probe_path(name)
    sensor=Sensors()
    scores=[];peaks=[];power={};renderer=''
    started=time.time()
    def check():
        data={}
        sensor.hardware(data)
        issue=thermal(data,graphics)
        if issue:raise ValueError(issue)
        peaks.append(max(v for k,v in data.items() if k.startswith(('CPU ','GPU ')) and k.endswith(' °C')))
        if graphics:
            for k,v in data.items():
                if k.startswith('GPU ') and k.endswith(' W') and v>0:power.setdefault(k,[]).append(v)
    try:
        for i in range(reps):
            if cancelled.is_set():raise ValueError('Cancelled by user')
            check()
            if name=='disk' and shutil.disk_usage(base).free<256*1024**2:raise ValueError('Low disk space')
            with tempfile.TemporaryFile(dir=base) as scratch:
                env=os.environ.copy()
                if getattr(sys,'frozen',False):env['LD_LIBRARY_PATH']=env.get('LD_LIBRARY_PATH_ORIG','')
                with subprocess.Popen([str(exe),name,str(scratch.fileno())],env=env,pass_fds=(scratch.fileno(),),
                        stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,errors='replace') as proc:
                    deadline=time.monotonic()+9
                    try:
                        while proc.poll() is None:
                            if cancelled.wait(.20):raise ValueError('Cancelled by user')
                            if time.monotonic()>deadline:raise ValueError('Probe timed out')
                            check()
                    finally:
                        if proc.poll() is None:proc.kill()
                        proc.wait()
                    if proc.returncode:raise ValueError('Probe unavailable · check GPU acceleration or scratch storage')
                    lines=proc.stdout.read().splitlines()
                    values=list(map(float,lines[0].split()))
                    if len(values)!=len(UNITS[name]) or not all(math.isfinite(v) and v>0 for v in values):raise ValueError('Invalid result')
                    scores.append(values)
                    if graphics:renderer=lines[1]
    except (OSError,IndexError,ValueError) as e:
        return 'Cancelled' if cancelled.is_set() else 'Stopped',str(e),'',started
    result={'scores':[statistics.median(x) for x in zip(*scores)],'passes':reps,'renderer':renderer,
            'peak':max(peaks),'power':{k:round(statistics.mean(v),2) for k,v in power.items() if len(v)>=3}}
    return 'Complete',json.dumps(result,separators=(',',':')),'',started

def describe(db,row):
    uid,name,_,_,status,summary,_=row
    if status!='Complete':return summary
    if name in ('smallpt','c-ray'):
        import re
        from hardware_profiles import check_trial
        def parse(text):return re.match(r'([0-9.]+) s(?: average)? · (\d+) pass',text)
        match=parse(summary)
        if not match:return summary
        try:check_trial(db,row[2],row[3])
        except ValueError:return summary
        for i,a,b,raw in db.execute("SELECT id,started,ended,summary FROM benchmark_runs WHERE id<? AND profile=? AND status='Complete' ORDER BY id DESC",(uid,name)):
            prior=parse(raw)
            if not prior or prior[2]!=match[2] or float(prior[1])<=0:continue
            try:check_trial(db,a,b)
            except ValueError:continue
            return summary+f' · time vs #{i} {(float(match[1])/float(prior[1])-1)*100:+.1f}% (lower is faster)'
        return summary
    if name not in PROBES:return summary
    data=json.loads(summary)
    text=[f'{v:g} {unit}' for v,unit in zip(data['scores'],UNITS[name])]
    text.append(f"{data['passes']} pass(es) · hottest reported CPU/GPU sensor {tu.absolute(data['peak']):g} {tu.symbol()}")
    if data['renderer']:text.append(data['renderer'])
    if data['power']:
        watts=sum(data['power'].values())
        text.append(f'{watts:g} W combined GPU channel mean · {data["scores"][0]/watts:.2f} active batches/s per sampled watt')
    from hardware_profiles import check_trial
    try:check_trial(db,row[2],row[3])
    except ValueError:return ' · '.join(text)
    for old_id,a,b,raw in db.execute("SELECT id,started,ended,summary FROM benchmark_runs WHERE id<? AND profile=? AND status='Complete' ORDER BY id DESC",(uid,name)):
        try:check_trial(db,a,b)
        except ValueError:continue
        prev=json.loads(raw)
        if (prev['passes'],prev['renderer'])!=(data['passes'],data['renderer']):continue
        changes=[f'{u} {(v/p-1)*100:+.1f}%' for u,v,p in zip(UNITS[name],data['scores'],prev['scores'])]
        text.append(f'vs #{old_id} · '+', '.join(changes)+f" · peak {tu.delta(data['peak']-prev['peak']):+.1f} {tu.symbol()}")
        break
    return ' · '.join(text)
