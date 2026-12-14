# SPDX-License-Identifier: GPL-3.0-or-later
"""Time-bounded capture windows laid on top of local history."""
import csv,json,time
from datetime import datetime,timezone
from pathlib import Path
from chart_time import clock,stamp_text
from theme import role
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QCheckBox,QComboBox,QFileDialog,QHBoxLayout,QLabel,QLineEdit,
    QMessageBox,QPushButton,QSpinBox,QVBoxLayout,QWidget)
from telemetry import PERIOD,iter_history
from fanplan import confirm_tag,curve_text
from tempstats_ui import TemperatureSummary

def init_db(db):
    db.execute('''CREATE TABLE IF NOT EXISTS captures (
      id INTEGER PRIMARY KEY, label TEXT NOT NULL, start REAL NOT NULL,
      planned REAL, end REAL, status TEXT NOT NULL
    )''')
    if 'cooling' not in {r[1] for r in db.execute('PRAGMA table_info(captures)')}:
        db.execute("ALTER TABLE captures ADD COLUMN cooling TEXT NOT NULL DEFAULT 'null'")
    db.execute('CREATE INDEX IF NOT EXISTS capture_span ON captures(start,end)')
    last=db.execute('SELECT MAX(ts) FROM samples').fetchone()[0] or time.time()
    db.execute("UPDATE captures SET end=MIN(COALESCE(planned,?),MAX(start,?)),status='Interrupted' WHERE end IS NULL",(last,last))
    db.commit()

def cooling_for(db,uid):
    try:
        v=db.execute('SELECT cooling FROM captures WHERE id=?',(uid,)).fetchone()
        return curve_text(json.loads(v[0])) if v and v[0] else ''
    except (ValueError,KeyError,TypeError):return ''

def csv_capture(db,row,path):
    uid,label,start,_,end,_=row
    keys=sorted({k for _,data in iter_history(db,start,end) for k in data})
    count=0
    cooling=cooling_for(db,uid)
    with path.open('w',encoding='utf-8',newline='') as f:
        w=csv.writer(f);w.writerow(['Timestamp UTC','Capture',*keys]+(['Fan curve (user-reported)'] if cooling else []))
        safe="'"+label if label.lstrip().startswith(('=','+','-','@')) else label
        for ts,values in iter_history(db,start,end):
            count+=1
            time_text=datetime.fromtimestamp(ts,timezone.utc).isoformat(timespec='milliseconds')
            w.writerow([time_text,safe,*(values.get(k,'') for k in keys)]+(['User-reported: '+cooling] if cooling else []))
    return count

def threshold(key):
    if key.endswith(' RPM'):return 300
    if key.endswith('°C'):return 5
    if key.endswith(' MiB/s'):return 25
    if key.endswith(' W'):return 30
    if key.endswith(' GiB'):return .5
    if key=='RAM used %':return 5
    if key.endswith(' %'):return 20
    return float('inf')

def jumps(rows,key,multiplier=1):
    prev=None
    amount=threshold(key)*multiplier
    for t,data in rows:
        val=data.get(key)
        if val is None:prev=None;continue
        if prev and 0<t-prev[0]<=getattr(data,'period',PERIOD)*1.65 and val-prev[1]>=amount:yield t,val
        prev=t,val

