# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded timeline snapshots. All displayed points are original observations."""
import math
import sqlite3
import threading
from pathlib import Path
from PySide6.QtCore import QObject, Signal, Qt
from telemetry import iter_history
from timeline_views import default_series,PRESETS,PWM_GROUP
import auto_frames
import traffic_view


def reduce_rows(rows, keys, width, stop=lambda:False, game=False):
    selected={}
    bucket=None
    previous=None
    extremes={}
    def flush():
        for low,high in extremes.values():
            for t,d in (low,high):selected[t]=d
        extremes.clear()
    for i,(t,d) in enumerate(rows):
        if not i%256 and stop():return []
        n=int(t//width)
        if n!=bucket:
            flush()
            bucket=n
            selected[t]=d
        if previous:
            gap=t-previous[0]
            if gap>(2 if game else 1.65*getattr(d,'period',20)):
                selected[previous[0]]=previous[1]
                selected[t]=d
                if not game and hasattr(d,'period'):d.break_before=True
        previous=t,d
        for k in keys:
            if k not in d:continue
            if k not in extremes:extremes[k]=[(t,d),(t,d)]
            else:
                pair=extremes[k]
                if d[k]<pair[0][1][k]:pair[0]=(t,d)
                if d[k]>pair[1][1][k]:pair[1]=(t,d)
    flush()
    if previous:selected[previous[0]]=previous[1]
    result=sorted(selected.items())
    if not game:
        for _,d in result:
            if hasattr(d,'period'):d.plot_width=width
    return result


class OverviewReader(QObject):
    ready=Signal(object)

    def __init__(self,w):
        super().__init__(w)
        self.w=w
        self.path=w.db.execute('PRAGMA database_list').fetchone()[2]
        self.pending=None
        self.cached=None
        self.ticket=0
        self.ready.connect(self.finish,Qt.QueuedConnection)

    def clear(self):
        self.ticket+=1
        self.pending=self.cached=None

    def get(self,begin,end,keys,revision,latest,game):
        w=self.w
        width=max(2,math.ceil(w.span/320))
        # Keep a live snapshot for one pixel. Frozen ranges always use exact bounds.
        token=(int(end//width) if w.live else end,w.live,w.span,tuple(keys),w.group,
               revision,w.auto_game,game,w.traffic_choice,id(w.game_overlay))
        if self.cached and self.cached[0]==token:
            return self.cached[1]
        if token==self.pending:return
        self.ticket+=1
        ticket=self.ticket
        self.pending=token
        self.cached=None
        overlay=w.game_overlay
        app=w.auto_game
        choice=w.traffic_choice
        group=w.group
        def cancelled():return self.ticket!=ticket
        def work():
            try:
                db=sqlite3.connect(Path(self.path).as_uri()+'?mode=ro',uri=True)
                try:
                    db.execute('BEGIN')
                    available=set()
                    def source():
                        for t,d in iter_history(db,begin,end):
                            available.update(d)
                            yield t,d
                    rows=reduce_rows(source(),keys,width,cancelled)
                    if cancelled():return
                    if group>=0 and group<len(PRESETS):
                        missing=set(default_series(group,available,rows))-set(keys)
                        if group in (0,PWM_GROUP):missing.update(k for k in available if k.endswith(' RPM') and k not in keys)
                        if missing:
                            rows=reduce_rows(iter_history(db,begin,end),set(keys)|missing,width,cancelled)
                    frames=[]
                    if game and not cancelled():
                        if overlay:raw=((t,d) for t,d in overlay if begin<=t<=end)
                        else:raw=auto_frames.iter_points(db,begin,end,app)
                        from game_context import GAME_KEYS
                        frames=reduce_rows(raw,GAME_KEYS,width,cancelled,True)
                    traffic=[]
                    if choice and not cancelled():
                        traffic=reduce_rows(traffic_view.readings(db,begin,end,choice),choice[2],width,cancelled,True)
                    result=(rows,frames,available,traffic,begin,end)
                finally:db.close()
            except Exception as exc:result=str(exc)
            if not cancelled():
                try:self.ready.emit((ticket,token,result))
                except RuntimeError:pass
        threading.Thread(target=work,daemon=True).start()
        w.details.setPlainText('Preparing peak-preserving timeline…')
        return None

    def finish(self,payload):
        ticket,token,result=payload
        if ticket!=self.ticket:return
        self.pending=None
        if isinstance(result,str):
            self.w.details.setPlainText('History unavailable · '+result)
            return
        self.cached=(token,result)
        self.w.refresh(True)
