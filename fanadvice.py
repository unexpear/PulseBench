# SPDX-License-Identifier: GPL-3.0-or-later
import temp_units as tu
"""Compare already-tested case-fan curves; never write a hardware setting."""
import json
from cooling_analysis import temperature
from dataclasses import dataclass
from statistics import mean,median
from fanplan import check_curve,curve_text
from openbench import xml_file
from tempstats import summarize
from telemetry import iter_history

@dataclass(frozen=True)
class Trial:
    uid:int
    context:dict
    curve:dict
    score:object
    temperatures:dict
    rpm:dict
    periods:tuple
    duration:float
    longest_gap:float
    observed_gap:float

def tag_from(context,*,all_fans=False):
    tag=context.get('fan_curve_snapshot')
    if not isinstance(tag,dict) or tag.get('source')!='user_confirmed_external':
        raise ValueError('Both runs need a confirmed fan curve tag.')
    if not all_fans and tag.get('role','Case fan')!='Case fan':
        raise ValueError('Only case-fan profiles can be compared here.')
    head,source=tag.get('header'),tag.get('sensor')
    if not isinstance(head,str) or not head.strip() or not isinstance(source,str) or not source.strip():
        raise ValueError('Both runs need a confirmed header and named temperature source.')
    try:points=check_curve([(str(t),str(v)) for t,v in tag['points']])
    except (KeyError,TypeError,ValueError):raise ValueError('This run has an incomplete fan curve tag.') from None
    return {'role':tag.get('role','Case fan'),'header':head,'sensor':source,'points':points,'members':tag.get('members',1),'name':tag.get('name','')}

def trial(db,uid,path,*,all_fans=False,channels=None):
    row=db.execute('SELECT started,ended,status,context FROM benchmark_runs WHERE id=?',(uid,)).fetchone()
    if not row or row[1] is None or row[2]!='Complete':
        raise ValueError('Choose two completed single-workload benchmarks.')
    ctx=json.loads(row[3])
    if not isinstance(ctx,dict):raise ValueError('Missing run context.')
    tag=tag_from(ctx,all_fans=all_fans)
    scores=xml_file(path)
    if len(scores)!=1:raise ValueError('Use one saved Phoronix result per run, not a multi-test suite.')
    return measured_trial(db,uid,row[0],row[1],ctx,tag,scores[0],channels)

def measured_trial(db,uid,start,end,context,tag,score,channels=None):
    """Stream full temperature peaks. For target comparisons count paired RPM only."""
    from hardware_profiles import check_trial
    check_trial(db,start,end)
    stamps=[start]
    readings={}
    periods=set()
    def rows():
        for ts,values in iter_history(db,start,end):
            periods.add(values.period)
            if channels:
                sensor,fan=channels
                temp,speed=temperature(values,sensor),values.get(fan)
                if type(temp) not in (int,float) or not 0<=temp<=150:continue
                # Preserve a high temperature even if this sample lost its RPM.
                yield ts,{'Combined °C' if isinstance(sensor,tuple) else sensor:temp}
                if type(speed) not in (int,float) or not 0<=speed<=100000:continue
                readings.setdefault(fan,[]).append(speed)
            else:
                yield ts,values
                for k,v in values.items():
                    if k.endswith(' RPM') and type(v) in (int,float) and 0<=v<=100000:
                        readings.setdefault(k,[]).append(v)
            stamps.append(ts)
    temperatures=summarize(rows())
    stamps.append(end)
    rpm={k:(mean(v),len(v)) for k,v in readings.items()}
    gaps=[b-a for a,b in zip(stamps[1:-1],stamps[2:-1])]
    return Trial(uid,context,tag,score,temperatures,rpm,tuple(sorted(periods)),end-start,
                 max(b-a for a,b in zip(stamps,stamps[1:])),median(gaps) if gaps else 0)

