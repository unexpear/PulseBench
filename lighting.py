# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional local OpenRGB SDK v2 profile switching. No direct hardware access."""
import sample_codec
import json,time,threading
from PySide6.QtCore import QObject,QTimer,Signal
from cooling_sync import load_policy,MONITOR

EVENTS=('Normal · green','Near target · yellow','At target · red','Benchmark running · blue','Benchmark complete · purple')

from openrgb_sdk import sdk

def band(temp,limit,current):
    if temp>=limit:return 2
    if current==2 and temp>=limit-2:return 2
    if temp>=limit-5:return 1
    if current in (1,2) and temp>=limit-7:return 1
    return 0

class Lighting(QObject):
    finished=Signal(object)
    changed=Signal(str)
    def __init__(self,w):
        super().__init__(w)
        self.w=w;self.db=w.db;self.active=False;self.epoch=0;self.running=False
        self.message='Lighting off · permission lasts one session.'
        self.timer=QTimer(self);self.timer.setInterval(1000)
        self.timer.timeout.connect(self.poll)
        self.finished.connect(self.done)
        self.completed_until=0
        w.bench.finished.connect(self.complete)
    def complete(self,payload):
        if self.active and payload[1]=='Complete':self.completed_until=time.monotonic()+10
    def status(self,text):
        self.message=text;self.changed.emit(text)
    def stop(self,*_):
        self.timer.stop();self.active=False;self.epoch+=1
        self.status('Lighting off · the last OpenRGB profile remains selected.')
    def start(self,config):
        if load_policy(self.db)==MONITOR:return
        self.stop()
        self.config=config
        self.current=None;self.sent=None;self.completed_until=0
        self.active=True;self.timer.start();self.poll()
    def poll(self):
        if not self.active:return
        if load_policy(self.db)==MONITOR:self.stop();return
        if self.running:return
        cfg=self.config
        row=self.db.execute('SELECT ts,payload FROM samples ORDER BY ts DESC LIMIT 1').fetchone()
        value=sample_codec.decode(self.db,row[1]).get(cfg['key']) if row and 0<=time.time()-row[0]<=self.w.period*2+2 else None
        if value is not None:self.current=band(value,cfg['target'],self.current)
        event=self.current if value is not None else None
        if event!=2:
            if self.w.bench.busy():event=3
            elif time.monotonic()<self.completed_until:event=4
        if event is None:
            self.status('Lighting armed · waiting for a fresh temperature.');return
        name=cfg['profiles'][event]
        if name==self.sent:
            if self.message.startswith('Lighting armed'):self.status('Profile requested · '+name)
            return
        self.running=True
        epoch=self.epoch
        def send():
            try:sdk(name,lambda:self.active and self.epoch==epoch);error=False
            except (ValueError,OSError):error=True
            try:self.finished.emit((epoch,name,error))
            except RuntimeError:pass
        threading.Thread(target=send,daemon=True).start()
    def done(self,result):
        self.running=False
        epoch,name,error=result
        if epoch!=self.epoch:return
        if error:
            self.stop();self.status('Lighting stopped. Check SDK server and saved profiles.');return
        self.sent=name;self.status('Profile requested · '+name)
