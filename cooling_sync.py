# SPDX-License-Identifier: GPL-3.0-or-later
import temp_units as tu
"""Local reads, one-shot creation of unassigned graphs and separately confirmed assignments."""
import http.client
import json
import math
import re
from datetime import datetime

HOST='127.0.0.1'
def discover_port():
    # Only the port can change. Hosts and credentials never come from config.
    import tomllib
    from fan_pwm import config_paths
    for path in config_paths():
        try:
            if path.stat().st_size>LIMIT_BYTES:continue
            port=tomllib.loads(path.read_text()).get('settings',{}).get('port',11987)
            if type(port) is int and 1024<=port<=65535:return port
        except (OSError,ValueError,AttributeError):continue
    return 11987

LIMIT_BYTES=1024*1024
PORT=discover_port()
LOCAL_URL=f'http://{HOST}:{PORT}/'
MONITOR=0
MANUAL=1
LIMIT=LIMIT_BYTES

def load_policy(db):
    row=db.execute("SELECT value FROM preferences WHERE key='fan_integration'").fetchone()
    return MANUAL if row and row[0]==MANUAL else MONITOR

def save_policy(db,mode):
    if type(mode) is not int or mode not in (MONITOR,MANUAL):raise ValueError('Unknown cooling setting.')
    with db:
        db.execute("INSERT OR REPLACE INTO preferences(key,value) VALUES('fan_integration',?)",(mode,))

def local_read(path,token=''):
    if not (path in ('/devices','/profiles','/handshake','/custom-sensors') or re.fullmatch(r'/devices/[a-zA-Z0-9_-]{1,128}/settings',path)):
        raise ValueError('Unsupported read-only request.')
    if token and not re.fullmatch(r'cc_[a-zA-Z0-9-]{16,100}',token):
        raise ValueError('Use a CoolerControl read-only access token, not a password.')
    headers={'Accept':'application/json'}
    if token:headers['Authorization']='Bearer '+token
    conn=http.client.HTTPConnection(HOST,PORT,timeout=3)
    try:
        conn.request('GET',path,headers=headers)
        response=conn.getresponse()
        if response.status in (401,403):
            raise ValueError('CoolerControl requires access. Paste a read-only token here or open its own controls.')
        if response.status!=200:
            raise ValueError(f'CoolerControl returned HTTP {response.status}. No changes were made.')
        raw=response.read(LIMIT+1)
        if len(raw)>LIMIT:raise ValueError('The CoolerControl response is too large.')
    except (OSError,http.client.HTTPException) as exc:
        raise ValueError('No compatible CoolerControl API answered on this PC. BIOS or your existing controller is unchanged.') from exc
    finally:conn.close()
    try:data=json.loads(raw)
    except (ValueError,UnicodeError):raise ValueError('The local endpoint did not return a CoolerControl JSON response.') from None
    if not isinstance(data,dict):raise ValueError('Unsupported CoolerControl response.')
    return data

def items(data,key):
    a=data.get(key)
    if not isinstance(a,list):raise ValueError('Unsupported CoolerControl '+key+' response.')
    return [o for o in a if isinstance(o,dict)]

def clean(value,fallback=''):
    return ' '.join(value.split())[:150] if isinstance(value,str) and value.strip() else fallback

def list_hwmon(token='',read=local_read):
    out=[]
    for d in items(read('/devices',token),'devices'):
        uid=d.get('uid'); info=d.get('info')
        kind=d.get('type')
        if kind not in ('Hwmon','GPU','CPU','Liquidctl','ServicePlugin') or not isinstance(uid,str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,128}',uid):continue
        if not isinstance(info,dict) or not isinstance(info.get('channels'),dict):continue
        # Limit display to speed channels and never infer one is a case fan.
        channels={k:dict(v['speed_options'],label=clean(v.get('label'),clean(k))) for k,v in info['channels'].items()
                  if isinstance(k,str) and isinstance(v,dict) and isinstance(v.get('speed_options'),dict)}
        if channels:
            from faninspect import classify
            for channel,opts in channels.items():
                opts['role']=classify(kind,opts['label']+' '+channel)
            out.append((uid,kind+' · '+clean(d.get('name'),'Cooling device'),channels))
    return out

