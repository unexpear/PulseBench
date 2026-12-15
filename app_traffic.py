# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional local accounting. Only interval totals and app labels leave this module."""
from pathlib import Path
import json
import math
import os
import re
import socket
import struct
import time
from collections import Counter
from process_context import app_label, safe_name

HEADER=struct.Struct('<QQ')
ROW=struct.Struct('<QQQII16s')
LIMIT=16384

def snapshot():
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
        client.settimeout(1)
        client.connect(f'/run/pulsebench-traffic-{os.geteuid()}.sock')
        if struct.unpack('3i',client.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1]!=0:
            raise ValueError('Expected system socket')
        deadline=time.monotonic()+1
        def read(size):
            buf=bytearray()
            while len(buf)<size:
                client.settimeout(max(.001,deadline-time.monotonic()))
                chunk=client.recv(size-len(buf))
                if not chunk or time.monotonic()>deadline:raise ValueError('Incomplete snapshot')
                buf.extend(chunk)
            return buf
        generation,count=HEADER.unpack(read(HEADER.size))
        if not generation or count>LIMIT:raise ValueError('Invalid snapshot')
        return generation,dict((cookie,(rx,tx,pid,proto,name)) for cookie,rx,tx,pid,proto,name
                               in ROW.iter_unpack(read(count*ROW.size)))

def existing(parts):
    # Resolve sockets already open when the helper started, while still visible.
    from resources import host
    found={}
    for line in host('/usr/bin/ss','-HOnapetu').splitlines():
        owners=set(re.findall(r'\bpid=(\d+),fd=',line))
        key=re.search(r'\bsk:([0-9a-f]+)\b',line)
        if not key or len(owners)!=1:continue
        proc=parts.get(int(owners.pop()))
        proto=line.split()[0].upper()
        if proc and proto in ('UDP','TCP'):found[int(key[1],16)]=(proc.name,proto)
    return found

def wine_scope(pid,name):
    """Only label a Wine process when a single Steam AppID is explicit in its cgroup."""
    if not name.casefold().startswith('wineserver'):return name
    try:scope=Path(f'/proc/{pid}/cgroup').read_text()
    except (OSError,UnicodeError):return name
    ids=set(re.findall(r'(?:^|/)(?:app-)?steam-(?:app-)?([1-9][0-9]{0,9})\.scope(?=/|$)',scope,re.M|re.I))
    return f'wineserver Steam {ids.pop()}' if len(ids)==1 else name

class Traffic:
    def __init__(self):
        self.reset()

    def reset(self):
        self.generation=None
        self.before={}
        self.owners={}

    def sample(self,parts,elapsed):
        try:generation,current=snapshot()
        except (OSError,ValueError,struct.error):
            self.reset()
            return None
        if self.generation!=generation:self.reset()
        ready=bool(elapsed and self.generation)
        totals=Counter()
        owners={}
        unknown=False
        live=None
        for key,(rx,tx,pid,proto,raw) in current.items():
            oldrx,oldtx=self.before.get(key,(0,0))[:2]
            owner=self.owners.get(key)
            if not owner and pid and proto in (6,17):
                name=parts[pid].name if pid in parts else safe_name(raw.split(b'\0')[0].decode(errors='replace'))
                if pid in parts:name=wine_scope(pid,name)
                if name:owner=(name,'UDP' if proto==17 else 'TCP')
            if not owner and (rx!=oldrx or tx!=oldtx):
                if live is None:live=existing(parts)
                owner=live.get(key)
            if owner:owners[key]=owner
            if not ready or (rx,tx)==(oldrx,oldtx):continue
            if not owner or rx<oldrx or tx<oldtx:
                unknown=True
                continue
            name,protocol=owner
            label=app_label(name) or name
            totals[label,protocol,'RX']+=rx-oldrx
            totals[label,protocol,'TX']+=tx-oldtx
        self.before,self.owners,self.generation=current,owners,generation
        pairs={(n,p) for n,p,d in totals}
        rows=sorted(((n,p,totals[n,p,'RX'],totals[n,p,'TX']) for n,p in pairs),
                    key=lambda r:(-r[2]-r[3],r[0],r[1]))
        return {'network_protocols':rows[:128],'network_seconds':round(elapsed,3) if ready else None,
                'network_partial':unknown or len(rows)>128 or len(current)>=LIMIT}

# Tracker accepts up to two 20 s periods. The sensor snapshot precedes
# collection. Long or inconsistent delays cannot be paired reliably.
MAX_INTERVAL=40
MAX_SCAN_DELAY=.5

def interval_bounds(stamp,data):
    """Return tracker-clock bounds (open start, closed end) without rewriting history."""
    def valid(v):return type(v) in (int,float) and math.isfinite(v)
    since=data.get('since')
    seconds=data.get('network_seconds')
    if not valid(since) or not valid(stamp):return
    if seconds is None:
        if not data.get('tcp_only'):return
        # Old TCP fallback rows have no measured duration.
        end=data.get('until',stamp)
    else:
        if not valid(seconds) or not .5<=seconds<=MAX_INTERVAL:return
        # Older rows kept the true start and elapsed time rounded to milliseconds.
        end=data.get('until',since+seconds)
        if not valid(end) or abs(end-since-seconds)>.0025:return
    if not valid(end) or not 0<end-since<=MAX_INTERVAL+.002:return
    if not -.001<=end-stamp<=MAX_SCAN_DELAY or end>time.time()+.001:return
    return since,end

def recorded_intervals(db,start,end):
    """Read overlapping intervals, including those crossing the window edges."""
    query='SELECT stamp,data FROM process_context WHERE stamp BETWEEN ? AND ? ORDER BY stamp'
    pending=None
    for stamp,raw in db.execute(query,(start-MAX_SCAN_DELAY,end+MAX_INTERVAL+.01)):
        try:
            data=json.loads(raw)
            if not isinstance(data,dict):continue
            bounds=interval_bounds(stamp,data)
        except (ValueError,TypeError,OverflowError):continue
        if not bounds:continue
        since,until=bounds
        if pending:
            left,right,previous=pending
            # The next scan retained the exact previous tracker timestamp.
            # Resolve only rounding at a shared boundary. Never bridge a gap.
            if 'until' not in previous and abs(since-right)<=.000501:right=since
            if right>=start and left<end:yield right,left,previous
            if since<right:
                pending=None
                continue
        pending=since,until,data
    if pending:
        left,right,previous=pending
        if right>=start and left<end:yield right,left,previous

def range_lines(db,start,end):
    totals=Counter()
    seconds=0
    partial=False
    for until,since,data in recorded_intervals(db,start,end):
        if not data.get('network_seconds') or since<start or until>end:continue
        if data.get('network_partial'):
            partial=True
            continue
        seconds+=data['network_seconds']
        for name,proto,rx,tx in data['network_protocols']:
            totals[name,proto,'RX']+=rx
            totals[name,proto,'TX']+=tx
    lines=[f'{seconds:,.1f} seconds counted in a {end-start:,.1f} second view.',
           'Only whole intervals with UDP + TCP monitoring are included. Local traffic counts too.']
    if partial:lines.append('Intervals with incomplete attribution were excluded.')
    if not seconds:lines.append('No complete intervals. Widen the view or check Network only and the helper.')
    elif not totals:lines.append('No attributed traffic.')
    for n,p in sorted({(n,p) for n,p,d in totals},key=lambda x:(-totals[*x,'RX']-totals[*x,'TX'],x)):
        lines.append(f"{n} · {p}   RX {totals[n,p,'RX']:,} B   TX {totals[n,p,'TX']:,} B")
    return lines
