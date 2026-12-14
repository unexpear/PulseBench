# SPDX-License-Identifier: GPL-3.0-or-later
"""Associate observations on one time axis without asserting a crash cause."""
from bisect import bisect_left
import re
WIFI_PREFIX='Wi-Fi ['
WIFI=re.compile(r'^Wi-Fi \[([^\]]+)\] (.+)$')

def interfaces(keys):
    found={}
    for name in keys:
        m=WIFI.fullmatch(name)
        if m:found.setdefault(m[1],{})[m[2]]=name
    return dict(sorted(found.items()))

def nearby(rows,second,max_gap):
    if not rows:return None
    points=[t for t,_ in rows]
    i=bisect_left(points,second)
    t,values=min(rows[max(0,i-1):min(len(rows),i+1)],key=lambda row:abs(row[0]-second))
    return (t,values) if abs(t-second)<=max_gap else None

def wifi_defaults(index,rows):
    """Prefer a known link in use, rather than arbitrarily inferring that an adapter carried traffic."""
    def rank(name):
        key=index[name].get('link state')
        active=sum(1 for _,m in rows if m.get(key)==1)
        counters={k for label,k in index[name].items() if label.endswith('MiB/s')}
        busy=sum(sum(m.get(k,0) for k in counters) for _,m in rows)
        return (-active,-busy,name)
    return min(index,key=rank) if index else None

def worst(frames):
    timed=[r for r in frames if r.ms is not None]
    if timed:return max(timed,key=lambda r:r.ms), 'Largest recorded frame time'
    fps=[r for r in frames if r.fps is not None]
    return (min(fps,key=lambda r:r.fps),'Lowest recorded FPS') if fps else (None,'')

FPS_KEY='Gameplay min recorded FPS'
FRAME_KEY='Gameplay peak frame time ms'
AVG_KEY='Gameplay average FPS'
GAME_KEYS=frozenset((FPS_KEY,FRAME_KEY,AVG_KEY))

def overlay_samples(rows,start):
    """Keep the actual timestamp of each one-second bucket's worst observations."""
    choices={}
    for row in rows:
        key=(int(row.sec),FPS_KEY)
        if row.fps is not None and (key not in choices or row.fps<choices[key][1]):
            choices[key]=(row.sec,row.fps)
        key=(int(row.sec),FRAME_KEY)
        if row.ms is not None and (key not in choices or row.ms>choices[key][1]):
            choices[key]=(row.sec,row.ms)
    out={}
    for (_,name),(sec,value) in choices.items():
        out.setdefault(start+sec,{})[name]=value
    return sorted(out.items())
