# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only Linux telemetry; no device writes, shell calls, or network."""
import sample_codec
import hashlib, json, math, re, sqlite3, time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

PERIOD = 20  # default for new installs and legacy recordings
RECORDING_PERIODS = (1,2,5,10,20)

def recording_period(db):
    row=db.execute("SELECT value FROM preferences WHERE key='recording_period'").fetchone()
    return row[0] if row and row[0] in RECORDING_PERIODS else PERIOD

def set_recording_period(db,seconds):
    if seconds not in RECORDING_PERIODS:raise ValueError('Unsupported recording interval')
    db.execute("INSERT OR REPLACE INTO preferences(key,value) VALUES('recording_period',?)",(seconds,))

def period_at(db,stamp):
    row=db.execute('SELECT seconds FROM cadence WHERE ts<=? ORDER BY ts DESC LIMIT 1',(stamp,)).fetchone()
    return row[0] if row else PERIOD

class Sample(dict):
    __slots__=('period','plot_width','break_before')

RETENTION = 7 * 86400

def txt(path):
    try:
        return path.read_text(encoding='utf-8').strip()
    except (OSError, UnicodeError):
        return ''

def num(path, scale=1):
    try:
        n = float(txt(path)) / scale
        return n if math.isfinite(n) else None
    except ValueError:
        return None

def put(d, key, n):
    if n is not None:
        d[key] = round(n, 3)

PCI=re.compile(r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]")
CPU_CHIPS={'k10temp','coretemp','zenpower','cpu_thermal'}
VENDORS={'0x1002':'AMD','0x8086':'Intel','0x10de':'NVIDIA','0x1af4':'Virtio'}

def target(sys,path):
    """Only follow real, contained Linux device paths."""
    try:
        p=path.resolve(strict=True)
        p.relative_to(sys.resolve())
        return p
    except (OSError,ValueError,RuntimeError):return None

def device_id(sys,p):
    path=p.relative_to(sys.resolve()).as_posix()
    if PCI.fullmatch(p.name):return p.name
    if path.startswith('class/drm/') and p.name=='device':return p.parent.name
    if path.startswith('class/hwmon/') and p.parent.name=='hwmon':return p.name
    return f'{p.name}/{hashlib.sha256(path.encode()).hexdigest()[:12]}'

def driver_of(sys,device):
    path=target(sys,device/'driver')
    return path.name if path else ''

def block_devices(root):
    sys=root/'sys'
    for entry in sorted((sys/'class/block').glob('*')):
        if re.match(r'^(?:loop|zram|ram)\d+$',entry.name) or (entry/'partition').exists():continue
        node=target(sys,entry)
        if node is not None:yield entry,node

def drm_devices(root):
    sys=root/'sys'
    seen=set()
    for entry in sorted((sys/'class/drm').glob('card*')):
        if not re.fullmatch(r'card\d+',entry.name):continue
        dev=target(sys,entry/'device')
        if dev is not None and dev not in seen:
            seen.add(dev)
            yield dev

def gpu_devices(root,drm=None):
    """A PCI display controller is still detected if no DRM driver is bound."""
    sys=root/'sys'
    seen=set(drm_devices(root) if drm is None else drm)
    for p in sorted((sys/'bus/pci/devices').glob('*')):
        if not PCI.fullmatch(p.name):continue
        dev=target(sys,p)
        if dev is not None and re.fullmatch(r'0x03[0-9a-f]{4}',txt(dev/'class')):
            seen.add(dev)
    return sorted(seen)

@dataclass(frozen=True)
class HWM:
    node: Path
    device: Path
    chip: str
    tag: str

def hwmon_sources(root,gpus):
    sys=root/'sys'
    nodes=set()
    for base in [sys/'class/hwmon',*(dev/'hwmon' for dev in gpus)]:
        for alias in base.glob('hwmon*'):
            node=target(sys,alias)
            if node is not None:nodes.add(node)
    entries=[]
    for node in sorted(nodes):
        chip=txt(node/'name')
        if not chip:continue
        physical=target(sys,node/'device') if (node/'device').is_symlink() else None
        if physical is None:
            physical=node.parent.parent if node.parent.name=='hwmon' and node.parent!=sys/'class/hwmon' else node
        entries.append((node,physical,chip))
    count=Counter((physical,chip) for _,physical,chip in entries)
    return [HWM(node,physical,chip,device_id(sys,physical)+
                (f'/{node.name}' if count[physical,chip]>1 else ''))
            for node,physical,chip in entries]