def points_text(value):
    if not isinstance(value,list) or not 2<=len(value)<=64:return ''
    points=[]
    for item in value:
        if not isinstance(item,list) or len(item)!=2:return ''
        t,d=item
        if type(t) not in (int,float) or not 0<=t<=150 or not math.isfinite(t):return ''
        if type(d) is not int or not 0<=d<=100:return ''
        points.append(f'{tu.absolute(t):g} {tu.symbol()} → {d}%')
    return ', '.join(points)

def describe(device,token='',read=local_read):
    uid,name,channels=device
    settings=items(read('/devices/'+uid+'/settings',token),'settings')
    # Read profile data only if the device has an assigned profile.
    # Querying /profiles never creates or changes one.
    profiles=items(read('/profiles',token),'profiles') if any(isinstance(s.get('profile_uid'),str) for s in settings) else []
    by_id={r['uid']:r for r in profiles if isinstance(r.get('uid'),str)}
    display=[name+' · '+datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S %Z'),
             'CoolerControl configuration snapshot. This is not independent proof of RPM response.','']
    for channel,options in channels.items():
        display.append(options.get('role','Unclassified')+' · '+options['label']+(' · controller reports manual speed support' if options.get('fixed_enabled') is True else ' · monitoring only or control unavailable'))
        applied=[s for s in settings if s.get('channel_name')==channel and any(k in s for k in ('profile_uid','speed_fixed','reset_to_default'))]
        if len(applied)!=1:
            display.append('  No single CoolerControl fan setting reported. BIOS or another controller may own this fan.')
        else:
            s=applied[0]
            if s.get('reset_to_default') is True:
                display.append('  Hardware default requested. Firmware curve points are not available here.')
            elif type(s.get('speed_fixed')) is int and 0<=s['speed_fixed']<=100:
                display.append(f"  Configured fixed speed: {s['speed_fixed']}%")
            else:
                ident=s.get('profile_uid')
                p=by_id.get(ident,{}) if isinstance(ident,str) else {}
                kind=clean(p.get('p_type'))
                if kind=='Default':
                    display.append('  Hardware default profile. Firmware curve points are not available here.')
                elif kind=='Graph':
                    display.append('  Assigned graph: '+clean(p.get('name'),'unnamed'))
                    display.append('  '+(points_text(p.get('speed_profile')) or 'Curve points unavailable.'))
                    src=p.get('temp_source')
                    if isinstance(src,dict):display.append('  Temperature source: '+clean(src.get('temp_name'),'not reported'))
                elif kind:
                    display.append('  Assigned profile: '+clean(p.get('name'),'unnamed')+' ('+kind+'). Open CoolerControl for details.')
                else:display.append('  Assigned profile details unavailable.')
        display.append('')
    return '\n'.join(display).rstrip()

def graph_profiles(token='',read=local_read):
    result=[]
    for p in items(read('/profiles',token),'profiles'):
        uid=p.get('uid')
        if p.get('p_type')!='Graph' or not isinstance(uid,str) or not uid or not points_text(p.get('speed_profile')):
            continue
        result.append(p)
    return result

def profile_source(profile):
    source=profile.get('temp_source')
    return clean(source.get('temp_name')) if isinstance(source,dict) else ''

