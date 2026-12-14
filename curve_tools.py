# SPDX-License-Identifier: GPL-3.0-or-later
import temp_units as tu
"""Local curve templates and evidence-based selection. No controller access."""
from math import isfinite,ceil
from statistics import mean
import json
from cooling_analysis import temperature

PRESETS={'Quiet':(30,35,50,75),'Balanced':(35,45,65,85),'Performance':(45,60,80,95)}

def smooth_points(points):
    """Monotone cubic Hermite ramp, sampled at whole degrees for Graph profiles."""
    from math import floor
    from fanplan import check_curve
    points=check_curve([(str(t),str(d)) for t,d in points])
    slopes=[(y-x)/(b-a) for (a,x),(b,y) in zip(points,points[1:])]
    # Harmonic mean is bounded by twice either secant. Flat segments stay flat.
    tangent=[0]+[2*r*s/(r+s) if r*s else 0 for r,s in zip(slopes,slopes[1:])]+[0]
    result=[points[0]]
    for i,((a,x),(b,y)) in enumerate(zip(points,points[1:])):
        for t in range(floor(a)+1,ceil(b)):
            u=(t-a)/(b-a)
            value=x+(y-x)*u*u*(3-2*u)+(b-a)*u*(1-u)*((1-u)*tangent[i]-u*tangent[i+1])
            duty=max(result[-1][1],min(y,round(value)))
            if duty==100 and x<100:duty=99
            result.append((t,duty))
        result.append((b,y))
    # Keep anchors, collapse collinear samples, then remove least error first.
    fixed=set(points)
    while len(result)>2:
        errors=[(abs(v-x-(y-x)*(t-a)/(b-a)),i)
                for i,((a,x),(t,v),(b,y)) in enumerate(zip(result,result[1:],result[2:]),1)
                if (t,v) not in fixed]
        if not errors:break
        error,index=min(errors)
        if len(result)<=64 and error>1e-9:break
        result.pop(index)
    return result

def template(name,target,floor,rise=0,bands=None):
    if name not in PRESETS or not 55<=target<=95 or not 1<=floor<=100:
        raise ValueError('Check the target and minimum duty.')
    full=target-max(3,ceil(rise))
    if full<36:raise ValueError('Temperature rises too quickly for this template. Review cooling and workload.')
    base=[(full-gap,max(floor,v)) for gap,v in zip((35,22,12,5,0),(*PRESETS[name],100))]
    if bands:
        from fan_pwm import heat_duty
        # Fast rises local to a band advance the ramp. Never delay full duty.
        anchors=[]
        extra_by_temp={}
        for low,(local,count) in bands.items():
            if count>=10 and local>max(3,rise):
                t=max(base[0][0],low)
                if t<min(full,low+5):extra_by_temp[t]=local-max(3,rise)
        for t in sorted({x for x,_ in base}|extra_by_temp.keys()):
            duty=max(round(heat_duty(base,t+extra_by_temp.get(t,0))),anchors[-1][1] if anchors else 0)
            anchors.append((t,duty))
        base=anchors
    return smooth_points(base)