def pci_identity(sys,dev):
    vendor,device=txt(dev/'vendor'),txt(dev/'device')
    vendor=vendor if re.fullmatch(r'0x[0-9a-f]{4}',vendor) else ''
    device=device if re.fullmatch(r'0x[0-9a-f]{4}',device) else ''
    return vendor,device,driver_of(sys,dev)

def gpu_display(sys,dev):
    vendor,device,driver=pci_identity(sys,dev)
    kind=VENDORS.get(vendor,driver or vendor or 'DRM')
    pci=f' {vendor[2:]}:{device[2:]}' if vendor and device else ''
    return f'GPU [{device_id(sys,dev)}] {kind}{pci}'

def memory_usage(root=Path('/')):
    fields=dict(re.findall(r'^(MemTotal|MemAvailable):\s*([0-9]{1,18}) kB$',txt(root/'proc/meminfo'),re.M))
    total=int(fields.get('MemTotal',0))
    available=int(fields.get('MemAvailable',-1))
    out={}
    if total>0:
        put(out,'RAM usable GiB',total/1048576)
        if 0<=available<=total:
            put(out,'RAM available GiB',available/1048576)
            put(out,'RAM used GiB',(total-available)/1048576)
            put(out,'RAM used %',(total-available)*100/total)
    return out

def memory_inventory(root):
    # udev publishes selected firmware data without requiring direct DMI access.
    modules={}
    count=None
    for line in txt(root/'run/udev/data/+dmi:id').splitlines():
        if match:=re.fullmatch(r'E:MEMORY_ARRAY_NUM_DEVICES=([0-9]{1,4})',line):
            count=int(match[1])
        match=re.fullmatch(r'E:MEMORY_DEVICE_(\d{1,4})_(PRESENT|SIZE|BANK_LOCATOR|LOCATOR|TYPE|MANUFACTURER|CONFIGURED_SPEED_MTS)=(.*)',line)
        if match:
            modules.setdefault(int(match[1]),{})[match[2]]=match[3].strip()
    lines=[]
    total=0
    complete=count is not None and set(modules)==set(range(count))
    for index,m in sorted(modules.items()):
        if m.get('PRESENT')=='0':
            continue
        size=m.get('SIZE','')
        if not re.fullmatch(r'[0-9]{1,16}',size) or not int(size):
            complete=False
            continue
        size=int(size)
        total+=size
        details=[m.get('BANK_LOCATOR'),m.get('LOCATOR'),f'{size/2**30:g} GiB',m.get('MANUFACTURER'),m.get('TYPE')]
        speed=m.get('CONFIGURED_SPEED_MTS','')
        if speed.isdecimal() and speed!='0':
            details.append(f'{speed} MT/s configured')
        lines.append(' · '.join(x for x in details if x and x!='Unknown'))
    summary=f'{total/2**30:g} GiB ({len(lines)} of {count} slots populated)' if complete and total else 'Not reported'
    return ['Installed RAM: '+summary,*lines]

