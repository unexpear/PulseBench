# SPDX-License-Identifier: GPL-3.0-or-later
import temp_units as tu
"""On-demand integration checks. Status queries never start external services."""
import json,threading
from pathlib import Path
from PySide6.QtCore import Qt,Signal
from PySide6.QtWidgets import (QComboBox,QDialog,QFormLayout,QHBoxLayout,QLabel,QMessageBox,
    QPushButton,QSpinBox,QVBoxLayout,QPlainTextEdit,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView)
from cooling_sync import local_read,load_policy,MONITOR
from resources import host,cardwire,models
from timeline_views import display_names,latest_keys
from lighting import EVENTS,sdk
from theme import heading,role

def inspect_local(allow):
    apps=[]
    def running(command):return bool(host('/usr/bin/pgrep','-x',command))
    def state(found):return 'Running' if found else 'Stopped / unknown'
    def installed(found):return 'Detected' if found else 'Not detected'
    def binary(name):return Path('/usr/bin',name).is_file()
    models.cache_clear()
    mode,devices=cardwire() if binary('cardwire') else ('',{})
    apps.append(('Cardwire',installed(binary('cardwire')),state(running('cardwired')),'Read-only CLI' if devices else 'No reply'))
    cc=Path.home()/'.local/lib/coolercontrol-monitor/coolercontrold'
    active=host('/usr/bin/systemctl','--user','is-active','coolercontrol-monitor.service')=='active'
    ccstatus='Monitor only'
    if allow:
        try:ccstatus='API connected' if local_read('/handshake').get('shake') is True else 'Unexpected reply'
        except ValueError:ccstatus='API unavailable'
    apps.append(('CoolerControl',installed(cc.is_file() or binary('coolercontrold')),state(active or running('coolercontrold')),ccstatus))
    rgb=binary('openrgb') or bool(host('/usr/bin/flatpak','info','--show-ref','org.openrgb.OpenRGB'))
    apps.append(('OpenRGB',installed(rgb),state(running('openrgb')),'Use List profiles' if allow else 'Monitor only'))
    apps.append(('System Monitor',installed(binary('plasma-systemmonitor')),state(running('plasma-systemmo')),'Shared Linux sensors' if binary('plasma-systemmonitor') else 'Linux counters only'))
    details=[mode or 'Cardwire did not report a mode.']
    for addr,name in models().items():
        info=devices.get(addr,{})
        flags=[]
        if info.get('default'):flags.append('default')
        if info.get('discrete') is True:flags.append('discrete')
        if info.get('discrete') is False:flags.append('integrated' if not info.get('virtual_gpu') else 'virtual')
        if info.get('blocked'):flags.append('blocked')
        details.append(f"{name} · {addr}  {' / '.join(flags)}")
    return apps,'\n'.join(details),devices

