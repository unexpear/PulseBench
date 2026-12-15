# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only inventory and workload-conditioned estimates from local recordings."""
from collections import defaultdict, deque
from functools import lru_cache
from math import isfinite,ceil
from pathlib import Path
import re
from statistics import median,mean
import temp_units as tu
from telemetry import txt
import fan_pwm as pwm

def pci_names(path,wanted):
    """Read vendor/device entries only, without mistaking subsystem IDs for devices."""
    found={}
    vendor=None
    try:
        with path.open(encoding='utf8',errors='replace') as f:
            for line in f:
                if line.startswith('#') or not line.strip():continue
                if not line.startswith('\t'):
                    vendor=line[:4].lower() if re.match(r'[\da-fA-F]{4}\s',line) else None
                elif vendor and re.match(r'\t[\da-fA-F]{4}\s',line):
                    key=(vendor,line[1:5].lower())
                    if key in wanted:found[key]=line[5:].strip()[:120]
    except OSError:pass
    return found

@lru_cache(maxsize=1)
def inventory():
    from resources import models
    root=Path('/sys/class/dmi/id')
    board=' '.join(txt(root/p) for p in ('board_vendor','board_name')).strip()
    cpu=re.search(r'^model name\s*:\s*(.+)$',txt(Path('/proc/cpuinfo')),re.M)
    ram=re.search(r'MemTotal:\s*(\d+)',txt(Path('/proc/meminfo')))
    lines=[]
    if board:lines.append('Board · '+board)
    if cpu:lines.append('CPU · '+cpu[1])
    if ram:lines.append(f'Memory · {int(ram[1])/1048576:.1f} GiB usable')
    for addr,name in models().items():lines.append(f'GPU {addr} · {name}')
    devices={}
    for dev in sorted(Path('/sys/bus/pci/devices').glob('*')):
        kind={'01':'Storage','02':'Network','04':'Multimedia'}.get(txt(dev/'class')[2:4])
        if kind:devices[dev.name]=(kind,(txt(dev/'vendor')[2:],txt(dev/'device')[2:]))
    wanted={pair for _,pair in devices.values()}
    names={}
    for folder in ('hwdata','misc','pciutils'):
        names.update(pci_names(Path('/usr/share')/folder/'pci.ids',wanted-names.keys()))
        if len(names)==len(wanted):break
    for addr,(kind,key) in devices.items():
        lines.append(f'{kind} {addr} · '+names.get(key,':'.join(key)))
    return lines

def number(v):
    return type(v) in (float,int) and isfinite(v)

def confidence(n):
    return 'High' if n>=60 else 'Moderate' if n>=15 else 'Low'

def fmt(v,unit):
    return f'{tu.absolute(v):.1f} {tu.symbol()}' if unit=='°C' else f'{v:.0f} {unit}'

def channels(keys,cfg):
    """Keep GPU measurements paired to their own PCI address."""
    for k in sorted(keys):
        if k=='CPU policy mean MHz' or (k.startswith('CPU ') and k.endswith(' °C') and k!='CPU demand °C'):
            yield k,'CPU usage %'
        elif k.startswith('GPU [') and k.endswith(('core MHz',' °C',' RPM')):
            load=next((x for x in keys if x.endswith(' usage %') and x.startswith(k.split(']')[0]+'] ') and 'VRAM' not in x),None)
            if load:yield k,load
    for key,role in cfg.get('roles',{}).items():
        if role in ('CPU','Case','Radiator'):
            yield key+' RPM','CPU usage %' if role=='CPU' else 'combined'