def hardware_report(root=Path('/')):
    """Current kernel inventory, not a claim that unexposed devices are absent."""
    root=Path(root);sys=root/'sys'
    dmi=sys/'class/dmi/id';proc=root/'proc'
    board=' · '.join(dict.fromkeys(x for k in ('board_vendor','board_name','board_version') if (x:=txt(dmi/k))))
    info=txt(proc/'cpuinfo')
    cpus=list(dict.fromkeys(m.strip() for m in re.findall(r'^model name\s*:\s*(.+)$',info,re.M)))
    ram=memory_usage(root)
    lines=['Devices reported by Linux • read-only • no serial numbers collected',
           'Not reported means the app cannot verify it, not that the part is missing.',
           '','CPU: '+(' · '.join(cpus) or 'Model not reported'),
           'Board: '+(board or 'Not reported'),
           '', 'SYSTEM MEMORY',*memory_inventory(root)]
    lines.append('Usable RAM: '+(f"{ram['RAM usable GiB']:.2f} GiB" if 'RAM usable GiB' in ram else 'Not reported'))
    if 'RAM used %' in ram:
        lines.append(f"Used: {ram['RAM used GiB']:.2f} GiB ({ram['RAM used %']:.1f}%) · Available: {ram['RAM available GiB']:.2f} GiB")
    drm=set(drm_devices(root));gpus=gpu_devices(root,drm)
    lines+=['','GRAPHICS (PCI / DRM)']
    if not gpus:lines.append('No graphics devices reported through PCI or DRM.')
    from resources import inventory as adapter_names
    names=adapter_names(root)
    for dev in gpus:
        v,d,driver=pci_identity(sys,dev)
        status=txt(dev/'power/runtime_status') or 'not reported'
        pair=f'{v[2:]}:{d[2:]}' if v and d else 'not reported'
        lines.append(f"{gpu_display(sys,dev)} · {names.get(device_id(sys,dev),'')} · PCI ID: {pair} · driver: {driver or 'not reported'} · DRM: {'yes' if dev in drm else 'not exposed'} · runtime: {status}")
    lines+=['','STORAGE (kernel block devices, including virtual devices)']
    for entry,node in block_devices(root):
        model=txt(node/'device/model') or txt(node/'model')
        lines.append(entry.name+' · '+(model or 'Model not reported'))
    if lines[-1].startswith('STORAGE ('):lines.append('No whole block devices exposed.')
    lines+=['','SENSOR DEVICES (hwmon)']
    hw=hwmon_sources(root,gpus)
    if not hw:lines.append('No hwmon sensor devices exposed.')
    for h in hw:
        inputs=[p.name.removesuffix('_input') for p in sorted(h.node.glob('*_input'))
                if re.fullmatch(r'(?:temp|fan|power)\d+_input',p.name)]
        lines.append(f'{h.chip} [{h.tag}] · '+(', '.join(inputs) if inputs else 'No supported input attributes'))
    lines.append('A listed input is not proof of a readable value or of fan control. Missing values are not zero.')
    return '\n'.join(lines)