def learn(rows,sensor):
    """Independent ~20 s intervals, grouped by starting temperature."""
    from collections import Counter,defaultdict
    rises=[];block=[];local=defaultdict(list);histogram=Counter()
    for t,d in rows:
        v=temperature(d,sensor)
        period=getattr(d,'period',5)
        if block and (getattr(d,'break_before',False) or period!=previous or
                      t-block[-1][0]>1.5*period or t<=block[-1][0]):block=[]
        previous=period
        if (type(v) not in (float,int) or not isfinite(v) or not 0<=v<=150
                or not 0<period<=5):
            block=[];continue
        histogram[round(v,1)]+=1
        block.append((t,v))
        if t-block[0][0]>=19.5:
            start=block[0][1]
            rise=max(x[1] for x in block)-start
            if rise>=1:
                rises.append(rise)
                local[int(start//5)*5].append(rise)
            block=[(t,v)]
    if len(rises)<10:
        raise ValueError(f'Found {len(rises)} warming windows. Record 10 or more 20-second rises of at least {tu.delta(1):g} {tu.symbol()} at 1–5 s intervals.')
    def stats(seq):return sorted(seq)[ceil(.95*len(seq))-1],len(seq)
    return (*stats(rises),{k:stats(v) for k,v in local.items() if len(v)>=10},histogram)

def warmup(rows,sensor):
    return learn(rows,sensor)[:2]

def replay(points,histogram):
    from fan_pwm import heat_duty
    n=sum(histogram.values())
    total=full=0
    for t,count in histogram.items():
        duty=heat_duty(points,t)
        total+=count*duty
        if duty>=100:full+=count
    return f'Replay · {n:,} temperature readings · mean requested duty {total/n:.1f}% · full duty on {100*full/n:.1f}% of samples. Thermal curve alone. Actual temperatures and noise may change.'

def capture(db,uid,channels=None):
    from fanadvice import tag_from,measured_trial
    row=db.execute("SELECT start,end,cooling FROM captures WHERE id=? AND status='Complete'",(uid,)).fetchone()
    if not row or not row[1]:raise ValueError('Select a completed capture.')
    start,end,raw=row
    tag=tag_from({'fan_curve_snapshot':json.loads(raw)},all_fans=True)
    return measured_trial(db,uid,start,end,{'span':(start,end)},tag,None,channels)

def compare_tags(a,b):
    if a.uid==b.uid or a.curve['points']==b.curve['points']:
        raise ValueError('Choose two different runs with different curves.')
    if any(a.curve.get(k,default)!=b.curve.get(k,default) for k,default in
           [('sensor',''),('header',''),('members',1),('role','Case fan')]):
        raise ValueError('Match the header, fan type, fan count and temperature source.')
    if a.curve.get('role','Case fan') not in ('Case fan','CPU fan','GPU fan'):
        raise ValueError('Choose a confirmed fan group. Pumps are excluded.')
    if max(a.duration,b.duration)>1.2*min(a.duration,b.duration):
        raise ValueError('Choose workloads with durations within 20% of each other.')
    if not a.score:
        x,y=a.context['span'],b.context['span']
        if max(x[0],y[0])<min(x[1],y[1]):raise ValueError('Captures overlap.')

def quietest(pair,temp,fan,target,margin):
    from fanadvice import check_pair
    a,b=pair
    compare_tags(a,b)
    if a.score:check_pair(a,b)
    if not fan or not temp:raise ValueError('Select the measured RPM and temperature channels.')
    if len(a.periods)!=1 or a.periods!=b.periods or not 0<a.periods[0]<=20:
        raise ValueError('Use a matching recording interval for both runs.')
    step=a.periods[0]
    if not 55<=target<=95 or not 0<=margin<=10:raise ValueError('Invalid temperature target or margin.')
    lines=[f'Below {tu.absolute(target):g} {tu.symbol()} · {tu.delta(margin):g} {tu.symbol()} headroom · {step} s sampling']
    if step>5:lines.append('Coarse sampling can miss peaks. Retest at 1–5 s before relying on this result.')
    choices=[]
    for run in pair:
        stat=run.temperatures.get('Combined °C' if isinstance(temp,tuple) else temp)
        rpm,count=run.rpm.get(fan,(0,0))
        if (not stat or run.duration<60 or run.longest_gap>step*2 or
            abs(run.observed_gap-step)>.2*step or min(count,stat.count)<max(12,.9*run.duration/step)
            or not 0<rpm<=100000 or not 0<stat.peak<=150):
            raise ValueError('Need at least 60 seconds and 12 readings per run, 90% coverage, consistent samples and a spinning fan.')
        reasons=[]
        if stat.peak>=target or stat.peak>target-margin:reasons.append('missed target or margin')
        score=run.score
        extra=''
        if score:
            direction=score.direction.lower()
            if (direction not in ('hib','lib') or a.score.direction.lower()!=b.score.direction.lower()
                or not all(isfinite(x) and x>0 for x in (*score.passes,score.value))
                or max(score.passes)-min(score.passes)>.05*mean(score.passes)):
                raise ValueError('Use stable benchmark passes (within 5%) with known scoring direction.')
            x,y=a.score.value,b.score.value
            if (score.value<.97*max(x,y) if direction=='hib' else score.value>1.03*min(x,y)):
                reasons.append('performance loss over 3%')
            extra=f' · {score.value:g} {score.units}'
        if not reasons:choices.append((rpm,stat.peak,run.uid,run))
        lines.append(f'#{run.uid} · peak {tu.absolute(stat.peak):.1f} {tu.symbol()} · mean {rpm:.0f} RPM'+extra+' · '+(', '.join(reasons) or 'eligible'))
    winner=min(choices)[-1] if choices else None
    return winner,lines