class Integrations(QDialog):
    reply=Signal(object)
    def __init__(self,w):
        super().__init__(w);self.w=w;self.db=w.db;self.rgb=w.lighting
        self.setWindowTitle('Hardware integrations');self.resize(835,735)
        col=QVBoxLayout(self)
        heading(col,'Hardware integrations')
        self.table=QTableWidget(4,4);self.table.setHorizontalHeaderLabels(['App','Installation','Local process','Connection'])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().hide();self.table.setFixedHeight(166)
        col.addWidget(self.table)
        self.details=QPlainTextEdit();self.details.setReadOnly(True);self.details.setMaximumHeight(92)
        col.addWidget(self.details)
        row=QHBoxLayout();col.addLayout(row)
        self.scan=QPushButton('Rescan');self.scan.clicked.connect(self.check)
        permissions=QPushButton('Controller permissions…');permissions.clicked.connect(self.permissions)
        row.addWidget(self.scan);row.addWidget(permissions)
        row.addStretch()
        self.listing=QPushButton('List OpenRGB profiles');self.listing.clicked.connect(self.fetch)
        row.addWidget(self.listing)
        self.openrgb=QPushButton('OpenRGB setup…')
        self.openrgb.clicked.connect(self.launch_rgb)
        row.addWidget(self.openrgb)
        hint=QLabel('Cardwire is read-only. System Monitor and PulseBench use Linux counters independently. Lighting requires local access, the OpenRGB SDK server on localhost and existing profiles. Colors are suggested profile names.')
        hint.setWordWrap(True);col.addWidget(hint)
        self.source=QComboBox()
        self.source.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        keys=sorted(k for k in latest_keys(self.db) if k.endswith(' °C'))
        labels=display_names(keys)
        for k in keys:self.source.addItem(labels[k],k)
        self.target=tu.spin();self.target.setRange(40,105)
        cfg=self.db.execute("SELECT value FROM preferences WHERE key='rgb_profiles'").fetchone()
        self.cfg=json.loads(cfg[0]) if cfg else {}
        self.target.setValue(self.cfg.get('target',80))
        self.source.setCurrentIndex(self.source.findData(self.cfg.get('key')))
        self.source.setPlaceholderText('Choose a temperature')
        form=QFormLayout();col.addLayout(form)
        form.addRow('Lighting sensor',self.source);form.addRow('Temperature target',self.target)
        self.boxes=[]
        for event in EVENTS:
            box=QComboBox();box.setPlaceholderText('List profiles, then choose')
            box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            form.addRow(event,box);self.boxes.append(box)
        self.status=QLabel(self.rgb.message);self.status.setTextFormat(Qt.PlainText);self.status.setWordWrap(True)
        self.rgb.changed.connect(self.status.setText);col.addWidget(self.status)
        row=QHBoxLayout();col.addLayout(row)
        self.start=role(QPushButton('Enable lighting for this session…'))
        self.start.clicked.connect(self.enable)
        stop=QPushButton('Stop lighting');stop.clicked.connect(self.rgb.stop)
        close=QPushButton('Close');close.clicked.connect(self.accept)
        for b in (self.start,stop,close):row.addWidget(b)
        self.closed=False
        self.reply.connect(self.received)
        self.check()
    def launch_rgb(self):
        import setup_actions
        if setup_actions.attempt(self,self.w,setup_actions.rgb):self.check()
    def permissions(self):
        from cooling_sync_ui import CoolingSettings
        CoolingSettings(self.w).exec()
        self.check()
    def request(self,kind,worker):
        self.listing.setEnabled(False);self.scan.setEnabled(False)
        def work():
            try:result=worker()
            except Exception:result=None
            try:self.reply.emit((kind,result))
            except RuntimeError:pass
        threading.Thread(target=work,daemon=True).start()
    def check(self):
        allow=load_policy(self.db)!=MONITOR
        self.start.setEnabled(False)
        if not allow and self.rgb.active:self.rgb.stop()
        self.details.setPlainText('Checking local installation and status…')
        self.request('status',lambda:inspect_local(allow))
    def fetch(self):
        if load_policy(self.db)==MONITOR:return
        self.start.setEnabled(False)
        self.request('rgb',sdk)
    def done(self,result):
        self.closed=True
        super().done(result)
    def received(self,payload):
        if self.closed:return
        kind,data=payload
        allow=load_policy(self.db)!=MONITOR
        self.scan.setEnabled(True);self.listing.setEnabled(allow)
        self.listing.setToolTip("Query the local SDK for saved profiles." if allow else "Use Controller permissions to review local read access first.")
        if kind=='status':
            if not data:self.details.setPlainText('Could not check local applications.');return
            rows,detail,devices=data
            self.openrgb.setText('Install OpenRGB…' if rows[2][1]=='Not detected' else 'Open OpenRGB…')
            self.w.cardwire=devices
            self.details.setPlainText(detail)
            for i,row in enumerate(rows):
                for j,value in enumerate(row):
                    cell=QTableWidgetItem(value);cell.setToolTip(value);self.table.setItem(i,j,cell)
        elif allow:
            if not data:
                self.status.setText('No profiles available. Check the local SDK server and saved profiles.');return
            for i,box in enumerate(self.boxes):
                box.clear();box.addItems(data)
                old=self.cfg.get('profiles',['']*5)[i]
                box.setCurrentIndex(box.findText(old))
            self.status.setText('Connected. Assign all five profiles to enable lighting.')
            self.table.setItem(2,3,QTableWidgetItem('SDK connected'))
            self.start.setEnabled(True)
    def enable(self):
        if load_policy(self.db)==MONITOR:return
        cfg=dict(key=self.source.currentData(),target=self.target.value(),profiles=[box.currentText() for box in self.boxes])
        if not cfg['key'] or not all(cfg['profiles']):
            self.status.setText('Choose a sensor and all five profiles first.');return
        if QMessageBox.question(self,'Switch OpenRGB lighting?', 'Switch saved lighting profiles on this PC while PulseBench runs, including in the tray? The last profile remains selected after stopping. No fan or GPU settings are sent.',QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)!=QMessageBox.Yes:return
        self.cfg=cfg
        with self.db:self.db.execute("INSERT OR REPLACE INTO preferences VALUES('rgb_profiles',?)",(json.dumps(cfg),))
        self.rgb.start(cfg)