class Sensors:
    def __init__(self, root=Path('/'),period=PERIOD):
        self.mapping={}
        self.channels={}
        self.period=period
        self.root = Path(root)
        self.proc = self.root / 'proc'
        self.hw = self.root / 'sys/class/hwmon'
        self.powercap = self.root / 'sys/class/powercap'
        self.cpu_last = None
        self.logical = {}
        self.disk_last = None
        self.energy_last = {}
        from wifi_telemetry import WifiSensors
        self.wifi = WifiSensors(self.root, period=period)

    def sample(self, mono=None):
        mono = time.monotonic() if mono is None else mono
        out = {}
        self.system(out, mono)
        self.hardware(out)
        self.power(out, mono)
        out.update(self.wifi.sample(mono))
        return out

    def system(self, out, mono):
        block={entry.name:node for entry,node in block_devices(self.root)}
        fields = txt(self.proc / 'stat').splitlines()
        if fields and fields[0].startswith('cpu '):
            try:
                nums = list(map(int, fields[0].split()[1:9]))
                point = (sum(nums), nums[3]+nums[4])
                if self.cpu_last and 0 < mono-self.cpu_last[0] <= self.period*2:
                    elapsed, idle = (point[i]-self.cpu_last[1][i] for i in range(2))
                    if elapsed > 0 and 0 <= idle <= elapsed:
                        put(out, 'CPU usage %', (elapsed-idle)*100/elapsed)
                self.cpu_last = mono,point
            except (ValueError, IndexError):
                pass
        current={}
        for line in fields[1:]:
            if not re.match(r'^cpu[0-9]+\s',line):continue
            key,*counters=line.split()
            try:
                values=list(map(int,counters[:8]))
                total,idle=sum(values),values[3]+values[4]
            except (IndexError,ValueError):continue
            current[key]=(mono,total,idle)
            if key in self.logical:
                stamp,last,wait=self.logical[key]
                dt=total-last
                if 0<mono-stamp<=self.period*2 and dt>0 and 0<=idle-wait<=dt:
                    put(out,f'CPU {key[3:]} load %',100*(1-(idle-wait)/dt))
        self.logical=current
        memory=memory_usage(self.root)
        if 'RAM used %' in memory:
            out.update(memory)
        mem=dict(re.findall(r'^(SwapTotal|SwapFree|Cached|Buffers|MemFree):\s*([0-9]+) kB',txt(self.proc/'meminfo'),re.M))
        for key,name in [('MemFree','RAM free'),('Cached','RAM cached'),('Buffers','RAM buffers'),('SwapTotal','Swap total')]:
            if key in mem:put(out,name+' GiB',int(mem[key])/1048576)
        if 'SwapFree' in mem and 'SwapTotal' in mem:
            total,free=int(mem['SwapTotal']),int(mem['SwapFree'])
            if 0<=free<=total:
                put(out,'Swap used GiB',(total-free)/1048576)
                if total:put(out,'Swap used %',100*(total-free)/total)
        rates=[]
        for p in (self.root/'sys/devices/system/cpu/cpufreq').glob('policy*/scaling_cur_freq'):
            v=num(p,1000)
            if not v or v<0:continue
            rates.append(v)
            ids=txt(p.parent/'related_cpus').split()
            if len(ids)==1 and ids[0].isdecimal():label='CPU '+ids[0]
            else:label='CPU '+p.parent.name
            put(out,label+' MHz',v)
        if rates:put(out,'CPU policy mean MHz',sum(rates)/len(rates))
        for entry in (self.root/'sys/class/power_supply').glob('*'):
            if txt(entry/'type')=='Battery':
                charge=num(entry/'capacity')
                if charge is not None and 0<=charge<=100:put(out,f'Battery [{entry.name}] charge %',charge)
        disks = {}
        for line in txt(self.proc / 'diskstats').splitlines():
            b = line.split()
            if len(b)<10 or (b[2] not in block and not re.fullmatch(r'(nvme\d+n\d+|sd[a-z]+|vd[a-z]+|mmcblk\d+)', b[2])):
                continue
            try:
                node=block.get(b[2]); label=b[2]
                if node is not None:label+=f' [{device_id(self.root/"sys",node)}]'
                disks[label] = int(b[5]),int(b[9]),int(b[12]) if len(b)>12 and b[12].isdigit() else None
            except ValueError:
                continue
        if self.disk_last:
            old_t, old = self.disk_last
            dt = mono-old_t
            # No smearing over sleep, pause or device resets.
            if 0 < dt <= self.period*2:
                for disk, pair in disks.items():
                    if disk in old:
                        if pair[2] is not None and old[disk][2] is not None:
                            busy=(pair[2]-old[disk][2])/(10*dt)
                            if 0<=busy<=100:put(out,f'{disk} busy %',busy)
                        for i, direction in enumerate(('read','write')):
                            delta = pair[i]-old[disk][i]
                            if delta >= 0:
                                put(out, f'{disk} {direction} MiB/s', delta/2048/dt)
        self.disk_last = mono, disks

    def temperatures(self):
        """Read temperature channels only, with the same keys as recorded telemetry."""
        out={}
        self.hardware(out,temperatures_only=True)
        return out

    def hardware(self, out, *, temperatures_only=False):
        sys=self.root/'sys'
        graphics=list(gpu_devices(self.root))
        sleeping=set()
        for gpu in graphics:
            if txt(gpu/'power/runtime_status') in ('suspended','suspending'):
                sleeping.add(gpu)
                continue
            if temperatures_only:continue
            prefix=gpu_display(sys,gpu)
            busy=num(gpu/'gpu_busy_percent')
            if busy is not None and 0<=busy<=100:put(out,f'{prefix} usage %',busy)
            vram=num(gpu/'mem_info_vram_used',1024**3)
            if vram is not None and vram>=0:put(out,f'{prefix} VRAM used GiB',vram)
            total=num(gpu/'mem_info_vram_total',1024**3)
            if total is not None and total>0:
                put(out,f'{prefix} VRAM total GiB',total)
                if vram is not None and 0<=vram<=total:
                    put(out,f'{prefix} VRAM used %',vram*100/total)
        if not temperatures_only:
            from graphics_probe import additional
            additional(self.root,graphics,sleeping,out)
        from hardware_profiles import assigned
        roles=assigned(self.mapping.get('roles',{}))
        self.channels={}
        case_channel=None
        full_mode=False
        for h in hwmon_sources(self.root,graphics):
            gpu=next((p for p in graphics if h.device==p or p in h.node.parents),None)
            if gpu in sleeping:continue
            # Prefer a real driver/device address plus channel to a probe number or label alone.
            base=f'{h.chip} [{h.tag}]'
            if gpu:prefix=f'{gpu_display(sys,gpu)} {base}'
            elif h.chip in CPU_CHIPS:prefix=f'CPU {base}'
            elif h.chip in ('nvme','drivetemp'):prefix=base
            elif h.chip in ('spd5118','jc42'):prefix=f'RAM {base}'
            else:prefix=base
            if gpu and not temperatures_only:
                for p in h.node.glob('freq*_input'):
                    label=txt(h.node/(p.name[:-6]+'_label')) or p.name[:-6]
                    label={'sclk':'core','mclk':'memory'}.get(label,label)
                    v=num(p,1e6)
                    if v is not None and v>=0:put(out,f'{prefix} {label} MHz',v)
            channel_paths=(set(h.node.glob('temp*_input')) if temperatures_only else
                           set(h.node.glob('*_input')) | set(h.node.glob('power*_average')))
            channels={p.name.rsplit('_',1)[0] for p in channel_paths
                      if re.fullmatch(r'(?:temp|fan|power)\d+_input|power\d+_average',p.name)}
            if not temperatures_only:
                channels.update('fan'+p.name[3:] for p in h.node.glob('pwm*') if re.fullmatch(r'pwm[0-9]+',p.name))
            for channel in sorted(channels):
                if num(h.node/f'{channel}_fault')==1:continue
                label=txt(h.node/f'{channel}_label')
                what=f'{prefix} {channel}'+(f' ({label})' if label else '')
                if channel.startswith('temp'):
                    value=num(h.node/f'{channel}_input',1000)
                    if value is not None and value>=-273.15:
                        put(out,what+(' drive °C' if h.chip in ('nvme','drivetemp') else ' °C'),value)
                elif channel.startswith('fan'):
                    value=num(h.node/f'{channel}_input')
                    if value is not None and value>=0:put(out,what+' RPM',value)
                    from fan_pwm import CASE,auto_key
                    self.channels[what]=channel
                    pwm='pwm'+channel[3:]
                    raw=num(h.node/pwm)
                    if raw is not None and 0<=raw<=255 and raw.is_integer():
                        key=roles.get(what,f'{prefix} {channel} PWM %')
                        it8696=h.chip.split('_',1)[0]=='it8696'
                        mode=num(h.node/(pwm+'_enable')) if it8696 or key==CASE else None
                        if it8696:
                            # This chip shares the manual duty register with
                            # auto_start. Firmware does not expose live duty.
                            if mode==2 and raw==num(h.node/(pwm+'_auto_start')):
                                key=auto_key(key)
                            elif mode!=1 and not (mode==0 and raw==255):
                                continue
                        put(out,key,raw*100/255)
                        if key==CASE:
                            full_mode=it8696 and mode==0 and raw==255
                            if mode==1 or full_mode:case_channel=channel
                elif channel.startswith('power'):
                    value=num(h.node/f'{channel}_average',1e6)
                    kind='average'
                    if value is None:
                        value=num(h.node/f'{channel}_input',1e6);kind='input'
                    if value is not None and value>=0:put(out,what+f' {kind} W',value)

        if case_channel and self.root==Path('/'):
            from fan_pwm import add_demand
            add_demand(out,self.mapping,channel=case_channel,full_mode=full_mode)

    def power(self, out, mono):
        """Average package watts from cumulative microjoules, once per socket."""
        def counter(path):
            raw=txt(path)
            if re.fullmatch(r'[0-9]{1,20}',raw) and int(raw)<2**64:
                return int(raw)

        previous=self.energy_last
        self.energy_last={}
        packages={}
        # Prefer readable powercap counters. Aliases and secondary RAPL
        # interfaces can expose the same package more than once.
        for node in sorted(self.powercap.glob('*rapl:*')):
            canonical=target(self.root/'sys',node)
            if canonical is None:continue
            name=txt(canonical/'name')
            if not name.startswith('package'):continue
            energy=counter(canonical/'energy_uj')
            if energy is None:continue
            key=f'CPU {name} [{device_id(self.root/"sys",canonical)}] average W'
            packages.setdefault(name,(canonical/'energy_uj',energy,key))

        # zenergy already accumulates wraps. Only Esocket counters represent a
        # whole package. Never add individual Ecore readings to the total.
        for hw in hwmon_sources(self.root,()):
            if hw.chip!='zenergy':continue
            for label in sorted(hw.node.glob('energy[0-9]*_label')):
                match=re.fullmatch(r'Esocket([0-9]{1,6})',txt(label))
                if not match:continue
                name='package-'+str(int(match[1]))
                if name in packages:continue
                path=label.with_name(label.name.removesuffix('_label')+'_input')
                energy=counter(path)
                if energy is not None:
                    packages[name]=path,energy,f'CPU {name} [zenergy] average W'

        for name,(path,energy,key) in packages.items():
            # Switching drivers, re-enumeration and missed reads require a
            # new baseline. Counters from distinct sources have different zeros.
            self.energy_last[name,path]=mono,energy
            old=previous.get((name,path))
            if old is None or not 0<mono-old[0]<=self.period*2:continue
            delta=energy-old[1]
            if delta<0:
                if path.name!='energy_uj':continue
                limit=counter(path.parent/'max_energy_range_uj')
                if not limit or not energy<limit/2<=old[1]<=limit:continue
                delta+=limit
            put(out,key,delta/1e6/(mono-old[0]))


