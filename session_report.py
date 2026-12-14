# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline session reconstruction. Only numeric samples and report text go to export."""
import math, json, time, statistics as stats
from collections import Counter
from pathlib import Path
from datetime import datetime
import fan_pwm as pwm
import hardware_profiles as hp
import traffic_view as tv
import temp_units as tu
from findings import frame_summary

LABELS=['Worst frame','FPS','GPU load','CPU load','Case duty','Case fan','CPU control','GPU edge','GPU hotspot','GPU memory','Selected UDP','Selected TCP','Wine UDP','RAM','VRAM','GPU power','GPU clock','CPU fan','GPU fan','CPU duty','GPU duty','Heat demand','CPU clock','RAM in use','CPU hottest']
UNITS=['ms','FPS','%','%','%','RPM','°C','°C','°C','°C','KiB/s','KiB/s','KiB/s','%','%','W','MHz','RPM','RPM','%','%','%','MHz','GiB','°C']
PRESETS={'Performance':[0,1,2,3,10,12],'Cooling':[6,7,8,9,4,5,17,18],
         'Fan control':[4,19,20,21,5,6,7],'Traffic':[0,1,10,11,12],'Memory':[0,13,14,23,9]}
COLORS=['#ff9987','#86e2c1','#61c7f0','#dbc3ff','#ffcf78','#90b7ff']
def label(i):return LABELS[i]+' ('+tu.label(UNITS[i])+')'

def titles():
    try:
        data=json.loads((Path.home()/'.config/pulsebench/games.json').read_text())
        return data if isinstance(data,dict) else {}
    except (OSError,ValueError):return {}

def title(session):
    g,a,b=session
    return str(titles().get(str(g),f'Steam {g}'))[:90]+' · '+datetime.fromtimestamp(a).strftime('%b %d %Y %H:%M:%S')

def number(x):return type(x) in (int,float) and math.isfinite(x)
def peak(seq):return max((x for x in seq if number(x)),default=None)

def sensors(row,cfg):
    prefix=cfg.get('gpu','').partition(']')[0]+'] '
    if not prefix.startswith('GPU ['):
        ids={key.partition(']')[0]+'] ' for key in row if key.startswith('GPU [')}
        prefix=next(iter(ids)) if len(ids)==1 else ''
    def gpu(end):
        hits=[v for k,v in row.items() if prefix and k.startswith(prefix) and k.endswith(end)]
        if len(hits)==1:return hits[0]
    def fan(role):
        names=[key+' RPM' for key,val in cfg.get('roles',{}).items() if val==role]
        if len(names)==1:return row.get(names[0])
    cpu=row.get('CPU demand °C',row.get(cfg.get('cpu')))
    edge=row.get('GPU demand °C',row.get(cfg.get('gpu')))
    if cpu is None or edge is None:
        x,y=pwm.temperatures(row)
        if cpu is None:cpu=x
        if edge is None:edge=y
    return [gpu(' usage %'),row.get('CPU usage %'),row.get(pwm.CASE),fan('Case'),cpu,edge,
            gpu((' (junction) °C',' (hotspot) °C')),gpu(' (mem) °C'),None,None,None,
            row.get('RAM used %'),gpu(' VRAM used %'),gpu(' W'),gpu('core MHz'),fan('CPU'),fan('GPU'),
            row.get(pwm.CPU),row.get(pwm.GPU),row.get(pwm.HEAT),row.get('CPU policy mean MHz'),
            row.get('RAM used GiB'),peak(v for k,v in row.items() if k.startswith('CPU ') and k.endswith(' °C'))]

def rates(active,app,game):
    def rate(proto,match):
        vals=[sum(flow.values()) for (name,p),flow in active.items() if proto==p and match(name)]
        if vals:return sum(vals)
    return [rate(p,lambda n:not app or n==app) for p in ('UDP','TCP')]+[rate('UDP',lambda n:n.casefold() in ('wineserver','wineserver64',f'wineserver steam {game}'))]

def event_note(data,i,threshold):
    j=max(i-3,0)
    clip=data[j:i+4]
    def span(k):
        vals=[r[k] for r in clip if r[k]!=None]
        return '—' if not vals else f'{min(vals):.1f}–{max(vals):.1f}'
    load=[r[2] for r in clip if r[2]!=None]
    other=[r[0] for r in clip if r[0] is not None]
    tag='Slow frame'
    if len(load)>=3 and min(load)<25 and max(load)>75:
        tag='Possible loading or scene transition'
    elif len(other)>1 and sum(v>=threshold for v in other)>=2:tag='Cluster of slow frames'
    return (f'{tag} · {data[i][0]:.1f} ms · ±3 s GPU {span(2)}% · CPU {span(3)}% · '
            f'case {span(4)}% · Wine UDP {span(12)} KiB/s · low confidence in cause')