def baseline(blocks):
    """Hold out the newest quarter. Compare like loads to prior percentiles."""
    from timeline_views import display_names
    split=len(blocks)*3//4
    history=defaultdict(list)
    recent=defaultdict(list)
    for i,block in enumerate(blocks):
        for key,(load,v) in block.items():
            (history if i<split else recent)[key,min(4,int(load//20))].append(v)
    names=display_names({key for key,_ in recent})
    results=[]
    for (key,band),values in recent.items():
        prior=sorted(history[key,band])
        n=len(prior)
        if n<10 or len(values)<3:continue
        unit=key.split()[-1]
        low,high=prior[ceil(.05*n)-1],prior[ceil(.95*n)-1]
        now=median(values)
        pad={'°C':3,'MHz':max(150,.10*median(prior)),'RPM':max(100,.10*median(prior))}[unit]
        flag='Above usual' if now>high+pad else 'Below usual' if now<low-pad else 'Typical'
        line=(f'{flag} · {names[key]} at {20*band}–{20*band+20}% load · recent {fmt(now,unit)}'
              f' · prior {fmt(low,unit)} – {fmt(high,unit)} · {n} earlier / {len(values)} recent windows'
              f' · {confidence(min(n,5*len(values)))} confidence')
        if flag!='Typical':
            line+=' · '+{'RPM':'Check fan mode, fan stop and the active curve.',
                         'MHz':'Compare power mode and workload before attributing a clock change to throttling.',
                         '°C':'Compare ambient temperature, component power and airflow.'}[unit]
        results.append((flag=='Typical',line))
    return [line for _,line in sorted(results)]

def cooling(groups,target):
    """Adjacent observed RPM bands at similar load, power and temperature source."""
    lines=[]
    for (source,cpu,gpu,power),bands in sorted(groups.items()):
        valid=[]
        for band,rows in sorted(bands.items()):
            if len(rows)<5:continue
            rpms,temps,peaks,duties=zip(*rows)
            center=median(temps)
            valid.append((median(rpms),median(temps),max(peaks),len(rows),median(abs(t-center) for t in temps),median(duties)))
        previous=None
        for a,b in zip(valid,valid[1:]):
            if b[0]-a[0]<100:
                previous=None
                continue
            gain=(a[1]-b[1])*100/(b[0]-a[0])
            rating='Moderate' if min(a[3],b[3])>=15 else 'Low'
            text=(f'{source} warmer · CPU {cpu*10}–{cpu*10+10}% · GPU {gpu*10}–{gpu*10+10}% · GPU power {power*20}–{power*20+20} W'
                  f' · {a[0]:.0f} → {b[0]:.0f} RPM · {fmt(a[1],"°C")} → {fmt(b[1],"°C")}'
                  f' · observed cooling {tu.delta(gain):+.2f} {tu.symbol()} per 100 RPM'
                  f' · {a[3]} / {b[3]} windows · {rating} confidence')
            if previous is not None and previous>0 and 0<=gain<previous/2:
                text+=' · Possible diminishing returns.'
            previous=gain
            if (40<=a[5]<b[5] and max(a[2],b[2])<=target-3 and 0<=a[1]-b[1]<=1 and max(a[4],b[4])<=1):
                text+=(f' Quieter trial · test a gentler ramp through {fmt(a[1],"°C")} → {ceil(a[5])}% (observed {a[0]:.0f} RPM).'
                       f' Lower-speed peak {fmt(a[2],"°C")}. Keep the start floor and full-speed protection. Verify with tagged runs.')
            lines.append(text)
    return lines

class Knowledge:
    def __init__(self):
        self.blocks=deque(maxlen=20160)
        self.pending=[]
        self.groups=defaultdict(lambda:defaultdict(list))
        self.keys=None
        self.skipped=0

    def observe(self,t,row,cfg):
        step=row.period
        if (self.pending and (step!=self.step or getattr(row,'break_before',False)
                or not 0<t-self.last<=1.5*step)):
            self.pending.clear()
        if not 0<step<=5:return
        if not self.pending:self.begin=t
        self.last,self.step=t,step
        self.pending.append(row)
        if t-self.begin+step<29.5:return
        rows=self.pending
        self.pending=[]
        if len(rows)*step<27:return
        keys=set().union(*rows)
        if keys!=self.keys:
            self.keys=keys
            self.channels=list(channels(keys,cfg))
        cache={}
        def series(key):
            if key not in cache:
                vals=[r.get(key) for r in rows]
                cache[key]=vals if all(number(x) for x in vals) else []
            return cache[key]
        cpu=series('CPU usage %')
        gpu_loads=[series(k) for k in keys if k.startswith('GPU [') and k.endswith(' usage %') and 'VRAM' not in k]
        if cpu and gpu_loads and all(gpu_loads):
            cache['combined']=[max(v) for v in zip(cpu,*gpu_loads)]
        case=[k+' RPM' for k,v in cfg.get('roles',{}).items() if v=='Case']
        verified=False
        demands=[pwm.expected(r) for r in rows] if cfg.get('binding') else []
        if demands and None not in demands and len({pwm.inputs(r) for r in rows})==1:
            errors=[abs(high-r[pwm.CASE]) for high,r in zip(demands,rows)]
            verified=median(errors)<=2 and max(errors)<=5 and min(series(pwm.CASE))>=38
        if case and cfg.get('binding') and not verified:self.skipped+=1
        block={}
        for key,load in self.channels:
            if key in case and cfg.get('binding') and not verified:continue
            values,usage=series(key),series(load)
            if not values or not usage or min(usage)<0 or max(usage)>100:continue
            if min(values)<0 or (key.endswith(' °C') and max(values)>150):continue
            block[key]=(mean(usage),median(values))
        self.blocks.append(block)
        if len(case)!=1 or not verified or not cpu:return
        prefix=cfg.get('gpu','').partition(']')[0]+'] '
        def unique(suffix):
            hits=[k for k in keys if k.startswith(prefix) and k.endswith(suffix) and 'VRAM' not in k]
            return series(hits[0]) if len(hits)==1 else []
        gpu=unique(' usage %')
        watts=unique(' W')
        rpm=series(case[0])
        a=series('CPU demand °C') or series(cfg.get('cpu'))
        b=series('GPU demand °C') or series(cfg.get('gpu'))
        if not all((a,b,gpu,watts,rpm)) or min(rpm)<=0 or min(watts)<0:return
        if min(a+b)<0 or max(a+b)>150 or min(cpu+gpu)<0 or max(cpu+gpu)>100:return

        if any(max(v)-min(v)>limit for v,limit in ((cpu,15),(gpu,15),(rpm,150))):return
        # Short power bursts are common even in steady scenes. Compare ten-second means.
        width=len(watts)//3
        if max(abs(mean(part)-mean(watts)) for part in (watts[:width],watts[width:-width],watts[-width:]))>max(10,.12*mean(watts)):return
        temps=[max(x,y) for x,y in zip(a,b)]
        if abs(median(temps[:3])-median(temps[-3:]))>2:return
        source='CPU' if median(a)>=median(b) else 'GPU'
        bucket=(source,min(9,int(mean(cpu)//10)),min(9,int(mean(gpu)//10)),int(mean(watts)//20))
        speed=median(rpm)
        self.groups[bucket][int(speed//200)].append((speed,median(temps),max(temps),median(series(pwm.CASE))))

def report(data,target):
    lines=['Operating ranges · Latest quarter of complete 30 s windows against the earlier three quarters of this selection. Load bands use CPU or the same GPU. Case fans use the busier component. Confidence describes coverage.']
    lines.extend(data.ranges or ['Learning · Need 10 earlier and 3 recent windows at similar load. Try a wider range or record at 1–5 s intervals.'])
    if data.skipped:
        lines.append(f'Case data quality · Excluded {data.skipped:,} windows with incomplete or inconsistent Higher PWM evidence from case fan comparisons.')
    lines.append('Cooling efficiency · Case RPM versus the hotter mapped CPU or GPU reading. Similar utilization and GPU power can still hide workload and room temperature changes. RPM is a noise proxy.')
    pairs=cooling(data.groups,target)
    busy={key:bands for key,bands in data.groups.items() if max(key[1:3])>=6}
    busy_count=sum(len(rows) for bands in busy.values() for rows in bands.values())
    total=sum(len(rows) for bands in data.groups.values() for rows in bands.values())
    lines.append(f'Coverage · {busy_count:,} of {total:,} stable 30 s windows averaged at least 60% CPU or GPU use.')
    if not cooling(busy,target):
        lines.append('No matched fan speeds under that load yet. Lower-load comparisons cannot establish a gaming curve. Repeat the same scene or benchmark with comparable settings.')
    if pairs:lines.extend(pairs)
    else:
        windows=sum(len(rows) for bands in data.groups.values() for rows in bands.values())
        lines.append(f'Learning · {windows:,} stable cooling windows. Need a mapped Higher PWM case fan and five stable 30 s windows at each of two comparable speeds. Record more games or compare tagged runs. No quieter setting established.')
    lines.extend(data.devices or ['No hardware inventory available.'])
    return lines

METHODS="""<p><b>Operating ranges</b> · At 1–5 s cadence, collect separate 30 s windows with at least 90% coverage and no long gaps. Compare the most recent quarter of up to 20,160 windows with the earlier 75% in 20 percentage point load bands. A recent median outside the earlier 5th–95th percentile range must also clear 3 °C, 150 MHz or 100 RPM (at least 10% for clocks and RPM). These are local comparisons, not manufacturer limits. Low confidence starts at 10 earlier and 3 recent windows, moderate at 15 and 3, high at 60 and 12.</p>
<p><b>Cooling</b> · Group stable windows by hotter component, CPU and GPU load in 10 point bands and GPU power in 20 W bands. Compare neighboring 200 RPM bands at least 100 RPM apart. Gain = 100 × (lower-speed median temperature − higher-speed median temperature) / RPM difference. A positive gain followed by less than half that gain, down to zero, suggests diminishing returns. Five windows per speed give low confidence and 15 give moderate. A quieter trial requires peaks at least 3 °C below target, medians within 1 °C and median absolute deviations up to 1 °C. Airflow, ambient temperature and response delays can confound comparisons. Verify using matched benchmarks.</p>
<p><b>Inventory</b> · Linux DMI, procfs, sysfs, local libdrm and PCI IDs when available. Names may describe a family of devices. No serial numbers or online queries are needed.</p>"""