def connect(path):
    db = sqlite3.connect(path, timeout=3)
    db.execute('PRAGMA busy_timeout=3000')
    return db

DAY = 86400
PREFERENCES = {'retention_days': 0, 'cpu_reference': 40, 'spike_sensitivity': 2, 'default_minutes': 15}
PREF_CHOICES = {'spike_sensitivity': (0,1,2,3), 'default_minutes':(5,15,60,360,1440,10080)}

def preferences(db):
    out=PREFERENCES.copy()
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='preferences'").fetchone():
        return out
    for key,val in db.execute('SELECT key,value FROM preferences'):
        if key=='retention_days' and type(val) is int and 0<=val<=365:out[key]=val
        elif key=='cpu_reference' and type(val) is int and 0<=val<=110:out[key]=val
        elif key in PREF_CHOICES and val in PREF_CHOICES[key]:out[key]=val
    return out

def set_preferences(db,values):
    db.executemany('INSERT OR REPLACE INTO preferences(key,value) VALUES(?,?)',
                   [(k,v) for k,v in values.items() if k in PREFERENCES])

MIB=1024*1024
MIN_LIMIT=16
MAX_LIMIT=1024*1024
DEFAULT_LIMIT=3072

def size_limit(db):
    row=db.execute("SELECT value FROM preferences WHERE key='limit_mib'").fetchone()
    if row is None:return DEFAULT_LIMIT
    return row[0] if row and type(row[0]) is int and MIN_LIMIT<=row[0]<=MAX_LIMIT else 0

