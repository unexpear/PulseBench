# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only Linux adapter inventory and optional account-scoped resource counters."""
import os,json,re,subprocess,time
from pathlib import Path
from functools import lru_cache
from collections import Counter
from telemetry import pci_identity,txt,device_id,gpu_devices,PCI

def host(*args):
    # Child utilities must use their distribution libraries in frozen builds.
    env={k:os.environ[k] for k in ('HOME','XDG_RUNTIME_DIR','DBUS_SESSION_BUS_ADDRESS') if k in os.environ}
    env.update(PATH='/usr/bin:/bin',LC_ALL='C')
    try:
        result=subprocess.run(args,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                              env=env,timeout=1.5,check=True)
        return result.stdout[:262144].decode(errors='replace').strip()
    except (OSError,subprocess.SubprocessError):return ''

@lru_cache(maxsize=1)
def amd_ids():
    result={}
    for line in txt(Path('/usr/share/libdrm/amdgpu.ids')).splitlines():
        fields=[s.strip() for s in line.split(',',2)]
        if len(fields)==3:result[tuple(s.lower() for s in fields[:2])]=fields[2]
    return result

def inventory(root=Path('/')):
    sys=root/'sys'
    result={}
    for dev in gpu_devices(root):
        vendor,chip,_=pci_identity(sys,dev)
        addr=device_id(sys,dev)
        rev=txt(dev/'revision').removeprefix('0x')
        model=txt(dev/'product_name')
        if not model and vendor=='0x1002':
            model=amd_ids().get((chip[2:],rev),'')
        if not model and root==Path('/') and PCI.fullmatch(addr):
            line=host('/usr/bin/lspci','-s',addr)
            model=line.partition(': ')[2].partition(' (rev')[0]
            labels=re.findall(r'\[([^]]+)\]',model)
            if labels:model=labels[-1]
        result[addr]=(model or (vendor+':'+chip))[:100]
    return result

@lru_cache(maxsize=1)
def models():return inventory()

def cardwire():
    raw=host('/usr/bin/cardwire','list','--json')
    try:data=json.loads(raw)
    except ValueError:return '',{}
    if not isinstance(data,dict):return '',{}
    devices={}
    for obj in data.values():
        if isinstance(obj,dict) and isinstance(obj.get('pci'),str) and PCI.fullmatch(obj['pci']):
            devices[obj['pci']]=obj
    mode=host('/usr/bin/cardwire','get').splitlines()
    return (mode[0] if mode else ''),devices

def network_units():
    """Per-unit IP counters only. Never attribute /proc/PID/net to one process."""
    output=host('/usr/bin/systemctl','--user','show','app-*.scope','app-*.service',
                '-p','IPAccounting,IPIngressBytes,IPEgressBytes,ControlGroup,InvocationID')
    units={}
    for chunk in output.split('\n\n'):
        data=dict(line.split('=',1) for line in chunk.splitlines() if '=' in line)
        if data.get('IPAccounting')!='yes':continue
        try:rx,tx=int(data['IPIngressBytes']),int(data['IPEgressBytes'])
        except (KeyError,ValueError):continue
        if max(rx,tx)>=2**64-1 or min(rx,tx)<0:continue
        if data.get('ControlGroup') and data.get('InvocationID'):
            units[data['ControlGroup']]=(data['InvocationID'],rx,tx)
    return units

def tcp_counters(parts):
    """Keep only socket identities, owner and byte counts in memory between samples."""
    from process_context import app_label
    output=host('/usr/bin/ss','-tHOniep','state','established')
    counters={}
    for row in output.splitlines():
        # Socket ownership can change or be shared. Skip ambiguous ownership.
        owners=set(re.findall(r'\bpid=(\d+),fd=',row))
        if len(owners)!=1:continue
        pid=int(owners.pop())
        proc=parts.get(pid)
        cookie=re.search(r'\bsk:([0-9a-f]+)\b',row)
        if not proc or not cookie:continue
        fields=dict(re.findall(r'\bbytes_(sent|received):(\d+)',row))
        if not fields:continue
        key=(pid,proc.start,cookie[1])
        counters[key]=(app_label(proc.name) or proc.name,int(fields.get('received',0)),int(fields.get('sent',0)))
    return counters

def tcp_rates(before,after,elapsed):
    totals=Counter()
    if not elapsed:return []
    for key,(name,rx,tx) in after.items():
        old=before.get(key)
        if not old or old[0]!=name or rx<old[1] or tx<old[2]:continue
        for direction,delta in (('RX',rx-old[1]),('TX',tx-old[2])):
            if delta:totals[name,direction]+=delta
    return [(name,direction,round(delta/1024/elapsed,3))
            for (name,direction),delta in totals.most_common(12)]

def drm_info(text):
    info=dict(line.split(':',1) for line in text.splitlines() if ':' in line)
    addr=info.get('drm-pdev','').strip()
    client=info.get('drm-client-id','').strip()
    if not PCI.fullmatch(addr) or not client.isdecimal():return {}
    out={}
    for engine in ('gfx','render','graphics','compute','compute0'):
        value=info.get('drm-engine-'+engine,'').split()
        if len(value)==2 and value[0].isdecimal() and value[1]=='ns':
            out[addr,client,engine]=int(value[0])
    return out

