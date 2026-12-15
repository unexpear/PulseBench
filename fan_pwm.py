# SPDX-License-Identifier: GPL-3.0-or-later
import temp_units as tu
"""Read-only PWM telemetry and attribution for the local Higher PWM mix."""
import math,os,time,tomllib,hashlib,json
from pathlib import Path
from functools import lru_cache

PRESET='Fan PWM'
CPU='CPU fan PWM %'
GPU='GPU fan PWM %'
CASE='Case fan PWM %'
HEAT='Thermal demand %'
KEYS=(CPU,GPU,CASE,HEAT)
AUTO_SUFFIX=' auto start %'

def auto_key(key):
    return key.removesuffix(' PWM %')+AUTO_SUFFIX

CPU_START,GPU_START=auto_key(CPU),auto_key(GPU)
CPU_MODE_NOTE=('IT8696 · CPU PWM mode unverified. Older readings may show the firmware start '
               'setting. Check RPM for fan speed.')
COLORS={'CPU PWM':'#72e4c4','GPU PWM':'#83b8ff','CPU heat':'#ff916c','GPU heat':'#d9a5ff',
        'CPU start':'#b7d997','GPU start':'#bfa6df',
        'Minimum':'#f4d776','Tie':'#e1ebf2','Unclear':'#83939f'}

def unverified_cpu(row):
    """Use the recorded controller, never the current PC or a guessed duty value."""
    if CPU not in row or CPU_START in row:return False
    # Auto-start keys show this sample already distinguished firmware settings.
    if any(k.endswith(AUTO_SUFFIX) for k in row):return False
    return any(k.startswith(('it8696 ','it8696_')) and k.endswith((' RPM',' PWM %')) for k in row)

def inputs(row):
    """The relay may pass a fixed firmware setting. Never call it live duty."""
    return (CPU if CPU in row else CPU_START, GPU if GPU in row else GPU_START)

def expected(row):
    """HEAT is saved only after validating the assigned mix and both relays."""
    cpu,gpu=inputs(row)
    if all(type(row.get(k)) in (float,int) and 0<=row[k]<=100 for k in (cpu,gpu,CASE,HEAT)):
        return max(row[cpu],row[gpu],row[HEAT])

def config_paths():
    return (Path.home()/'.local/state/coolercontrol-monitor/config.toml',
            Path('/etc/coolercontrol/config.toml'))

def bindings(config):
    for device,settings in config.get('device-settings',{}).items():
        for channel,value in settings.items():
            if not isinstance(value,dict) or not value.get('profile_uid'):continue
            try:
                result=profile(config,value['profile_uid'])
                if not result:continue
                heat,inputs,virtual=result
                ref=[device,channel,virtual,sorted(inputs)]
                uid=hashlib.sha256(json.dumps(ref).encode()).hexdigest()
                yield uid,channel,heat,device,inputs
            except (KeyError,ValueError,TypeError,IndexError,AttributeError,OverflowError):continue

def discover():
    for path in config_paths():
        try:
            if path.stat().st_size<=1048576:
                yield from bindings(tomllib.loads(path.read_text()))
        except (OSError,ValueError,TypeError,AttributeError):continue

def profile(config,assignment):
    """Validate the actual assigned mix and curves before explaining the output."""
    profiles={p['uid']:p for p in config['profiles']}
    sensors={s['id']:s for s in config['custom_sensors']}
    mix=profiles[assignment]
    virtual=None
    if (mix['p_type']!='Mix' or mix['mix_function_type']!='Max'
            or len(mix['member_profile_uids'])!=3 or mix.get('function_uid','0')!='0'):return
    heat=None
    files=set()
    for member in mix['member_profile_uids']:
        p=profiles[member]
        src=p['temp_source']
        if virtual is None:virtual=src['device_uid']
        if p['p_type']!='Graph' or src['device_uid']!=virtual or p.get('function_uid','0')!='0':return
        sensor=sensors[src['temp_name']]
        points=p['speed_profile']
        if sensor['cs_type']=='File':
            if points!=[[0,40],[40,40],[60,60],[80,80],[100,100]]:return
            files.add(sensor['file_path'])
        elif sensor['cs_type']=='Mix' and sensor['mix_function']=='Max':
            inputs=[s['temp_source'] for s in sensor['sources']]
            if len(inputs)!=2 or len({s['device_uid'] for s in inputs})!=2:return
            if len(points)<2 or points[0][1]!=40 or points[-1][1]!=100:return
            if any(not (math.isfinite(t) and math.isfinite(v)) for t,v in points):return
            if any(t>=u or v>w for (t,v),(u,w) in zip(points,points[1:])):return
            heat=points
    if files=={'/run/pulsebench-duty/cpu','/run/pulsebench-duty/gpu'} and heat:return heat,[(s['device_uid'],s['temp_name']) for s in inputs],virtual