def set_size_limit(db,mib):
    if type(mib) is not int or (mib and not MIN_LIMIT<=mib<=MAX_LIMIT):
        raise ValueError('Unsupported database size limit')
    db.execute("INSERT OR REPLACE INTO preferences VALUES('limit_mib',?)",(mib,))

def database_usage(db):
    """Return active bytes and logical file bytes. Reusable pages do not count twice."""
    page=db.execute('PRAGMA page_size').fetchone()[0]
    count=db.execute('PRAGMA page_count').fetchone()[0]
    free=db.execute('PRAGMA freelist_count').fetchone()[0]
    return (count-free)*page,count*page

def background_filter(db):
    tables={n for n, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    guards=[]
    params=[]
    if 'game_pins' in tables:
        guards.append('NOT EXISTS (SELECT 1 FROM game_pins WHERE samples.ts BETWEEN first AND last)')
        if 'process_context' in tables:
            # A network interval covering a peak can be owned by the sensor
            # sample just outside the game's display range. Use indexed edge
            # scans, independent of the number of background samples.
            from app_traffic import MAX_INTERVAL,MAX_SCAN_DELAY
            guards.append('''samples.ts NOT IN (
                SELECT p.stamp FROM game_pins g CROSS JOIN process_context p
                WHERE p.stamp>=g.start-? AND p.stamp<g.start
                UNION ALL
                SELECT p.stamp FROM game_pins g CROSS JOIN process_context p
                WHERE p.stamp>=g.stop AND p.stamp<=g.stop+?
                  AND CASE WHEN json_valid(p.data) THEN json_extract(p.data,'$.since')<g.stop END
            )''')
            params.extend([MAX_SCAN_DELAY,MAX_INTERVAL+.01])
    if 'captures' in tables:
        guards.append("""NOT EXISTS (SELECT 1 FROM captures WHERE start <= samples.ts
                       AND (end IS NULL OR end >= samples.ts))""")
    if 'benchmark_runs' in tables:
        guards.append("""NOT EXISTS (SELECT 1 FROM benchmark_runs
                       WHERE started <= samples.ts + ?
                       AND (ended IS NULL OR ended >= samples.ts - ?))""")
        params.extend([PERIOD*2, PERIOD*2])
    return ' AND '.join(guards) or '1',params

def trim_size(db,latest=None):
    """Remove oldest eligible samples in small batches. Never delete protected sessions."""
    limit=size_limit(db)*MIB
    if not limit:return 0
    used,_=database_usage(db)
    if used<=limit:return 0
    guard,params=background_filter(db)
    if latest is None:latest=db.execute("SELECT MAX(ts) FROM samples").fetchone()[0]
    if latest is not None:
        # When protected data fills the budget, retain the newest live observation.
        guard+=' AND ts<>?'
        params.append(latest)
    page=db.execute('PRAGMA page_size').fetchone()[0]
    # Leave a small margin so the recorder needn't reclaim a page on every write.
    goal=limit-min(limit//100,512*1024)
    removed=0
    query=f"""DELETE FROM samples WHERE rowid IN (
        SELECT rowid FROM samples WHERE {guard} ORDER BY ts LIMIT ?)"""
    while used>goal:
        batch=min(512,max(1,(used-goal)//page))
        count=db.execute(query,(*params,batch)).rowcount
        removed+=count
        if count<batch:break
        used,_=database_usage(db)
    return removed

def prune(db,now=None,*,clear=False):
    days=preferences(db)['retention_days']
    removed=0
    if days or clear:
        guard,params=background_filter(db)
        if not clear:
            guard+=' AND ts < ?'
            params.append((time.time() if now is None else now)-days*DAY)
        removed=db.execute('DELETE FROM samples WHERE '+guard,params).rowcount
    return removed if clear else removed+trim_size(db)

def prepare(path):
    with connect(path) as db:
        if not db.execute('PRAGMA page_count').fetchone()[0]:
            db.execute('PRAGMA auto_vacuum=FULL')
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('CREATE TABLE IF NOT EXISTS samples(ts REAL PRIMARY KEY, payload TEXT NOT NULL)')
        sample_codec.install(db)
        db.execute('CREATE TABLE IF NOT EXISTS preferences(key TEXT PRIMARY KEY,value INTEGER NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS cadence(ts REAL PRIMARY KEY,seconds INTEGER NOT NULL)')
        import auto_frames
        auto_frames.install(db)
        import game_protection
        game_protection.install(db)
        from process_context import install
        install(db)
        # Never trim an existing oversized database just because the default changed.
        initial_limit = 0 if database_usage(db)[0] > DEFAULT_LIMIT*MIB else DEFAULT_LIMIT
        db.execute("INSERT OR IGNORE INTO preferences VALUES('limit_mib',?)", (initial_limit,))
        prune(db)

def record(db, stamp, data,period=PERIOD):
    # Sparse markers keep 20-second history readable without changing sample payloads.
    if period_at(db,stamp)!=period:
        db.execute('INSERT OR REPLACE INTO cadence VALUES(?,?)',(stamp,period))
    db.execute('INSERT INTO samples VALUES (?,?) ON CONFLICT(ts) DO UPDATE SET payload=excluded.payload',(stamp,sample_codec.encode(db,stamp,data)))

def iter_history(db,begin,end):
    changes=iter(db.execute('SELECT ts,seconds FROM cadence WHERE ts>? AND ts<=? ORDER BY ts',(begin,end)))
    change=next(changes,None)
    period=period_at(db,begin)
    names={}
    for ts,payload in db.execute('SELECT ts,payload FROM samples WHERE ts BETWEEN ? AND ? ORDER BY ts',(begin,end)):
        while change and ts>=change[0]:
            period=change[1]
            change=next(changes,None)
        data=Sample((names.setdefault(k,k),v) for k,v in sample_codec.decode(db,payload).items())
        data.period=period
        yield ts,data

def history(db,begin,end):
    return list(iter_history(db,begin,end))
