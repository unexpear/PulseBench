# SPDX-License-Identifier: GPL-3.0-or-later
import temp_units as tu
"""Streaming statistics for a selected local hardware profile. No raw history changes."""
import math
import json
from collections import Counter
from statistics import median
from bisect import bisect_right
from pathlib import Path
import fan_pwm
import knowledge
import hardware_profiles as hp
from app_traffic import interval_bounds


class Series:
    """Stable online moments. Pair statistics use only simultaneous measurements."""
    __slots__=('n','low','high','peak_time','avg','m2','time_avg','time_m2','cross',
               'prev','stamp','period','elapsed','area','pairs','x','y','xx','yy','xy')
    def __init__(self):
        self.n=self.pairs=0
        self.avg=self.m2=self.time_avg=self.time_m2=self.cross=0.
        self.x=self.y=self.xx=self.yy=self.xy=self.elapsed=self.area=0.
        self.low=math.inf
        self.high=-math.inf
        self.period=0

    def push(self,t,v,period=0,reference=None):
        if not math.isfinite(v):return
        if v<self.low:self.low=v
        if v>self.high:self.high=v;self.peak_time=t
        if self.period and period==self.period and 0<t-self.stamp<=1.65*period:
            dt=t-self.stamp
            self.elapsed+=dt
            self.area+=dt*(v+self.prev)*.5
        self.prev,self.stamp,self.period=v,t,period
        self.n+=1
        dv=v-self.avg
        dt=t-self.time_avg
        self.avg+=dv/self.n
        self.time_avg+=dt/self.n
        self.m2+=dv*(v-self.avg)
        self.time_m2+=dt*(t-self.time_avg)
        self.cross+=dt*(v-self.avg)
        if reference is not None and math.isfinite(reference):
            self.pairs+=1
            dx=v-self.x;dy=reference-self.y
            self.x+=dx/self.pairs;self.y+=dy/self.pairs
            self.xx+=dx*(v-self.x);self.yy+=dy*(reference-self.y)
            self.xy+=dx*(reference-self.y)

    @property
    def sigma(self):return math.sqrt(max(0,self.m2/self.n))

    @property
    def trend(self):
        if self.n>=3 and self.time_m2>0:return 60*self.cross/self.time_m2

    @property
    def correlation(self):
        if self.pairs>=30 and self.xx>0 and self.yy>0:
            return min(1.,max(-1.,self.xy/math.sqrt(self.xx*self.yy)))

    def values(self,key):
        return (self.n,self.low,self.avg,self.high,self.sigma,self.trend,
                self.area/self.elapsed if self.elapsed else None,self.elapsed or None,
                self.area/3600 if self.elapsed and key.endswith(' W') else None,
                self.pairs or None,self.correlation,self.peak_time)


def slow_frame_rule(peaks):
    """Use the same one-second peaks and robust cutoff in every game analysis."""
    values=list(peaks)
    center=median(values)
    mad=median(abs(v-center) for v in values)
    return center,mad,max(33.3,center+3*1.4826*mad)


def phases(frames,rule=None):
    """Cluster unusual peak-frame seconds near the edges, without assuming game state."""
    if len(frames)<90:return []
    values=[v[1] for v in frames]
    center,mad,limit=rule or slow_frame_rule(values)
    events=[i for i,v in enumerate(values) if v>=limit]
    groups=[]
    for i in events:
        if (not groups or frames[i][0]-frames[groups[-1][-1]][0]>30 or
                frames[i][0]-frames[groups[-1][-1]][0]!=i-groups[-1][-1]):groups.append([])
        groups[-1].append(i)
    lo=0;hi=len(frames)
    if groups and len(groups[0])>=2 and groups[0][0]<15 and groups[0][-1]<len(frames)//3:
        lo=groups[0][-1]+1
    if groups and len(groups[-1])>=2 and groups[-1][-1]>=len(frames)-15 and groups[-1][0]>=2*len(frames)//3:
        hi=groups[-1][0]
    lines=[f'Frame stability · median one-second peak {center:.2f} ms, MAD {mad:.2f} ms. {len(events)}/{len(frames)} seconds reached {limit:.1f} ms.']
    for label,segment in [('Opening burst',frames[:lo]),('Middle' if lo or hi<len(frames) else 'Whole run',frames[lo:hi]),('Closing burst',frames[hi:])]:
        if not segment:continue
        fps=1000*sum(r[2] for r in segment)/sum(r[3] for r in segment)
        lines.append(f'{label} · {len(segment)} recorded seconds, {fps:.1f} FPS, {sum(r[1]>=limit for r in segment)} slow seconds, worst {max(r[1] for r in segment):.1f} ms.')
    return lines


