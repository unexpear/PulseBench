# SPDX-License-Identifier: GPL-3.0-or-later
import temp_units as tu
import csv, json, threading, time
from datetime import datetime,timezone
from pathlib import Path
from chart_time import stamp_text
from theme import role
from PySide6.QtCore import QTimer, QUrl, Signal, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox,QComboBox,QFileDialog,QHBoxLayout,QLabel,QMessageBox,
    QProgressBar,QPushButton,QVBoxLayout,QWidget)
from quick_tests import probe_path,PROBES,run_probe,describe as probe_result
from benchmarks import bundle_dir,PROFILES,REV,run
from catalog_ui import Catalog,Compare,ManageTests
from openbench import run_context, xml_file
from telemetry import PERIOD,iter_history
from fanplan import confirm_tag,curve_text
from tempstats_ui import TemperatureSummary

COMPARABLE = ("Complete", "Results saved")

def create_run_schema(db):
    db.execute('''CREATE TABLE IF NOT EXISTS benchmark_runs (
      id INTEGER PRIMARY KEY, profile TEXT NOT NULL, started REAL NOT NULL,
      ended REAL, status TEXT NOT NULL, summary TEXT NOT NULL, log TEXT NOT NULL
    )''')
    if "context" not in {row[1] for row in db.execute("PRAGMA table_info(benchmark_runs)")}:
        db.execute("ALTER TABLE benchmark_runs ADD COLUMN context TEXT NOT NULL DEFAULT '{}'")
    db.execute("CREATE INDEX IF NOT EXISTS benchmark_span ON benchmark_runs(started,ended)")
    db.execute("UPDATE benchmark_runs SET status='Interrupted',ended=MAX(started,?),summary='PulseBench closed before this run finished.' WHERE status='Running'",(db.execute('SELECT MAX(ts) FROM samples').fetchone()[0] or time.time(),))
    db.commit()

def batch_save(db,uid,status,summary,log,started,ended):
    db.execute('UPDATE benchmark_runs SET status=?,summary=?,log=?,started=?,ended=? WHERE id=?',
               (status,summary,log,started,ended,uid));db.commit()

def coverage(db,start,end):
    count=0
    previous=start
    gap=0
    for stamp, in db.execute('SELECT ts FROM samples WHERE ts BETWEEN ? AND ? ORDER BY ts',(start,end)):
        gap=max(gap,stamp-previous)
        previous=stamp
        count+=1
    gap=max(gap,end-previous)
    note=f'{end-start:.1f} s run · {count} sensor readings · longest gap {gap:.1f} s'
    if count<2:note+=' · too few readings to show a trend'
    return note

