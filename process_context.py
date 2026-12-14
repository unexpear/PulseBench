# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional, bounded read-only attribution from our user's Linux process counters."""
import json, math, os, re, time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

OFF='off'
CAPTURES='captures'
ALL='all'
NETWORK='network'
MODES=(OFF,CAPTURES,ALL,NETWORK)
TOP=5
APP_LIMIT=12
ALIASES={
    'msedge':'Microsoft Edge','msedge-beta':'Microsoft Edge Beta','msedge-dev':'Microsoft Edge Dev',
    'chrome':'Google Chrome','google-chrome':'Google Chrome','chromium':'Chromium',
    'firefox':'Firefox','firefox-bin':'Firefox','brave':'Brave','brave-browser':'Brave',
    'vivaldi-bin':'Vivaldi','steam':'Steam','steamwebhelper':'Steam',
    'lm-studio':'LM Studio','obs':'OBS Studio','code':'Visual Studio Code',
}
# Wine may expose a truncated executable name through comm. Match identifiable
# executable families only, not arbitrary words in a command line or window title.
CHIV=re.compile(r'^chivalry2(?:-win(?:64)?(?:-.*)?|\.exe)?$',re.I)

@dataclass(frozen=True)
class Process:
    name:str
    start:int
    cpu:int
    rss:int=0

def safe_name(raw):
    # Do not preserve control chars, bidi overrides, or strange whitespace.
    return ' '.join(''.join(c if c.isprintable() and c not in '\u2028\u2029' else ' ' for c in raw).split())[:48]

def parse_stat(raw):
    a=raw.find(' (');b=raw.rfind(') ')
    if a<0 or b<a:return None
    f=raw[b+2:].split()
    try:
        pid=int(raw[:a]);start=int(f[19]);ticks=int(f[11])+int(f[12])
        name=safe_name(raw[a+2:b])
        if pid<1 or start<0 or ticks<0 or not name:return None
        return pid,Process(name,start,ticks,int(f[21]) if len(f)>21 and f[21].isdecimal() else 0)
    except (IndexError,ValueError):return None

def app_label(name):
    s=name.casefold()
    if CHIV.fullmatch(s):return 'Chivalry 2'
    return ALIASES.get(s.removesuffix('.exe'))

def scan(root=Path('/proc'),uid=None,budget=.10,clock=time.monotonic,max_items=3000):
    """Only our UID, comm, RSS and CPU counters; skip kernel threads and vanished PIDs."""
    uid=os.geteuid() if uid is None else uid
    start=clock();result={};complete=True
    if uid==0:return result,False
    try:
        with os.scandir(root) as entries:
            for i,entry in enumerate(entries):
                if i>=max_items or clock()-start>=budget:
                    complete=False;break
                if not entry.name.isascii() or not entry.name.isdecimal():continue
                try:
                    if entry.stat(follow_symlinks=False).st_uid!=uid:continue
                    with open(Path(entry.path)/'stat',encoding='utf-8',errors='replace') as f:
                        p=parse_stat(f.read(2048))
                    if p and p[0]==int(entry.name):result[p[0]]=p[1]
                except (OSError,ValueError):continue
    except OSError:complete=False
    return result,complete

class Tracker:
    def __init__(self,reader=scan,hz=None,mono=time.monotonic,wall=time.time):
        self.reader=reader;self.mono=mono;self.wall=wall
        self.hz=hz or os.sysconf('SC_CLK_TCK')
        self.previous=None
        from resources import Resources
        self.resources=Resources() if reader is scan else None

    def reset(self):
        self.previous=None
        if self.resources:self.resources.clients.clear();self.resources.net.clear();self.resources.sockets.clear();self.resources.traffic.reset()

    def collect(self,period,network_only=False):
        stamp=self.wall();now=self.mono()
        parts,complete=self.reader()
        last=self.previous
        self.previous=(stamp,now,parts,complete)
        if network_only:
            gap=None
            if last:
                old_stamp,old_mono,_,old_complete=last
                dt=now-old_mono
                if .5<=dt<=period*2 and stamp>old_stamp and abs(stamp-old_stamp-dt)<3:gap=dt
                complete=complete and old_complete
            return {'network_only':True,'accessible':bool(parts),'partial':not complete,
                    'since':old_stamp if gap else None,**self.resources.traffic_sample(parts,gap)}
        grouped=Counter(app_label(p.name) for p in parts.values())
        grouped.pop(None,None)
        running=sorted(grouped.items(),key=lambda v:v[0].casefold())
        rates=None;since=None
        if last:
            old_stamp,old_mono,old_parts,old_complete=last
            elapsed=now-old_mono;wall_elapsed=stamp-old_stamp
            if .5<=elapsed<=period*2 and wall_elapsed>0 and abs(wall_elapsed-elapsed)<3:
                total=Counter()
                for pid,p in parts.items():
                    old=old_parts.get(pid)
                    if old and old.start==p.start and p.cpu>old.cpu:
                        total[app_label(p.name) or p.name]+=p.cpu-old.cpu
                rates=[(name,round(ticks/self.hz/elapsed*100,1)) for name,ticks in total.most_common(TOP)]
                since=old_stamp
                complete=complete and old_complete
        extra={}
        if self.resources:
            try:extra=self.resources.collect(parts,elapsed if since is not None else None)
            except (OSError,ValueError,RuntimeError):
                self.resources.clients.clear()
                self.resources.net.clear()
                complete=False
        return {**extra,'apps':running[:APP_LIMIT],'top':rates,'since':since,
                'partial':not complete or len(running)>APP_LIMIT,'accessible':bool(parts)}

def install(db):
    db.execute("CREATE TABLE IF NOT EXISTS process_policy(id INTEGER PRIMARY KEY, mode TEXT NOT NULL, revision INTEGER NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS process_context(stamp REAL PRIMARY KEY, data TEXT NOT NULL)")
    db.execute("""CREATE TRIGGER IF NOT EXISTS drop_process_context AFTER DELETE ON samples
                  BEGIN DELETE FROM process_context WHERE stamp=OLD.ts; END""")

def policy(db):
    row=db.execute('SELECT mode,revision FROM process_policy WHERE id=1').fetchone()
    return row if row and row[0] in MODES else (OFF,0)

def set_mode(db,mode,clear=False):
    if mode not in MODES:raise ValueError('Unknown process context mode.')
    db.execute("""INSERT INTO process_policy VALUES (1,?,1) ON CONFLICT(id)
                  DO UPDATE SET mode=excluded.mode, revision=process_policy.revision+1""",(mode,))
    return db.execute('DELETE FROM process_context').rowcount if clear else 0

def store(db,stamp,data,initial_policy):
    if data is not None and policy(db)==initial_policy:
        db.execute('INSERT OR REPLACE INTO process_context VALUES(?,?)',(stamp,json.dumps(data,ensure_ascii=False,allow_nan=False)))

def at(db,stamp):
    if stamp is None:return None
    row=db.execute('SELECT data FROM process_context WHERE stamp=?',(stamp,)).fetchone()
    if not row:return None
    try:return json.loads(row[0])
    except (ValueError,TypeError):return None
