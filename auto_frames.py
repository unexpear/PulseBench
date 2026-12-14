# SPDX-License-Identifier: GPL-3.0-or-later
"""Incremental reader for PulseBench's private MangoHud log directory."""
import math,os,re,stat,time
from pathlib import Path
from gamelog import number
from game_context import FPS_KEY,FRAME_KEY,AVG_KEY

def folder():
    return Path.home()/'.cache/pulsebench/frames'

def switch():
    return Path.home()/'.config/pulsebench/record-frames'

def install(db):
    db.execute('''CREATE TABLE IF NOT EXISTS game_frames(
        game INTEGER, bucket INTEGER, sample REAL, count INTEGER, total_ms REAL,
        fps REAL, fps_at REAL, peak REAL, peak_at REAL, PRIMARY KEY(bucket,game))''')
    db.execute('CREATE INDEX IF NOT EXISTS frames_time ON game_frames(bucket DESC)')
    db.execute('CREATE INDEX IF NOT EXISTS frames_sample ON game_frames(sample)')
    db.execute('''CREATE TRIGGER IF NOT EXISTS drop_frames AFTER DELETE ON samples
                  BEGIN DELETE FROM game_frames WHERE sample=OLD.ts; END''')

def save(db,stamp,batches):
    for (game,bucket),data in batches.items():
        db.execute('''INSERT INTO game_frames VALUES(?,?,?,?,?,?,?,?,?)
          ON CONFLICT(bucket,game) DO UPDATE SET sample=excluded.sample,
          count=count+excluded.count,total_ms=total_ms+excluded.total_ms,
          fps_at=CASE WHEN excluded.fps<fps THEN excluded.fps_at ELSE fps_at END,
          peak_at=CASE WHEN excluded.peak>peak THEN excluded.peak_at ELSE peak_at END,
          fps=min(fps,excluded.fps),peak=max(peak,excluded.peak)''',(game,bucket,stamp,*data))

def history(db,start,end,game=None):
    return list(iter_points(db,start,end,game))

def iter_points(db,start,end,game=None):
    query='''SELECT game,count,total_ms,fps,fps_at,peak,peak_at FROM game_frames
             WHERE bucket BETWEEN ? AND ?'''
    args=[int(start),int(end)]
    if game is not None:
        query+=' AND game=?';args.append(game)
    # For concurrent games, use the most active renderer per second.
    last=None
    for app,n,total,fps,tf,ms,tm in db.execute(query+' ORDER BY bucket,count DESC,game',args):
        if int(tm)==last:continue
        last=int(tm)
        points={}
        if start<=tf<=end:points.setdefault(tf,{})[FPS_KEY]=fps
        if start<=tm<=end:points.setdefault(tm,{}).update({FRAME_KEY:ms,AVG_KEY:1000*n/total})
        yield from sorted(points.items())

class Stream:
    def __init__(self):
        self.pos=0
        self.columns=None
        self.origin=None
        self.last=-1

    def read(self,path,now,earliest):
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,'rb') as f:
            st=os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid():return []
            if st.st_size<self.pos:self.__init__()
            if not self.columns:
                for _ in range(10):
                    line=f.readline(4096)
                    if not line.endswith(b'\n'):return []
                    names=[v.strip().lower() for v in line.split(b',')]
                    if all(names.count(k)==1 for k in (b'elapsed',b'fps',b'frametime')):
                        self.columns=[names.index(k) for k in (b'elapsed',b'fps',b'frametime')]
                        self.pos=f.tell()
                        break
                if not self.columns:return []
            if self.pos==st.st_size:return []
            if st.st_size-self.pos>4194304:
                f.seek(st.st_size-4194304);f.readline(4096)
            else:f.seek(self.pos)
            data=f.read(max(0,st.st_size-f.tell()))
            cut=data.rfind(b'\n')+1
            if not cut:return []
            self.pos=f.tell()-len(data)+cut
        fresh=[]
        for line in data[:cut].splitlines():
            if len(line)>4096:continue
            try:
                fields=line.split(b',')
                elapsed,fps,ms=(fields[i] for i in self.columns)
                sec=int(elapsed)/1e9
                fps,ms=number(fps),number(ms)
                if not (self.last<sec<=604800 and fps and ms):continue
            except (IndexError,ValueError,OverflowError):continue
            self.last=sec
            fresh.append((sec,fps,ms))
        if not fresh:return []
        # Anchor nanosecond elapsed times to the latest flushed row. A
        # second-resolution filename can move a spike into the wrong interval.
        observed=st.st_mtime-self.last
        if self.origin is None or abs(observed-self.origin)>.5:self.origin=observed
        return [(self.origin+t,f,m) for t,f,m in fresh if earliest<=self.origin+t<=now+.1]

class FrameReader:
    def __init__(self,root=None):
        self.root=root or folder()
        self.streams={}
        self.previous=None

    def poll(self,now,period):
        earliest=max(now-2*period-1,self.previous-1 if self.previous else now-period-1)
        self.previous=now
        if not self.root.is_dir():return {}
        seen={}
        picked={}
        for path in self.root.glob('*/*.csv'):
            if not re.fullmatch(r'[0-9]{1,10}-[0-9]+',path.parent.name) or path.parent.is_symlink():continue
            if not re.search(r'_\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d\.csv$',path.name):continue
            try:
                st=path.lstat()
                if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid():continue
                app,pid=map(int,path.parent.name.split('-'))
                if st.st_mtime<earliest:
                    if st.st_mtime<now-300 and not Path(f'/proc/{pid}').exists():
                        path.unlink()
                        try:path.parent.rmdir()
                        except OSError:pass
                    continue
                key=(path,st.st_dev,st.st_ino)
                stream=seen[key]=self.streams.get(key) or Stream()
                rows=stream.read(path,now,earliest)
                if len(rows)>len(picked.get(app,())):picked[app]=rows
            except OSError:continue
        self.streams=seen
        batches={}
        for app,rows in picked.items():
            for stamp,fps,ms in rows:
                b=batches.setdefault((app,int(stamp)),[0,0.,fps,stamp,ms,stamp])
                b[0]+=1;b[1]+=ms
                if fps<b[2]:b[2:4]=fps,stamp
                if ms>b[4]:b[4:6]=ms,stamp
        return batches

def sessions(db):
    """One local session per Steam ID, split after two minutes without frames."""
    recent={}
    for app,bucket in db.execute('SELECT game,bucket FROM game_frames ORDER BY bucket DESC'):
        if app not in recent or recent[app][0]-bucket>120:
            if app in recent:yield app,*recent[app]
            recent[app]=(bucket,bucket+1)
        else:recent[app]=(bucket,recent[app][1])
    for app,span in recent.items():yield app,*span
