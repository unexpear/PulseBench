# SPDX-License-Identifier: GPL-3.0-or-later
import temp_units as tu
"""Descriptive local evidence. Never treat co-occurrence as a diagnosis."""
from collections import Counter,defaultdict
from datetime import datetime
from statistics import mean, median
import json,math
from hardware_profiles import learning_history,check_trial,load,current,periods

def when(t):return datetime.fromtimestamp(t).strftime('%b %d %H:%M')

def coverage(count):
    return 'limited' if count<30 else 'moderate' if count<300 else 'strong'

def frame_summary(db,session):
    game,start,end=session
    count,ms,n,peak=db.execute('SELECT sum(count),sum(total_ms),count(*),max(peak) FROM game_frames WHERE game=? AND bucket>=? AND bucket<?',(game,start,end)).fetchone()
    if not ms:return None
    return count*1000/ms,peak,n,count

def comparison(db,a,b):
    if a[0]!=b[0]:return 'Choose two sessions of the same game.'
    if a==b:return 'Choose a different session for comparison.'
    for item in (a,b):
        check_trial(db,item[1],item[2]-0.001)
    x,y=frame_summary(db,a),frame_summary(db,b)
    if not x or not y:return 'Session no longer available.'
    return (f'Compared with {when(b[1])} · {y[0]:.1f} → {x[0]:.1f} FPS ({(x[0]/y[0]-1)*100:+.1f}%) · '
            f'worst frame {y[1]:.1f} → {x[1]:.1f} ms · {y[2]} vs {x[2]} recorded seconds. '
            'Different scenes, settings and session lengths can affect the comparison.')

def game_evidence(db,session,app=None):
    game,a,b=session
    summary=frame_summary(db,session)
    if not summary:return ['No game frames for this range.']
    avg,peak,n,count=summary
    lines=[f'{count:,} frames · {n:,} recorded seconds · {avg:.1f} FPS · worst frame {peak:.1f} ms']
    frames=list(db.execute('SELECT peak_at,peak FROM game_frames WHERE game=? AND bucket>=? AND bucket<? ORDER BY bucket',(game,a,b)))
    cutoff=max(33.3,2*median(v for _,v in frames))
    rates=[];partial=0;i=0
    for stamp,raw in db.execute('SELECT stamp,data FROM process_context WHERE stamp>=? AND stamp<=? ORDER BY stamp',(a,b+60)):
        d=json.loads(raw)
        if not d.get('since') or not d.get('network_seconds'):continue
        if d.get('network_partial'):
            partial+=1
            continue
        totals=[rx+tx for name,proto,rx,tx in d.get('network_protocols',[]) if not app or name==app]
        while i<len(frames) and frames[i][0]<=stamp:
            t,ms=frames[i];i+=1
            if t>=d['since'] and totals:rates.append((ms,sum(totals)/d['network_seconds']))
    if len(rates)>=30:
        high=sorted(r for _,r in rates)[int(len(rates)*.90)]
        spikes=[r for ms,r in rates if ms>=cutoff]
        normal=[r for ms,r in rates if ms<cutoff]
        label=app or 'all tracked apps'
        lines.append(f'{label} · {len(rates)} paired seconds · {partial} partial intervals excluded. '
                     f'{sum(r>=high for r in spikes)}/{len(spikes)} slow frames (≥{cutoff:.1f} ms) overlapped high traffic '
                     f'(≥{high/1024:.1f} KiB/s), versus {sum(r>=high for r in normal)}/{len(normal)} other seconds. '
                     'Low confidence in cause. Traffic volume cannot measure latency.')
    else:lines.append('Need 30 complete frame and network pairs. Enable per-app traffic and check the UDP/TCP helper.')
    return lines