def drm_clients(folder,deadline):
    clients={}
    try:
        with os.scandir(folder/'fd') as entries:
            for i,f in enumerate(entries):
                if i>=2048 or time.monotonic()>deadline:return clients,False
                try:
                    if not os.readlink(f.path).startswith('/dev/dri/'):continue
                    clients.update(drm_info(txt(folder/'fdinfo'/f.name)))
                except OSError:continue
    except OSError:return clients,False
    return clients,True

class Resources:
    def __init__(self):
        self.clients={}
        self.net={}
        self.roles=None
        self.sockets={}
        from app_traffic import Traffic
        self.traffic=Traffic()

    def traffic_sample(self,parts,elapsed):
        result=self.traffic.sample(parts,elapsed)
        if result is not None:
            self.sockets={}
            return result
        return self.tcp(parts,elapsed)

    def tcp(self,parts,elapsed):
        current=tcp_counters(parts)
        rates=tcp_rates(self.sockets,current,elapsed)
        self.sockets=current
        return {'tcp_only':True,'network':rates,'tcp_seen':bool(current)}

    def collect(self,parts,elapsed,root=Path('/proc'),network=network_units):
        from process_context import app_label,parse_stat
        if self.roles is None and root==Path('/proc'):
            _,devices=cardwire()
            self.roles={addr:{k:d[k] for k in ('discrete','blocked','virtual_gpu') if k in d} for addr,d in devices.items()}
        enhanced=self.traffic.sample(parts,elapsed) if root==Path('/proc') else None
        net={} if enhanced else network()
        names={};rss=Counter();io=Counter();active=Counter();new={};seen=set()
        partial=False
        # Start with apps most likely to be rendering, then sample other processes.
        ordered=sorted(parts.items(),key=lambda x:(not x[1].name.lower().endswith('.exe'),-x[1].cpu))
        deadline=time.monotonic()+.15
        for pid,p in ordered:
            folder=root/str(pid)
            name=app_label(p.name) or p.name
            if p.rss:rss[name]+=p.rss
            if time.monotonic()>deadline:
                partial=True
                continue
            group=txt(folder/'cgroup').partition('0::')[2].splitlines() if net else []
            if group and group[0] in net:names.setdefault(group[0],name)
            clients,ok=drm_clients(folder,deadline)
            if not ok:partial=True
            if not clients:continue
            stat=parse_stat(txt(folder/'stat'))
            if not stat or stat[1].start!=p.start:continue
            for key,value in clients.items():
                if key in seen:continue
                seen.add(key)
                new[key]=(pid,p.start,value)
                old=self.clients.get(key)
                if elapsed and old and old[:2]==(pid,p.start) and value>old[2]:
                    active[name,key[0],key[2]]+=value-old[2]
        for group,name in names.items():
            old=self.net.get(group)
            ident,rx,tx=net[group]
            if elapsed and old and old[0]==ident and rx>=old[1] and tx>=old[2]:
                io[name,'RX']+=rx-old[1]
                io[name,'TX']+=tx-old[2]
        self.clients,self.net=new,net
        fallback=enhanced or (self.tcp(parts,elapsed) if not net and root==Path('/proc') else {})
        if not fallback.get('tcp_only'):self.sockets={}
        return {'memory':[(n,round(v*os.sysconf('SC_PAGE_SIZE')/1048576,1)) for n,v in rss.most_common(8)],
                'graphics':[(n,addr,engine,round(v/1e6,2)) for (n,addr,engine),v in active.most_common(16)],
                'network':[(n,d,round(v/1024/elapsed,2)) for (n,d),v in io.most_common(12)],
                'adapters':self.roles if active else {},'ip_accounting':bool(net),'drm_seen':bool(seen),'limited':partial,**fallback}

def describe_activity(records,devices,names):
    lines=[]
    discrete=any(d.get('discrete') and not d.get('blocked') for d in devices.values())
    for name,addr,engine,ms in records:
        note=''
        gpu=devices.get(addr,{})
        if discrete and gpu.get('discrete') is False and not gpu.get('virtual_gpu'):
            note=' · Integrated GPU active — check your intended GPU'
        lines.append(f'{name} · {names.get(addr,addr)} · {engine} {ms:g} ms'+note)
    return lines

def run_graphics(db,start,end):
    """Observed engine time by app and GPU within a benchmark, honoring privacy deletion."""
    totals=Counter()
    for raw, in db.execute('SELECT data FROM process_context WHERE stamp BETWEEN ? AND ?',(start,end)):
        data=json.loads(raw)
        if data.get('since') is None or data['since']<start:continue
        for app,addr,engine,ms in data.get('graphics',[]):totals[app,addr,engine]+=ms
    return [(*key,round(ms,2)) for key,ms in totals.most_common(8)]