@lru_cache(maxsize=2)
def read_profile(path,mtime,size,binding,channel=None):
    if size<=1048576:
        return next((points for uid,ch,points,_,_ in bindings(tomllib.loads(path.read_text()))
                     if uid==binding and (channel is None or channel==ch)),None)

def heat_duty(points,temp):
    if temp<=points[0][0]:return points[0][1]
    for (a,low),(b,high) in zip(points,points[1:]):
        if temp<=b:return low+(temp-a)*(high-low)/(b-a)
    return points[-1][1]

def temperatures(row):
    def match(kind):
        if kind+' demand °C' in row:return row[kind+' demand °C']
        values=[v for k,v in row.items() if k.startswith(kind+' ') and k.endswith(' °C')]
        if len(values)==1:return values[0]
        primary=[v for k,v in row.items() if k.startswith(kind+' ') and k.endswith((' (Tctl) °C',' (edge) °C',' (Package id 0) °C'))]
        if len(primary)==1:return primary[0]
    return match('CPU'),match('GPU')

def add_demand(row,cfg=None,*,channel=None,full_mode=False):
    cpu,gpu=inputs(row)
    if not all(k in row for k in (cpu,gpu,CASE)):return
    cfg=cfg or {}
    if full_mode and (not channel or not cfg.get('binding') or row[CASE]!=100):return
    try:
        points=None
        for path in config_paths():
            if not path.is_file():continue
            stat=path.stat()
            points=read_profile(path,stat.st_mtime_ns,stat.st_size,cfg.get('binding'),channel)
            if points:break
        if not points:return
        relay_full=False
        for name,key in [('cpu',cpu),('gpu',gpu)]:
            f=Path(os.environ['XDG_RUNTIME_DIR'])/'pulsebench-duty'/name
            # The relay replaces files atomically. Check the age of the same
            # file we read, including when it updates between the two reads.
            with f.open() as stream:
                duty=int(stream.read())/1000
                if not 0<=time.time()-os.fstat(stream.fileno()).st_mtime<=3:return
            if not 0<=duty<=100 or abs(duty-row[key])>2:return
            if duty==row[key]==100:relay_full=True
        if cfg.get('binding'):
            temps=row[cfg['cpu']],row[cfg['gpu']]
        else:temps=temperatures(row)
        if None in temps or not all(map(math.isfinite,temps)):return
        thermal=heat_duty(points,max(temps))
        # IT8696 reports full-speed manual PWM as mode 0. A forced override
        # looks identical, so only infer an input if the mix also requests 100%.
        if full_mode and thermal!=100 and not relay_full:return
        if cfg.get('binding'):
            row['CPU demand °C'],row['GPU demand °C']=temps
        row[HEAT]=round(thermal,2)
    except (OSError,KeyError,ValueError,TypeError,IndexError,AttributeError,OverflowError):
        return

def reason(row):
    if not any(k in row for k in (*KEYS,CPU_START,GPU_START)):return None
    high=expected(row)
    if high is None or abs(high-row[CASE])>2:return 'Unclear'
    winners=[k for k in (*inputs(row),HEAT) if high-row[k]<=1]
    if len(winners)!=1:return 'Tie'
    if winners[0]==CPU:return 'Unclear' if unverified_cpu(row) else 'CPU PWM'
    if winners[0]==GPU:return 'GPU PWM'
    if winners[0]==CPU_START:return 'CPU start'
    if winners[0]==GPU_START:return 'GPU start'
    if row[HEAT]==40:return 'Minimum'
    a,b=temperatures(row)
    if a is None or b is None:return 'Unclear'
    if abs(a-b)<.5:return 'Tie'
    return 'CPU heat' if a>b else 'GPU heat'