def analyze(db,start,end,session=None,app=None,cancel=lambda:False,analysis=None):
    from equations import Analysis
    if analysis is None:analysis=Analysis()
    lines=[]
    if session:
        check_trial(db,start,end-.001)
        lines+=game_evidence(db,session,app)
    analysis.prepare(db,start,end,session,cancel)
    hits=Counter();totals=Counter();previous=None;gaps=[];count=0
    clocks=defaultdict(list);days=defaultdict(list);peak=0;fans=Counter();fan_trials=Counter()
    roles=load(db,current(db)[0]).get('roles',{}) if periods(db) else {}
    last_pair={}
    watts=[]
    def observe(label,value,limit):
        if value is None:return
        totals[label]+=1
        if value>=limit:hits[label]+=1
    for ts,row in learning_history(db,start,end):
        if count%256==0 and cancel():return []
        if previous and ts-previous>2*row.period:gaps.append((ts-previous,previous))
        previous=ts;count+=1
        analysis.observe(ts,row)
        cpu=row.get('CPU usage %')
        gpu=max((v for k,v in row.items() if k.startswith('GPU ') and k.endswith(' usage %')),default=None)
        observe('CPU ≥90%',cpu,90)
        observe('Single CPU thread ≥95%',max((v for k,v in row.items() if k.endswith(' load %')),default=None),95)
        observe('GPU ≥95%',gpu,95)
        observe('RAM ≥90%',row.get('RAM used %'),90)
        observe('VRAM ≥90%',max((v for k,v in row.items() if k.endswith(' VRAM used %')),default=None),90)
        temps=[v for k,v in row.items() if k.startswith('CPU ') and k.endswith(' °C')]
        if temps:peak=max(peak,max(temps))
        clock=row.get('CPU policy mean MHz')
        if clock and temps and cpu is not None and cpu>=75:
            clocks['hot' if max(temps)>=80 else 'cool'].append(clock)
        if cpu is not None:days[when(ts)[:6]].append(cpu)
        power=[v for k,v in row.items() if k.startswith('GPU ') and k.endswith(' W')]
        if power:watts.append(sum(power))
        for key,role in roles.items():
            rpm=row.get(key+' RPM')
            if role!='CPU' or rpm is None or not temps or cpu is None:continue
            old=last_pair.get(key)
            if old and ts-old[0]<15:continue
            if old and ts-old[0]<=22 and abs(cpu-old[3])<=5 and rpm>=old[1]+200:
                fan_trials[key]+=1
                if max(temps)>old[2]-1:fans[key]+=1
            last_pair[key]=(ts,rpm,max(temps),cpu)
    lines.extend(analysis.report())
    lines.append(f'{count:,} matching sensor samples · {coverage(count)} sample coverage by count · {len(gaps)} gaps over two intervals.')
    if gaps:
        seconds,t=max(gaps)
        from recorder_state import reason
        lines.append(f'Longest break after {when(t)} · {seconds:.0f} s. {reason(db,t,t+seconds)}.')
    if not count:return lines+['Record on this PC with the current sensor assignments to build evidence.']
    for label,n in totals.items():
        lines.append(f'{label} · {hits[label]:,}/{n:,} readings ({100*hits[label]/n:.1f}%)')
    if hits['GPU ≥95%']>=30 or hits['CPU ≥90%']>=30 or hits['Single CPU thread ≥95%']>=30:
        lines.append('Possible throughput limit · moderate evidence of sustained pressure only if these readings persist in the same workload. Check frame timing and load together.')
    if hits['RAM ≥90%'] or hits['VRAM ≥90%']:lines.append('Memory pressure detected. Check swap activity and game frame times before attributing a slowdown.')
    if peak:lines.append(f'CPU peak {tu.absolute(peak):.1f} {tu.symbol()}')
    if len(clocks['hot'])>=10 and len(clocks['cool'])>=10:
        change=100*(median(clocks['hot'])/median(clocks['cool'])-1)
        lines.append(f'Under ≥75% CPU load, median frequency at ≥{tu.absolute(80):g} {tu.symbol()} changed {change:+.1f}% vs cooler readings. '+
                     ('Possible thermal limiting · low confidence. Check power limits and workloads.' if change<=-10 else 'No large median clock drop.'))
    else:lines.append(f'Thermal limiting · insufficient evidence. Need 10 loaded CPU readings on each side of {tu.absolute(80):g} {tu.symbol()}. Do not deliberately heat the PC.')
    for key,n in fan_trials.items():
        lines.append(f'CPU cooling · {fans[key]}/{n} RPM increases of ≥200 at similar load saw less than {tu.delta(1):g} {tu.symbol()} cooling over 15–22 s. Low confidence. Compare matched fan trials.')
    if not fan_trials:lines.append('Cooling response · need a mapped CPU fan and similar-load windows with an RPM increase.')
    if len(days)>1:
        for day,data in days.items():lines.append(f'{day} · average CPU load {mean(data):.1f}% over {len(data):,} samples')
    else:lines.append('Daily trend · need another day of matching readings.')
    if session and len(watts)>=30 and len(watts)>=count*.9 and mean(watts)>0:
        fps=(frame_summary(db,session) or (0,))[0]
        lines.append(f'GPU power channels combined · {mean(watts):.1f} W mean · {fps/mean(watts):.2f} FPS/W estimate. Excludes system power.')
    apps=Counter();observations=0
    for stamp,raw in db.execute('SELECT stamp,data FROM process_context WHERE stamp BETWEEN ? AND ? ORDER BY stamp DESC LIMIT 3600',(start,end)):
        d=json.loads(raw)
        if not d.get('top'):continue
        try:check_trial(db,stamp,stamp)
        except ValueError:continue
        observations+=1
        for name,load_pct in d['top']:
            if load_pct>=25:apps[name]+=1
    if observations:
        lines.append('Concurrent processes ≥25% of one core · '+(', '.join(f'{name} ({n}/{observations})' for name,n in apps.most_common(4)) or 'none observed')+'. Confirm which were background apps.')
    else:lines.append('Background CPU competition · no process CPU records. Network-only logging does not collect these.')
    return lines