def check_pair(a,b):
    if a.uid==b.uid:raise ValueError('Choose two different runs.')
    if len(a.periods)!=1 or a.periods!=b.periods:
        raise ValueError('Both runs need one matching recording interval. Repeat both at the same interval.')
    if any(abs(run.observed_gap-run.periods[0])>run.periods[0]*.2 for run in (a,b)):
        raise ValueError('Observed recording intervals differ from the saved interval. Repeat with consistent sampling.')
    if max(a.longest_gap,b.longest_gap)>a.periods[0]*2:
        raise ValueError('Recording gaps are too large for a fair comparison.')
    if a.curve.get('members',1)!=b.curve.get('members',1):
        raise ValueError('Choose runs with the same shared fan count.')
    if a.score.key()!=b.score.key():raise ValueError('Choose the same test revision, preset, and scoring units.')
    if len(a.score.passes)!=len(b.score.passes) or len(a.score.passes)<3:
        raise ValueError('Use the same number of passes, at least 3 per run. A single pass cannot separate small changes from run-to-run variation.')
    for field in ('OS','Image','Kernel','Session'):
        av,bv=a.context.get(field),b.context.get(field)
        if (field in ('OS','Kernel') and (not av or not bv)) or av!=bv:
            raise ValueError('Use runs with the same recorded OS and kernel. Some environment details are missing or changed.')
    for key in ('adapters','gpu_default','gpu_blocked','gpu_mode'):
        if a.context.get(key)!=b.context.get(key):raise ValueError('GPU inventory or routing differs. Match the GPU setup before comparing.')
    for field in ('hardware','software'):
        av,bv=getattr(a.score,field),getattr(b.score,field)
        if av!=bv:raise ValueError('Reported hardware or software changed between runs.')
    for field in ('header','sensor'):
        if a.curve[field].strip().casefold()!=b.curve[field].strip().casefold():
            raise ValueError('Use the same confirmed case-fan header and BIOS temperature source for both runs.')
    if a.curve['points']==b.curve['points']:raise ValueError('Those runs used identical fan curves.')

def analyze(a,b,sensor,fan=None):
    check_pair(a,b)
    temps=[x.temperatures.get(sensor) for x in (a,b)]
    if any(t is None or t.count<5 for t in temps):
        raise ValueError('Select the same temperature channel with at least 5 actual samples per run. Try a longer benchmark if coverage is low.')
    if any(t.count<.8*(x.duration/x.periods[0]) for x,t in zip((a,b),temps)):
        raise ValueError('The selected sensor covers less than 80% of a run. Repeat with consistent readings.')
    lines=[f'Matched recording interval · {a.periods[0]} s']
    for i,(x,t) in enumerate(zip((a,b),temps)):
        r=x.rpm.get(fan)
        lines += [f'{chr(65+i)} • run #{x.uid}: '+curve_text(x.curve),
                  f'Average {tu.absolute(t.average):.1f} {tu.symbol()} · observed peak {tu.absolute(t.peak):.1f} {tu.symbol()} · {t.count} samples',
                  f'Benchmark {x.score.value:g} {x.score.units} · passes '+', '.join(f'{v:g}' for v in x.score.passes)]
        if r:lines.append(f'Observed mean fan speed: {r[0]:.0f} RPM across {r[1]} samples (not a noise measurement)')
        lines.append('')
    diff=abs(temps[0].peak-temps[1].peak)
    if diff<2:
        return f'No clear cooler curve: the observed peaks differ by less than {tu.delta(2):g} {tu.symbol()}.',lines
    c=0 if temps[0].peak<temps[1].peak else 1
    cooler,warmer=((a,b) if c==0 else (b,a))
    x,y=cooler.score,warmer.score
    direction=x.direction.strip().casefold()
    if direction not in ('hib','lib'):
        return 'No recommendation: the performance scoring direction is not known.',lines
    if min(x.passes+y.passes)<=0:
        return 'No recommendation: benchmark passes must be positive and comparable.',lines
    if any(max(s.passes)-min(s.passes)>mean(s.passes)*.05 for s in (x,y)):
        return 'No recommendation: pass-to-pass variation exceeded 5%. Repeat the runs before relying on the difference.',lines
    faster=(x.value>=y.value*.97) if direction=='hib' else (x.value<=y.value*1.03)
    if not faster:
        return 'No clear winner: the cooler curve had a benchmark score more than 3% worse.',lines
    if temps[c].average>temps[1-c].average+1:
        return 'No clear winner: one curve recorded a lower peak but a higher average.',lines
    return f'Suggest curve {chr(65+c)} from run #{cooler.uid}: {tu.delta(diff):.1f} {tu.symbol()} lower observed peak without a score more than 3% worse in this comparison.',lines