def validate_assignment(device,channel,profile):
    uid,name,channels=device
    if not all(isinstance(x,str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,128}',x) for x in (uid,channel)):
        raise ValueError('Unsupported device or channel identifier.')
    opts=channels.get(channel,{})
    if opts.get('fixed_enabled') is not True:
        raise ValueError('This channel is monitoring only.')
    if opts.get('role')=='Pump':
        raise ValueError('Manage pump settings directly in CoolerControl.')
    if profile.get('p_type')!='Graph' or not profile_source(profile) or not profile.get('temp_source',{}).get('device_uid'):
        raise ValueError('A graph with a reported temperature source is required.')
    points=profile.get('speed_profile')
    low,high=opts.get('min_duty'),opts.get('max_duty')
    if (not points_text(points) or type(low)!=int or type(high)!=int or
        not 0<=low<=high<=100 or any(not max(low,1)<=d<=high for _,d in points)
        or any(t>=u or d>e for (t,d),(u,e) in zip(points,points[1:]))):
        raise ValueError('Check the curve in CoolerControl. Require rising temperatures, nondecreasing duty, no fan stop and reported channel limits.')

def assign_profile(device,channel,profile,token,*,confirmed=False,read=local_read):
    """No arbitrary commands. Recheck the selected controller and graph before one PUT."""
    if confirmed is not True or not re.fullmatch(r'cc_[a-zA-Z0-9-]{16,100}',token):
        raise ValueError('One-time confirmation and a CoolerControl control token are required.')
    validate_assignment(device,channel,profile)
    uid=device[0]
    handshake=read('/handshake',token)
    if handshake.get('shake') is not True or handshake.get('safe_mode') is not False:
        raise ValueError('CoolerControl did not confirm normal operation.')
    devices=[d for d in list_hwmon(token,read) if d[0]==uid]
    graphs=[g for g in graph_profiles(token,read) if g['uid']==profile.get('uid')]
    if devices!=[device] or graphs!=[profile]:
        raise ValueError('Device or profile changed. Refresh before trying again.')
    conn=http.client.HTTPConnection(HOST,PORT,timeout=3)
    try:
        conn.request('PUT',f'/devices/{uid}/settings/{channel}/profile',
                     body=json.dumps({'profile_uid':profile['uid']}),
                     headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
        response=conn.getresponse()
        if response.status not in (200,204):
            raise ValueError(f'CoolerControl returned HTTP {response.status}. Check the channel in CoolerControl.')
    except (OSError,http.client.HTTPException):
        raise ValueError('Assignment status unknown. Check CoolerControl before retrying.') from None
    finally:conn.close()
    try:
        current=items(read('/devices/'+uid+'/settings',token),'settings')
    except ValueError:
        current=[]
    if not any(s.get('channel_name')==channel and s.get('profile_uid')==profile['uid'] for s in current):
        return 'Assignment sent but unverified. Check CoolerControl before retrying.'
    return 'CoolerControl confirmed the profile assignment. Verify actual fan response in CoolerControl.'

def temperature_sources(token='',read=local_read,*,kind=None):
    out=[]
    for dev in items(read('/devices',token),'devices'):
        if kind and dev.get('type')!=kind:continue
        uid=dev.get('uid')
        temps=(dev.get('info') or {}).get('temps') or {}
        if not isinstance(uid,str) or not uid or not isinstance(temps,dict):continue
        for key,info in temps.items():
            if isinstance(key,str) and key and isinstance(info,dict):
                device=clean(dev.get('name'))
                if dev.get('type')=='GPU':device=clean(dev['info'].get('model'),device)
                label=f"{device} · {clean(info.get('label'),key)} ({key}) · {uid[:10]}"
                out.append((uid,key,label))
    return out

def source_choices(token,read=local_read):
    snapshot=read('/devices',token)
    def cached(path,token):return snapshot
    return tuple(temperature_sources(token,cached,kind=k) for k in (None,'CPU','GPU'))

def maximum_source(cpu,gpu,token,read):
    """Reuse only an exact pair. Never update another sensor or its dependent graphs."""
    from hashlib import sha256
    _,cpus,gpus=source_choices(token,read)
    if cpu not in cpus or gpu not in gpus or cpu[0]==gpu[0]:
        raise ValueError('Select distinct CPU and GPU temperature inputs. Refresh the sources.')
    pair=[dict(temp_source=dict(device_uid=x[0],temp_name=x[1]),weight=1) for x in (cpu,gpu)]
    suffix=sha256(json.dumps(pair,sort_keys=True).encode()).hexdigest()[:12]
    key='PB CPU GPU Max '+suffix
    def lookup():
        sensors=items(read('/custom-sensors',token),'custom_sensors')
        found=[o for o in sensors if o.get('id')==key]
        if not found:return False
        obj=found[0]
        if (len(found)!=1 or obj.get('cs_type')!='Mix' or obj.get('mix_function')!='Max'
                or obj.get('metric','Temp')!='Temp' or
                [r.get('temp_source') for r in items(obj,'sources')]!=[x['temp_source'] for x in pair]):
            raise ValueError('A different combined sensor already uses this ID. No graph created.')
        return True
    if not lookup():
        payload=dict(id=key,cs_type='Mix',metric='Temp',mix_function='Max',sources=pair)
        conn=http.client.HTTPConnection(HOST,PORT,timeout=4)
        try:
            conn.request('POST','/custom-sensors',body=json.dumps(payload),
                         headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
            response=conn.getresponse()
            if response.status not in (200,201,204):
                raise ValueError(f'CoolerControl declined the combined sensor (HTTP {response.status}). No graph sent.')
        except (OSError,http.client.HTTPException):
            raise ValueError('Combined sensor creation uncertain. Check CoolerControl. No graph sent.') from None
        finally:conn.close()
        if not lookup():raise ValueError('Combined sensor could not be verified. No graph sent.')
    matches=[x for x in temperature_sources(token,read,kind='CustomSensors') if x[1]==key]
    if len(matches)!=1:raise ValueError('Combined sensor saved but not available yet. Refresh sources before sending the graph.')
    return matches[0]

def create_graph(name,points,source,token,*,confirmed=False,read=local_read,gpu=None):
    """Add one unassigned graph, never replace an existing profile or retry."""
    from uuid import uuid4
    from fanplan import check_curve
    if confirmed is not True or not re.fullmatch(r'cc_[a-zA-Z0-9-]{16,100}',token):
        raise ValueError('Confirm once with a CoolerControl write token.')
    if not name.strip() or len(name)>50 or any(not ch.isprintable() for ch in name):
        raise ValueError('Use a printable graph name of 1–50 characters.')
    clean_points=[list(p) for p in check_curve([(str(t),str(d)) for t,d in points])]
    if clean_points!=[list(p) for p in points]:raise ValueError('Check curve precision.')
    handshake=read('/handshake',token)
    if handshake.get('shake') is not True or handshake.get('safe_mode') is not False:
        raise ValueError('CoolerControl did not confirm normal operation.')
    if source not in temperature_sources(token,read):raise ValueError('Temperature source changed. Refresh first.')
    existing=items(read('/profiles',token),'profiles')
    if any(clean(x.get('name')).casefold()==name.strip().casefold() for x in existing):
        raise ValueError('That graph name is in use. Choose another name.')
    if gpu is not None:source=maximum_source(source,gpu,token,read)
    graph=dict(uid=str(uuid4()),name=name.strip(),p_type='Graph',function_uid='0',
               temp_source=dict(device_uid=source[0],temp_name=source[1]),speed_profile=clean_points)
    conn=http.client.HTTPConnection(HOST,PORT,timeout=4)
    try:
        conn.request('POST','/profiles',body=json.dumps(graph),
                     headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
        reply=conn.getresponse()
        if reply.status not in (200,201,204):
            raise ValueError(f'CoolerControl returned HTTP {reply.status}. Check permission and the graph list before retrying.')
    except (OSError,http.client.HTTPException):
        raise ValueError('Graph creation uncertain. Check CoolerControl before retrying.') from None
    finally:conn.close()
    try:
        verified=any(all(p.get(k)==v for k,v in graph.items()) for p in graph_profiles(token,read))
    except ValueError:verified=False
    if not verified:return 'Upload sent but unverified. Inspect CoolerControl before retrying. No assignment requested.'
    return f'Created and verified “{name}”. No fan assigned. Use List graphs to review it.'