class Capture(QWidget):
    def __init__(self,w):
        super().__init__()
        self.window=w;self.db=w.db;self.active=None;self.restore_pause=False;self.clock=None
        init_db(self.db)
        col=QVBoxLayout(self);col.setContentsMargins(24,18,24,18);col.setSpacing(10)
        h=QLabel('Capture');h.setObjectName('brand');col.addWidget(h)
        subtitle=QLabel('Record a separate, named window for a game, render, or test. Capture and background history share the interval in Settings → Recording.')
        subtitle.setWordWrap(True);col.addWidget(subtitle)
        row=QHBoxLayout();self.name=QLineEdit();self.name.setMaxLength(80);self.name.setPlaceholderText('Name, e.g. Chivalry 2 match');row.addWidget(self.name,1)
        self.duration=QComboBox()
        for name,secs in [('Until I stop it',0),('1 minute',60),('5 minutes',300),('15 minutes',900),('30 minutes',1800),('1 hour',3600),('Custom minutes',-1)]:
            self.duration.addItem(name,secs)
        row.addWidget(self.duration)
        self.custom=QSpinBox();self.custom.setRange(1,1440);self.custom.setValue(10);self.custom.setSuffix(' min')
        self.custom.setAccessibleName('Capture duration in minutes')
        self.custom.hide();row.addWidget(self.custom)
        self.duration.currentIndexChanged.connect(lambda _:self.custom.setVisible(self.duration.currentData()==-1))
        self.begin=role(QPushButton('Start capture'));self.begin.clicked.connect(lambda: self.start());row.addWidget(self.begin)
        self.finish=QPushButton('Stop capture');self.finish.setEnabled(False);self.finish.clicked.connect(self.stop);row.addWidget(self.finish)
        col.addLayout(row)
        from saved_times import SavedTimes
        def use_duration(seconds):
            self.duration.setCurrentIndex(self.duration.findData(-1))
            self.custom.setValue(seconds//60)
        self.times=SavedTimes(self,self.db,'durations',
            lambda:self.custom.value()*60 if self.duration.currentData()==-1 else self.duration.currentData(),use_duration)
        col.addLayout(self.times)
        self.fan_tag=QCheckBox('Tag next capture with manually applied fan draft')
        setup=QHBoxLayout();setup.addWidget(self.fan_tag);setup.addStretch()
        calibrate=QPushButton('Sensor calibration…');calibrate.clicked.connect(self.calibrate)
        setup.addWidget(calibrate);col.addLayout(setup)
        self.state=QLabel('No capture running. Background history is independent.');self.state.setObjectName('details');self.state.setWordWrap(True);col.addWidget(self.state)
        col.addSpacing(12)
        h=QLabel('SAVED CAPTURES');h.setObjectName('section');col.addWidget(h)
        self.saved=QComboBox();self.saved.setPlaceholderText('No saved captures yet');self.saved.currentIndexChanged.connect(self.picked);col.addWidget(self.saved)
        self.detail=QLabel();self.detail.setWordWrap(True);self.detail.setObjectName('details');col.addWidget(self.detail)
        row=QHBoxLayout();self.view=QPushButton('Show capture on timeline');self.view.clicked.connect(self.show_trace);row.addWidget(self.view)
        self.export=QPushButton('Export capture CSV');self.export.clicked.connect(self.export_csv);row.addWidget(self.export);row.addStretch()
        logs=QPushButton('Gameplay diagnostics…');logs.clicked.connect(self.open_game_log);row.addWidget(logs);col.addLayout(row)
        self.temps=QPushButton('Temperature summary…');self.temps.clicked.connect(self.show_temperatures)
        col.addWidget(self.temps,alignment=Qt.AlignLeft)
        hint=QLabel('The chart marks the highest recorded point in each visible line. Orange triangles mark sudden increases between successive samples when enabled in Settings. Gaps never count as jumps.')
        hint.setWordWrap(True);hint.setObjectName('sub');col.addWidget(hint)
        col.addStretch()
        self.timer=QTimer(self);self.timer.setInterval(500);self.timer.timeout.connect(self.tick)
        self.refresh()

    def calibrate(self):
        if self.window.bench.busy():
            QMessageBox.information(self,"Benchmark running","Calibrate before the benchmark so extra sensor polling does not affect the score.");return
        from calibration_ui import TemperatureCalibration
        from process_context import policy,NETWORK,ALL,CAPTURES
        mode=policy(self.window.db)[0]
        session=mode in (NETWORK,ALL) or (mode==CAPTURES and bool(self.active))
        TemperatureCalibration(self,apply_period=self.window.settings.apply_calibration,session=session).exec()

    def open_game_log(self):
        from gamelog_ui import GameLogs
        GameLogs(self.window).exec()

    def start(self,label=None,seconds=None):
        if self.active:return
        if label is None:label=self.name.text().strip()
        if not label:label='Capture '+clock(datetime.now())
        seconds=self.duration.currentData() if seconds is None else seconds
        if seconds==-1: seconds=self.custom.value()*60
        draft=None
        if self.fan_tag.isChecked():
            draft=confirm_tag(self,self.db)
            if draft is None:return
            self.fan_tag.setChecked(False)
        now=time.time(); target=now+seconds if seconds else None
        with self.db:
            uid=self.db.execute("INSERT INTO captures(label,start,planned,status,cooling) VALUES(?,?,?,'Recording',?)",(label,now,target,json.dumps(draft))).lastrowid
        self.active=uid,now,target
        self.clock=time.monotonic(),seconds
        self.restore_pause=self.window.paused
        if self.restore_pause:self.window.toggle_record()
        if self.window.collector:self.window.collector.sample_now()
        self.begin.setEnabled(False);self.finish.setEnabled(True)
        if self.window.tray:self.window.tray.setToolTip('PulseBench · capture active')
        self.timer.start();self.tick();self.refresh(uid);self.window.refresh(True)
    def stop(self):
        self.close_at(time.time())
    def close_at(self,now):
        if not self.active:return
        uid,start,target=self.active; self.active=None
        now=max(start,now)
        count=self.db.execute('SELECT COUNT(*) FROM samples WHERE ts BETWEEN ? AND ?',(start,now)).fetchone()[0]
        status='Complete' if count else 'No samples'
        with self.db:self.db.execute('UPDATE captures SET end=?,status=? WHERE id=?',(now,status,uid))
        self.timer.stop();self.begin.setEnabled(True);self.finish.setEnabled(False)
        if self.window.tray:self.window.tray.setToolTip(f'PulseBench · recording every {self.window.period} s')
        if self.restore_pause and not self.window.paused:
            if self.window.bench.busy():self.window.pending_background_pause=True
            else:self.window.toggle_record()
        self.restore_pause=False
        seconds=max(0,int(now-start))
        self.state.setText(f'Capture saved · {seconds//60}:{seconds%60:02} · {count} snapshots' if count else 'No samples recorded before this capture ended.')
        self.refresh(uid);self.window.refresh(True)
    def tick(self):
        if not self.active:return
        _,start,target=self.active
        started, duration=self.clock
        elapsed=time.monotonic()-started
        if target and elapsed>=duration:
            now=time.time()
            self.close_at(target if abs(now-target)<2 else now)
            return
        seconds=int(elapsed) if target is None else max(0,int(duration-elapsed+0.999))
        self.state.setText(f'●  Capture recording · {seconds//60}:{seconds%60:02} '+('remaining' if target else 'elapsed'))
    def refresh(self,uid=None):
        uid=uid or self.saved.currentData()
        self.saved.blockSignals(True);self.saved.clear()
        for i,label,status in self.db.execute('SELECT id,label,status FROM captures ORDER BY id DESC'):
            self.saved.addItem(label+'  ·  '+status,i)
        if self.saved.findData(uid)>=0:self.saved.setCurrentIndex(self.saved.findData(uid))
        elif self.saved.count():self.saved.setCurrentIndex(0)
        self.saved.blockSignals(False);self.picked()
    def selected(self):
        uid=self.saved.currentData()
        return self.db.execute('SELECT id,label,start,planned,end,status FROM captures WHERE id=?',(uid,)).fetchone() if uid else None
    def picked(self):
        row=self.selected()
        self.view.setEnabled(bool(row));self.export.setEnabled(bool(row and row[4] is not None))
        self.temps.setEnabled(bool(row and row[4] is not None))
        if not row:self.detail.setText('Your capture windows and exports will appear here.');return
        _,label,start,_,end,status=row
        amount=self.db.execute('SELECT COUNT(*) FROM samples WHERE ts BETWEEN ? AND ?',(start,end or time.time())).fetchone()[0]
        self.detail.setTextFormat(Qt.PlainText)
        cooling=cooling_for(self.db,row[0])
        self.detail.setText(f'{status} · {label} · {amount} recorded snapshots\nStarted {stamp_text(start)}'+('\nFan curve (user-reported): '+cooling if cooling else ''))
    def show_temperatures(self):
        row=self.selected()
        if row and row[4] is not None: TemperatureSummary(self,self.db,row[2],row[4]).exec()
    def show_trace(self):
        row=self.selected()
        if row:self.window.focus_window(row[2],row[4] or time.time(),prefer_cpu=False)
    def export_csv(self):
        row=self.selected()
        if not row or row[4] is None:return
        path,_=QFileDialog.getSaveFileName(self,'Export capture',self.window.export_name('PulseBench-capture-'+str(row[0])+'.csv'),'CSV files (*.csv)')
        if path:
            try:self.state.setText(f'Exported {csv_capture(self.db,row,Path(path))} actual readings.')
            except OSError as exc:QMessageBox.warning(self,'Export failed',str(exc))