def build(db,session,app=None,cancel=lambda:False):
    g,a,b=session
    hp.check_trial(db,a,b-.001)
    cfg=hp.load(db,hp.current(db)[0]) if hp.periods(db) else {}
    frames=list(db.execute('SELECT bucket,count,total_ms,peak,peak_at FROM game_frames WHERE game=? AND bucket>=? AND bucket<? ORDER BY bucket',session))
    if not frames:raise ValueError('Session expired. Refresh the game list.')
    if b-a>604800:raise ValueError('Select a session shorter than seven days.')
    data=[[None]*len(LABELS) for _ in range(b-a)]
    traffic=iter(tv.intervals(db,a,b+60))
    interval=next(traffic,None)
    for t,n,ms,high,at in frames:
        if cancel():raise InterruptedError()
        row=data[t-a]
        row[:2]=[high,1000*n/ms if ms else None]
        while interval and interval[0]<at:interval=next(traffic,None)
        if interval and not interval[3] and interval[1]<=at<=interval[0]:
            row[10:13]=rates(interval[2],app,g)
    reasons=Counter()
    for t,raw in hp.learning_history(db,a,b):
        if cancel():raise InterruptedError()
        i=int(t)-a
        if not 0<=i<len(data):continue
        row=data[i]
        values=sensors(raw,cfg)
        row[2:10]=values[:8]
        row[13:]=values[11:]
        if pwm.HEAT in raw and 'CPU demand °C' not in raw and cfg.get('binding'):
            raw=dict(raw,**{'CPU demand °C':row[6],'GPU demand °C':row[7]})
        reason=pwm.reason(raw)
        if reason:reasons[reason]+=1
    peaks=[x[3] for x in frames]
    mid=stats.median(peaks)
    threshold=max(33.3,mid+3*1.4826*stats.median(abs(v-mid) for v in peaks))
    events=[t-a for t,n,ms,v,_ in frames if v>=threshold]
    notes=[]
    fps,worst,seconds,count=frame_summary(db,session)
    notes.append(f'{fps:.1f} FPS · {count:,} frames · {seconds:,}/{b-a:,} seconds · worst {worst:.1f} ms · {len(events)} seconds ≥{threshold:.1f} ms')
    notes.append(f'Traffic · {app or "All tracked apps"}. Wine UDP is a shared proxy and may overlap the selection. Traffic cannot establish latency.')
    pairs=[r for r in data if number(r[0]) and number(r[12])]
    if len(pairs)>=30:
        limit=sorted(r[12] for r in pairs)[int(.90*len(pairs))]
        slow=[r for r in pairs if r[0]>=threshold]
        other=[r for r in pairs if r[0]<threshold]
        if slow and other:
            notes.append(f'Wine traffic · {sum(r[12]>=limit for r in slow)}/{len(slow)} slow vs {sum(r[12]>=limit for r in other)}/{len(other)} other paired seconds at ≥{limit:.1f} KiB/s UDP. Low confidence in cause.')
    # Detect intervals consistent with a low-load capped menu. Never assert game state.
    streak=[]
    for i,row in enumerate(data+[[None]*3]):
        if all(number(v) for v in row[:3]) and row[2]<35 and row[1]>=20:
            streak.append(row[1])
        else:
            if len(streak)>=10 and stats.pstdev(streak)<.05*stats.mean(streak):
                notes.append(f'Possible menu · +{i-len(streak)} to +{i} s. Steady FPS and low GPU use can also occur in quiet scenes. Low confidence.')
            streak=[]
    if reasons:
        notes.append('Likely case input · '+', '.join(f'{k} {v/sum(reasons.values()):.1%}' for k,v in reasons.most_common()))
    for i in sorted(events,key=lambda i:-data[i][0])[:3]:
        notes.append(datetime.fromtimestamp(a+i).strftime('%H:%M:%S')+' · '+event_note(data,i,threshold))
    for k in (8,9):
        paired=[r[k]-r[7] for r in data if number(r[k]) and number(r[7])]
        if len(paired)>=60:
            notes.append(f'{LABELS[k]} · median {tu.delta(stats.median(paired)):+.1f} {tu.symbol()} relative to GPU control over {len(paired):,} readings. High confidence in measured difference. Compare across games before changing cooling.')
    for row in data:
        for i,v in enumerate(row):
            row[i]=round(tu.absolute(v) if UNITS[i]=='°C' else v,2) if number(v) else None
    for k in range(2,len(LABELS)):
        vals=[r[k] for r in data if r[k]!=None]
        if vals:notes.append(f'{label(k)} · mean {stats.mean(vals):.1f} · peak {max(vals):.1f} · {len(vals):,} samples')
    return dict(title=title(session),start=a,rows=data,events=events,threshold=threshold,notes=notes)

def compare(x,y):
    lines=[]
    for k in (6,7,8,9,4,5,15):
        sides=[[row[k] for row in d['rows'] if row[k]!=None] for d in (x,y)]
        if all(sides):lines.append(f'{label(k)} {stats.mean(sides[0]):.1f} vs {stats.mean(sides[1]):.1f}')
    return 'Mean cooling readings · '+' · '.join(lines)+' · Low confidence in cause. Workload and conditions can differ.'

def bounds(reports,keys):
    result={}
    for k in keys:
        hi=max((r[k] for d in reports for r in d['rows'] if r[k]!=None),default=0)
        result[k]=100 if UNITS[k]=='%' else max(1,math.ceil(hi))
    return result

def export(reports,keys,limits=None,window=None):
    from graph_axes import explain
    payload=json.dumps(dict(reports=reports,keys=keys,labels=[label(k) for k in range(len(LABELS))],
                             colors=COLORS,high=bounds(reports,keys),limits=limits or {},windowRange=window,hints=[explain(label(k)) for k in range(len(LABELS))]),allow_nan=False,separators=(',',':')).replace('<',r'\u003c')
    return Path(__file__).with_name('report_template.html').read_text().replace('/*PAYLOAD*/',payload)