def bands(rows):
    """Only shade the recorded span. Leave gaps for missed or pre-upgrade samples."""
    segments=[]
    previous=None
    for stamp,row in rows:
        label=reason(row)
        if label is not None:
            if previous is not None and not getattr(row,'break_before',False) and stamp-previous<=max(1.65*getattr(row,'period',20),getattr(row,'plot_width',0)*2):
                mid=(previous+stamp)/2
                segments[-1][1]=mid
                if segments[-1][2]==label:segments[-1][1]=stamp
                else:segments.append([mid,stamp,label])
            else:segments.append([stamp,stamp,label])
        previous=stamp if label else None
    return segments

def paint(p,area,x,segments):
    from PySide6.QtCore import Qt,QRectF
    from PySide6.QtGui import QColor
    p.save()
    p.setPen(QColor('#cad8e0'))
    p.drawText(QRectF(2,4,65,17),Qt.AlignRight|Qt.AlignVCenter,'Likely input')
    p.setPen(QColor('#101924'))
    for start,end,label in segments:
        a,b=x(start),x(end)
        rect=QRectF(a,5,max(1,b-a),16)
        p.fillRect(rect,QColor(COLORS[label]))
        if b-a>p.fontMetrics().horizontalAdvance(label)+12:
            p.drawText(rect,Qt.AlignCenter,label)
    p.restore()

def detail(row):
    label=reason(row)
    if not label:return 'No PWM history for this reading'
    text={'Minimum':'40% minimum','Unclear':'Unclear · missing input or delayed response',
          'Tie':'Tie · similar demands'}.get(label,label)
    if label in ('CPU heat','GPU heat'):
        a,b=temperatures(row)
        text+=f' ({tu.absolute(max(a,b)):.1f} {tu.symbol()})'
    notes=[]
    if unverified_cpu(row):notes.append(CPU_MODE_NOTE)
    for key,part in ((CPU_START,'CPU'),(GPU_START,'GPU')):
        if key in row:notes.append(f'{part} on auto · start {row[key]:.1f}% · live PWM unavailable')
    if row.get(CASE)==100 and label!='Unclear':
        notes.append('Full speed · override possible')
    return ' · '.join([f'<b style="color:{COLORS[label]}">Likely input · {text}</b>',*notes])

class DutyCheck:
    """Screen Higher PWM records without assuming a controller was active."""
    def __init__(self):
        self.last=self.start=self.period=self.kind=None
        self.longest={}
        self.when={}
        self.events={}
        self.samples=0

    def observe(self,t,row,bound=False):
        period=row.period
        if (self.last is None or period!=self.period or getattr(row,'break_before',False)
                or not 0<t-self.last<=1.5*period):
            self.start=None
        self.last,self.period=t,period
        kind=None
        if 0<period<=5 and all(type(row.get(k)) in (float,int) and 0<=row[k]<=100 for k in (*inputs(row),CASE)):
            high=expected(row)
            if high is not None:
                self.samples+=1
                if high-row[CASE]>=5:kind='shortfall'
            elif bound and row[CASE]<35:
                # The verified Higher PWM binding has a 40% minimum. Without
                # demand data we can only flag an inconsistency with that mix.
                kind='unverified'
        if not kind:
            self.start=None
            return
        if self.start is None or self.kind!=kind:
            self.start,self.kind,self.count,self.reported=t,kind,0,False
        self.count+=1
        if t-self.start>=15 and self.count>=4:
            if not self.reported:self.events[kind]=self.events.get(kind,0)+1
            self.reported=True
            if t-self.start>self.longest.get(kind,0):
                self.longest[kind]=t-self.start
                self.when[kind]=self.start

    def report(self):
        lines=[]
        for kind,count in self.events.items():
            detail=('Case duty was at least 5 percentage points below the strongest recorded demand.'
                    if kind=='shortfall' else
                    'Thermal demand was missing and case duty fell below 35%. The configured Higher PWM mix has a 40% floor. A different profile may have been active.')
            start=time.strftime("%b %d %H:%M",time.localtime(self.when[kind]))
            lines.append(f"Case fan check · {count} sustained intervals · longest {self.longest[kind]:.0f} s starting {start}. "
                         +detail+' Check the active profile, wake recovery and controller delays.')
        return '\n'.join(lines)