class Analysis:
    def __init__(self,reference=None):
        self.reference=reference
        self.series={}
        self.fans=Counter()
        self.hardware=knowledge.Knowledge()
        self.duty_check=fan_pwm.DutyCheck()
        self.rebuilt=0
        self.frames={}
        self.notes=[]
        self.skipped=0
        self.keys=set()
        self.pressure=Counter()
        self.paired=set()
        self.threshold=None

    def add(self,key,t,v,period=0,ref=None):
        if type(v) not in (float,int) or not math.isfinite(v):return
        series=self.series.get(key)
        if series is None:series=self.series[key]=Series()
        series.push(t,v,period,ref)

    def prepare(self,db,start,end,session,cancel):
        spans=hp.periods(db)
        self.cfg=hp.load(db,spans[-1][1]) if spans else {}
        edges=[x[0] for x in spans]
        def matches(t):
            i=bisect_right(edges,t)-1
            return not spans or (i>=0 and spans[i][1:]==spans[-1][1:])
        self.matches=matches
        if not self.reference:self.reference='Peak frame ms' if session else 'CPU usage %'
        raw=[]
        query='SELECT game,bucket,count,total_ms,fps,peak FROM game_frames WHERE bucket>=? AND bucket<?'
        args=(start,end)
        if session:query+=' AND game=?';args+=(session[0],)
        for i,(game,t,n,ms,low,peak) in enumerate(db.execute(query+' ORDER BY bucket',args)):
            if not i%256 and cancel():return
            if not matches(t) or ms<=0:continue
            prefix=f'Steam {game} · '
            for key,value in [('Peak frame ms',peak),('Mean FPS',1000*n/ms),('Minimum FPS',low),
                              ('Frames',n),('Total frame ms',ms),('Mean frame ms',ms/n if n else None)]:
                self.add(prefix+key,t,value,1)
            if session:
                raw.append((t,peak,n,ms))
                self.frames[t]=peak
        if session and raw:
            rule=slow_frame_rule(self.frames.values())
            self.notes.extend(phases(raw,rule))
            self.threshold=rule[2]
        tables={r[0] for r in db.execute("select name from sqlite_master where type='table'")}
        if 'benchmark_runs' in tables:self.benchmarks(db,start,end)
        self.context=iter(db.execute('SELECT stamp,data FROM process_context WHERE stamp BETWEEN ? AND ? ORDER BY stamp',(start,end)))
        self.next_context=next(self.context,None)

    def benchmarks(self,db,start,end):
        from quick_tests import UNITS
        from benchmarks import REV,COMPARABLE
        from openbench import xml_file
        from xml.etree.ElementTree import ParseError
        root=Path(db.execute('pragma database_list').fetchone()[2]).parent
        sql="SELECT id,profile,started,ended,summary,status FROM benchmark_runs WHERE status IN (?,?) AND started>=? AND ended<=?"
        for uid,name,t,b,raw,status in db.execute(sql,(*COMPARABLE,start,end)):
            try:hp.check_trial(db,t,b)
            except ValueError:continue
            prefix='Benchmark · '+name+' · '
            self.add(prefix+'Duration s',t,b-t)
            try:
                if name in UNITS:
                    data=json.loads(raw)
                    for unit,v in zip(UNITS[name],data['scores']):self.add(prefix+unit,t,v)
                    self.add(prefix+'Peak °C',t,data['peak'])
                    for key,v in data.get('power',{}).items():self.add(prefix+key,t,v)
                else:
                    scores=xml_file(root/'phoronix'/REV/'test-results'/f'pulsebench-{uid}'/'composite.xml')
                    if not scores:raise ValueError('No numeric scores')
                    for score in scores:
                        # Two different tests in a suite can use the same scale and description.
                        scope=score.profile+' · ' if status=='Results saved' else ''
                        self.add(prefix+scope+(score.description+' '+score.units).strip(),t,score.value)
                    if status=='Results saved':
                        self.notes.append(f'Benchmark #{uid} · {name} · {len(scores)} individual results. Check the log for expanded profiles or skipped tests.')
            except (ValueError,OSError,KeyError,AttributeError,TypeError,ParseError):
                self.skipped+=1

    def process(self,t,d):
        for field,unit in [('top','CPU %'),('memory','RSS MiB')]:
            for name,v in d.get(field) or ():self.add(f'Process · {name} · {unit}',t,v)
        for name,addr,engine,v in d.get('graphics',[]):
            self.add(f'Process · {name} · {addr} {engine} ms',t,v)
        if d.get('network_partial'):
            self.skipped+=1
            return
        seconds=d.get('network_seconds')
        if seconds is not None:
            bounds=interval_bounds(t,d)
            if bounds is None:
                self.skipped+=1
                return
            for name,proto,rx,tx in d.get('network_protocols',[]):
                for direction,v in [('RX',rx),('TX',tx)]:
                    self.add(f'Traffic · {name} · {proto} {direction} KiB/s',bounds[1],v/1024/seconds)
        for name,direction,v in d.get('network',[]):
            self.add(f'Traffic · {name} · fallback {direction} KiB/s',t,v)

    def observe(self,ts,row):
        self.keys.update(row)
        self.hardware.observe(ts,row,self.cfg)
        self.duty_check.observe(ts,row,self.cfg.get('binding'))
        ref=self.frames.get(int(ts)) if self.reference=='Peak frame ms' else row.get(self.reference)
        for key,v in row.items():
            self.add(key,ts,v,row.period,ref if key!=self.reference else None)
        sec=int(ts)
        if sec in self.frames and sec not in self.paired:
            self.paired.add(sec)
            slow=self.frames[sec]>=self.threshold
            for name,value in [('RAM',row.get('RAM used %')),('VRAM',max((v for k,v in row.items() if k.endswith(' VRAM used %')),default=None))]:
                if value is not None:self.pressure[name,value>=90,slow]+=1
        while self.next_context and self.next_context[0]<=ts:
            stamp,raw=self.next_context
            if stamp==ts:self.process(stamp,json.loads(raw))
            self.next_context=next(self.context,None)
        if fan_pwm.HEAT in row and self.cfg.get('binding') and 'CPU demand °C' not in row:
            a,b=self.cfg.get('cpu'),self.cfg.get('gpu')
            if a in row and b in row:
                row=dict(row,**{'CPU demand °C':row[a],'GPU demand °C':row[b]})
                self.rebuilt+=1
        reason=fan_pwm.reason(row)
        if reason:self.fans[reason]+=1

    def report(self):
        lines=list(self.notes)
        self.hardware.ranges=knowledge.baseline(self.hardware.blocks)
        self.hardware.devices=knowledge.inventory()
        unusual=[x for x in self.hardware.ranges if not x.startswith('Typical')]
        if unusual:lines.append(f'Hardware trends · {len(unusual)} readings outside the usual range for similar loads. Review Hardware & cooling for details.')
        warning=self.duty_check.report()
        if warning:lines.append(warning)
        lines.append(f'Channel analysis · {len(self.series)} numeric series. See Measurements for formulas and individual results.')
        for name in ('RAM','VRAM'):
            high=self.pressure[name,True,True];normal=self.pressure[name,False,True]
            high_n=high+self.pressure[name,True,False]
            normal_n=normal+self.pressure[name,False,False]
            if min(high_n,normal_n)>=10:
                lines.append(f'{name} pressure · slow seconds (≥{self.threshold:.1f} ms) at ≥90% usage {high}/{high_n} ({100*high/high_n:.1f}%), below 90% {normal}/{normal_n} ({100*normal/normal_n:.1f}%). Loading or other activity may explain both.')
        if self.fans:
            lines.append('Estimated case fan input · '+', '.join(f'{name} {n:,}' for name,n in self.fans.most_common())+
                         (f'. Reconstructed source temperatures for {self.rebuilt:,} older readings using matching saved roles.' if self.rebuilt else ''))
        for key,s in self.series.items():
            if key.startswith('GPU ') and key.endswith((' (edge) °C',' (junction) °C',' (mem) °C','core °C')):
                lines.append(f'{tu.label(key)} · {tu.absolute(s.avg):.1f} {tu.symbol()} average, {tu.absolute(s.high):.1f} {tu.symbol()} peak.')
        if self.skipped:lines.append(f'Data quality · excluded {self.skipped} partial network intervals or unavailable benchmark details.')
        return lines