class Benchmarks(QWidget):
    finished=Signal(object)
    def __init__(self,window,base):
        super().__init__()
        self.window=window;self.db=window.db;self.base=base;self.thread=None;self.cancelled=None;self.start_time=0
        create_run_schema(self.db)
        col=QVBoxLayout(self);col.setContentsMargins(12,17,12,20);col.setSpacing(6)
        header=QLabel('Benchmarks');header.setObjectName('brand');col.addWidget(header)
        description=self.description=QLabel();self.refresh_units()
        description.setWordWrap(True);description.setObjectName('sub');col.addWidget(description)
        col.addSpacing(8)
        controls=QHBoxLayout()
        self.profile=QComboBox()
        self.profile.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon);self.profile.setMinimumContentsLength(10)
        for k,(title,_,__,___) in PROFILES.items():self.profile.addItem(title,k)
        for key,(title,_) in PROBES.items():self.profile.addItem(title,key)
        self.profile.currentIndexChanged.connect(self.describe)
        controls.addWidget(self.profile,1)
        self.reps=QComboBox();self.reps.addItem('1 pass',1);self.reps.addItem('3 passes',3);controls.addWidget(self.reps)
        self.run_btn=role(QPushButton('Run benchmark'));self.run_btn.clicked.connect(self.start)
        controls.addWidget(self.run_btn)
        self.stop_btn=QPushButton('Stop');self.stop_btn.setEnabled(False);self.stop_btn.clicked.connect(self.stop)
        controls.addWidget(self.stop_btn)
        self.catalog_btn=QPushButton('Phoronix catalog…');self.catalog_btn.clicked.connect(self.open_catalog)
        controls.addWidget(self.catalog_btn);col.addLayout(controls)
        self.desc=QLabel();self.desc.setWordWrap(True);col.addWidget(self.desc)
        self.fan_tag=QCheckBox('Tag next run with manually applied fan draft');options=QHBoxLayout();options.addWidget(self.fan_tag);options.addStretch();col.addLayout(options)
        self.calibrate=QPushButton('Calibrate…')
        self.calibrate.clicked.connect(lambda:self.window.capture.calibrate())
        options.addWidget(self.calibrate)
        self.fan_tag.setToolTip('Only records the points you confirm. It will never apply them.')
        self.live=QLabel('Ready for a short CPU test. Select Smallpt and click Run benchmark. Tests never run automatically.');self.live.setObjectName('details');self.live.setTextFormat(Qt.PlainText)
        self.live.setWordWrap(True);self.live.setMinimumHeight(54);col.addWidget(self.live)
        self.progress=QProgressBar();self.progress.setRange(0,0);self.progress.setTextVisible(False);self.progress.setFixedHeight(5);self.progress.hide();col.addWidget(self.progress)
        col.addSpacing(10)
        title=QLabel('RECORDED RUNS');title.setObjectName('section');col.addWidget(title)
        self.saved=QComboBox();self.saved.setPlaceholderText('No completed runs yet');self.saved.currentIndexChanged.connect(self.show_result);col.addWidget(self.saved)
        self.result=QLabel();self.result.setTextFormat(Qt.PlainText)
        self.result.setWordWrap(True);self.result.setObjectName('details');self.result.setMinimumHeight(60);col.addWidget(self.result)
        actions=QHBoxLayout()
        self.trace_btn=QPushButton('Timeline');self.trace_btn.clicked.connect(self.trace);actions.addWidget(self.trace_btn)
        self.traffic=QPushButton('Traffic…');self.traffic.clicked.connect(self.traffic_trace);actions.addWidget(self.traffic)
        self.csv_btn=QPushButton('Export CSV');self.csv_btn.clicked.connect(self.export_csv);actions.addWidget(self.csv_btn)
        self.log_btn=QPushButton('Open log');self.log_btn.clicked.connect(self.open_log);actions.addWidget(self.log_btn)
        self.compare_btn=QPushButton('Compare…');self.compare_btn.clicked.connect(self.compare)
        actions.addWidget(self.compare_btn);actions.addStretch();col.addLayout(actions)
        self.manage_btn=QPushButton('Manage downloaded tests…');self.manage_btn.clicked.connect(self.manage)
        self.temps=QPushButton("Temperature summary…");self.temps.clicked.connect(self.show_temperatures)
        extra=QHBoxLayout();extra.addWidget(self.temps);extra.addWidget(self.manage_btn);
        guide=QPushButton('Suggest a case-fan curve…');guide.clicked.connect(self.fan_advice);extra.addWidget(guide);extra.addStretch();col.addLayout(extra);col.addStretch()
        self.finished.connect(self.on_finished)
        self.tick=QTimer(self);self.tick.setInterval(500);self.tick.timeout.connect(self.update_status)
        self.full_bundle=(bundle_dir()/'php').is_file() and (bundle_dir()/'pts/phoronix-test-suite').is_file()
        if not self.full_bundle:
            self.live.setText('This build omits the Phoronix catalog and CPU renders. Choose an available quick probe or use the full installer.')
            self.catalog_btn.setToolTip('Requires the optional benchmark bundle. See BUILD.md.')
            if probe_path('memory').is_file():
                self.profile.setCurrentIndex(self.profile.findData('memory'))
        self.describe();self.refresh_runs()

    def refresh_units(self):
        self.description.setText(f'Local tests · choose a component and pass count. Short probes stop at {tu.absolute(80):g} {tu.symbol()} or on missing required sensors.')

    def describe(self):
        k=self.profile.currentData()
        if k not in PROBES and k not in PROFILES:return
        desc=PROBES[k][1] if k in PROBES else PROFILES[k][3]+' · CPU only'
        ready=probe_path(k).is_file() if k in PROBES else self.full_bundle
        if not ready:
            desc=('Build local probes with bash build_probes.sh .build/probes or install the desktop build.' if k in PROBES
                  else 'Requires the optional Phoronix benchmark bundle. See BUILD.md.')
        self.desc.setText(desc)
        if not self.stop_btn.isEnabled():
            self.catalog_btn.setEnabled(self.full_bundle)
            self.run_btn.setEnabled(ready)

    def open_catalog(self):
        if self.busy():return
        dlg=Catalog(self,self.base)
        if dlg.exec() and dlg.choice:
            ident,report=dlg.choice
            self.launch(ident,None,True,report)

    def manage(self):
        if not self.busy():ManageTests(self,self.base/'phoronix'/REV).exec()

    def start(self):
        self.launch(self.profile.currentData(),self.reps.currentData(),False)

    def launch(self,name,rep,is_catalog,report=None):
        if self.thread and self.thread.is_alive():return
        if self.window.paused:
            QMessageBox.information(self,'Recording paused','Resume recording on the Timeline tab before starting a benchmark.');return
        context=run_context()
        from resources import models,cardwire
        context['adapters']=models()
        mode,devices=cardwire()
        if devices:
            self.window.cardwire=devices
            context['gpu_mode']=mode
            context['gpu_roles']={k:{name:v.get(name) for name in ('discrete','virtual_gpu','blocked')} for k,v in devices.items()}
            context['gpu_default']=[addr for addr,d in devices.items() if d.get('default')]
            context['gpu_blocked']=[addr for addr,d in devices.items() if d.get('blocked')]
        if self.fan_tag.isChecked():
            draft=confirm_tag(self,self.db)
            if draft is None:return
            context['Fan curve']=curve_text(draft)
            context['fan_curve_snapshot']=draft
            self.fan_tag.setChecked(False)
        context['Recording interval (s)']=self.window.period
        now=time.time()
        with self.db:
            uid=self.db.execute("INSERT INTO benchmark_runs (profile,started,ended,status,summary,log,context) VALUES (?,?,NULL,'Running','','',?)",(name,now,json.dumps(context))).lastrowid
        if self.window.collector:
            self.window.collector.sample_now()
        self.calibrate.setEnabled(False)
        self.active_id=uid;self.start_time=now;self.cancelled=threading.Event()
        self.run_btn.setEnabled(False);self.profile.setEnabled(False);self.reps.setEnabled(False);self.catalog_btn.setEnabled(False);self.manage_btn.setEnabled(False)
        self.stop_btn.setEnabled(True);self.progress.show()
        self.window.focus_run_id=uid;self.tick.start();self.update_status();self.refresh_runs(uid)
        def work():
            try: out=run_probe(name,rep,self.base,self.cancelled) if name in PROBES and not is_catalog else run(name,rep,self.base,uid,self.cancelled,catalog=is_catalog,preflight=report)
            except Exception as e: out=('Failed',str(e),'',now)
            self.finished.emit((uid,*out,time.time()))
        self.thread=threading.Thread(target=work,daemon=True);self.thread.start()

    def update_status(self):
        sec=max(0,int(time.time()-self.start_time))
        note='Stopping…' if self.cancelled and self.cancelled.is_set() else f'Benchmark active · recording every {self.window.period} s'
        self.live.setText(f'{note}\nElapsed: {sec//60}:{sec%60:02}')

    def stop(self):
        if self.cancelled:self.cancelled.set();self.stop_btn.setEnabled(False);self.update_status()

    def busy(self):return self.run_btn.isEnabled()==False and self.thread is not None

    def on_finished(self,payload):
        self.calibrate.setEnabled(True)
        batch_save(self.db,*payload)
        _,status,summary,_,_,_=payload
        self.tick.stop();self.progress.hide();self.stop_btn.setEnabled(False)
        for control in (self.run_btn,self.profile,self.reps,self.catalog_btn,self.manage_btn):control.setEnabled(True)
        self.thread=None
        self.describe()
        if summary.startswith('{'):summary='See recorded results below'
        self.live.setText(f'{status} · {summary}')
        if self.window.pending_background_pause and not self.window.capture.active and not self.window.paused:
            self.window.pending_background_pause=False;self.window.toggle_record()
        self.refresh_runs(payload[0]);self.window.refresh(True)

    def refresh_runs(self,selected=None):
        uid=selected or self.saved.currentData()
        self.saved.blockSignals(True);self.saved.clear()
        for identifier,k,stamp,status in self.db.execute('SELECT id,profile,started,status FROM benchmark_runs ORDER BY id DESC'):
            h=stamp_text(stamp,False)
            self.saved.addItem(f'{h}  ·  {PROFILES.get(k,PROBES.get(k,(k,)))[0]}  ·  {status}',identifier)
        if self.saved.findData(uid)>=0:self.saved.setCurrentIndex(self.saved.findData(uid))
        elif self.saved.count():self.saved.setCurrentIndex(0)
        self.saved.blockSignals(False);self.show_result()

    def row(self):
        uid=self.saved.currentData()
        return self.db.execute('SELECT id,profile,started,ended,status,summary,log FROM benchmark_runs WHERE id=?',(uid,)).fetchone() if uid else None

    def show_result(self):
        row=self.row()
        result=(row[4]+' · '+probe_result(self.db,row)).rstrip(' ·') if row else 'Completed runs, scores, and timeline links will show up here.'
        if row:
            ctx=self.decode_context(self.db.execute('SELECT context FROM benchmark_runs WHERE id=?',(row[0],)).fetchone()[0])
            if ctx.get('adapters'):
                from resources import run_graphics,describe_activity
                default=ctx.get('gpu_default',[])
                result+='\nAdapters · '+', '.join(name+(' (default)' if addr in default else '') for addr,name in ctx['adapters'].items())
                if ctx.get('gpu_mode'):result+=' · '+ctx['gpu_mode']
                if row[3]:
                    active=run_graphics(self.db,row[2],row[3])
                    if active:result+='\nConcurrent GPU activity · '+' / '.join(describe_activity(active,ctx.get('gpu_roles',{}),ctx['adapters'])[:3])
            if ctx.get('Fan curve'):result+='\nFan curve (user-reported): '+ctx['Fan curve']
            if row[3] is not None:
                result+='\n'+coverage(self.db,row[2],row[3])
                if 'Recording interval (s)' in ctx:result+=f" · requested {ctx['Recording interval (s)']} s"
        self.result.setText(result)
        self.traffic.setEnabled(bool(row and row[3]))
        self.trace_btn.setEnabled(bool(row))
        self.csv_btn.setEnabled(bool(row and row[3]))
        self.temps.setEnabled(bool(row and row[3] is not None))
        self.log_btn.setEnabled(bool(row and row[6] and Path(row[6]).is_file()))
        self.compare_btn.setEnabled(bool(row and row[4] in COMPARABLE and self.result_xml(row).is_file()))

    def fan_advice(self):
        from fanadvice_ui import FanAdvice
        FanAdvice(self).exec()

    def show_temperatures(self):
        row=self.row()
        if row and row[3] is not None: TemperatureSummary(self,self.db,row[2],row[3]).exec()

    def result_xml(self,row):
        return self.base/'phoronix'/REV/'test-results'/f'pulsebench-{row[0]}'/'composite.xml'

    @staticmethod
    def decode_context(raw):
        try:
            value=json.loads(raw)
            return {k:v for k,v in value.items() if isinstance(v,str)} if isinstance(value,dict) else {}
        except (ValueError,TypeError):return {}

    def compare(self):
        row=self.row()
        if not row or row[4] not in COMPARABLE:return
        p=self.result_xml(row)
        try:
            scores=xml_file(p)
            if not scores:raise ValueError('This run has no numerical Phoronix results.')
        except (OSError,ValueError,SyntaxError) as exc:
            QMessageBox.warning(self,'Cannot compare this run',str(exc));return
        raw=self.db.execute("SELECT context FROM benchmark_runs WHERE id=?",(row[0],)).fetchone()[0]
        candidates=[]
        for uid,profile,stamp,ref_context in self.db.execute(
                "SELECT id,profile,started,context FROM benchmark_runs WHERE id!=? AND status IN (?,?) ORDER BY started DESC",
                (row[0],*COMPARABLE)):
            ref=self.result_xml((uid,))
            if ref.is_file():
                when=stamp_text(stamp,False,True)
                title=PROFILES.get(profile,(profile,))[0]
                candidates.append((f'#{uid} · {when} · {title}',ref,self.decode_context(ref_context)))
        Compare(self,scores,p,candidates,self.decode_context(raw)).exec()

    def traffic_trace(self):
        from traffic_view import pick
        row=self.row()
        if row and row[3] and pick(self.window,row[2],row[3]):self.trace()

    def trace(self):
        row=self.row()
        if row:self.window.focus_run(row[0],row[2],row[3] or time.time())

    def open_log(self):
        row=self.row()
        if row and row[6] and Path(row[6]).is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(row[6]))

    def export_csv(self):
        row=self.row()
        if not row or not row[3]:return
        path,_=QFileDialog.getSaveFileName(self,'Export run CSV',self.window.export_name('PulseBench-run-'+str(row[0])+'.csv'),'CSV files (*.csv)')
        if not path:return
        try:
            count=write_csv(self.db,row,Path(path))
            self.live.setText(f'Exported {count} recorded snapshots. Missing readings remain blank.')
        except OSError as e: QMessageBox.warning(self,'Export failed',str(e))

def write_csv(db,row,path):
    start,end=row[2]-PERIOD*2,row[3]+PERIOD*2
    keys=sorted({k for _,d in iter_history(db,start,end) for k in d})
    count=0
    tag=''
    if 'context' in {x[1] for x in db.execute('PRAGMA table_info(benchmark_runs)')}:
        val=db.execute('SELECT context FROM benchmark_runs WHERE id=?',(row[0],)).fetchone()
        if val:tag=Benchmarks.decode_context(val[0]).get('Fan curve','')
    with path.open('w',encoding='utf-8',newline='') as f:
        w=csv.writer(f); w.writerow(['Timestamp UTC','Phase',*keys]+(['Fan curve (user-reported)'] if tag else []))
        for ts,data in iter_history(db,start,end):
            count+=1
            phase='Before benchmark' if ts<row[2] else 'Benchmark' if ts<=row[3] else 'After benchmark'
            w.writerow([datetime.fromtimestamp(ts,timezone.utc).isoformat(timespec='milliseconds'),phase,*(data.get(k,'') for k in keys)]+(['User-reported: '+tag] if tag else []))
    return count
