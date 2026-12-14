# SPDX-License-Identifier: GPL-3.0-or-later
"""On-demand local CoolerControl access. No stored tokens or background writes."""
import sqlite3,threading
from theme import heading,role
from PySide6.QtCore import Qt,QUrl,Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QComboBox,QDialog,QHBoxLayout,QLabel,QLineEdit,QPlainTextEdit,
 QPushButton,QVBoxLayout,QMessageBox,QInputDialog)
from cooling_sync import (LOCAL_URL,MANUAL,MONITOR,describe,list_hwmon,load_policy,save_policy,
    source_choices,create_graph,graph_profiles,profile_source,points_text,clean,validate_assignment,assign_profile)

class CoolingSettings(QDialog):
    response=Signal(object)
    def __init__(self,w,draft=None):
        super().__init__(w)
        self.db=w.db
        self.draft=draft
        self.generation=0
        self.running=False
        self.closed=False
        self.writing=False
        self.setWindowTitle('CoolerControl permissions')
        self.resize(825,590)
        col=QVBoxLayout(self)
        heading(col,'CoolerControl')
        self.mode=QComboBox()
        self.mode.addItem('Monitor only (default)',MONITOR)
        self.mode.addItem('Enable local reads and separately confirmed transfers',MANUAL)
        self.mode.setCurrentIndex(self.mode.findData(load_policy(self.db)))
        row=QHBoxLayout()
        row.addWidget(QLabel('Access'))
        row.addWidget(self.mode,1)
        col.addLayout(row)
        import setup_actions
        self.repair=QPushButton('Check or start CoolerControl…')
        self.repair.clicked.connect(lambda:setup_actions.attempt(self,w,setup_actions.controller_action) and self.find())
        self.repair.hide()
        col.addWidget(self.repair)
        note=QLabel('Read access checks localhost when this dialog opens. Each upload or assignment requires separate confirmation and a control token. No tokens are saved to disk.')
        note.setWordWrap(True)
        col.addWidget(note)
        self.token=QLineEdit()
        self.token.setEchoMode(QLineEdit.Password)
        self.token.setMaxLength(110)
        self.token.setPlaceholderText('Optional read-only token for this dialog')
        self.discover=QPushButton('Find channels')
        self.discover.clicked.connect(self.find)
        bar=QHBoxLayout()
        bar.addWidget(self.token,1)
        bar.addWidget(self.discover)
        col.addLayout(bar)
        self.devices=QComboBox()
        self.channels=QComboBox()
        self.graphs=QComboBox()
        for box in (self.devices,self.channels,self.graphs):
            box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.devices.currentIndexChanged.connect(self.picked)
        self.channels.currentIndexChanged.connect(self.controls)
        self.refresh=QPushButton('Read current curve')
        self.refresh.clicked.connect(self.snapshot)
        row=QHBoxLayout()
        row.addWidget(self.devices,1)
        row.addWidget(self.channels,1)
        row.addWidget(self.refresh)
        col.addLayout(row)
        row=QHBoxLayout()
        self.fetch=QPushButton('List graphs')
        self.fetch.clicked.connect(self.profiles)
        self.graphs.currentIndexChanged.connect(self.preview)
        self.import_btn=QPushButton('Import draft…')
        self.import_btn.clicked.connect(self.import_graph)
        self.assign=role(QPushButton('Assign existing profile…'),'danger')
        self.assign.clicked.connect(self.confirm_assignment)
        row.addWidget(self.fetch)
        row.addWidget(self.graphs,1)
        row.addWidget(self.import_btn)
        row.addWidget(self.assign)
        col.addLayout(row)
        self.source_sets=([],[],[])
        self.combine=QComboBox()
        self.combine.addItems(['Single temperature','Hotter of CPU and GPU'])
        self.combine.setCurrentIndex(int(bool(draft and draft['sensor'].startswith('Max · '))))
        self.gpu=QComboBox()
        self.gpu.setPlaceholderText('Select GPU temperature')
        self.gpu.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.gpu.currentIndexChanged.connect(self.controls)
        self.combine.currentIndexChanged.connect(self.fill_sources)
        self.sources=QComboBox()
        self.sources.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.sources.setPlaceholderText('Select the matching temperature source')
        self.sources.currentIndexChanged.connect(self.controls)
        self.read_sources=QPushButton('Find temperatures')
        self.read_sources.clicked.connect(self.fetch_sources)
        self.upload=QPushButton('Send new graph…')
        self.upload.clicked.connect(self.confirm_upload)
        if draft:
            desc=QLabel(f"New graph · {draft['name']} · worksheet source {draft['sensor']}. Upload leaves fans unassigned.")
            desc.setTextFormat(Qt.PlainText)
            desc.setWordWrap(True)
            col.addWidget(desc)
            row=QHBoxLayout()
            row.addWidget(self.read_sources)
            row.addWidget(self.combine)
            row.addStretch()
            row.addWidget(self.upload)
            col.addLayout(row)
            row=QHBoxLayout()
            row.addWidget(self.sources,1)
            row.addWidget(self.gpu,1)
            self.gpu.setVisible(bool(self.combine.currentIndex()))
            col.addLayout(row)
        self.out=QPlainTextEdit()
        self.out.setReadOnly(True)
        col.addWidget(self.out,1)
        actions=QHBoxLayout()
        self.open=QPushButton('Open local CoolerControl…')
        self.open.clicked.connect(self.open_controller)
        actions.addWidget(self.open)
        actions.addStretch()
        close=QPushButton('Close')
        close.clicked.connect(self.accept)
        actions.addWidget(close)
        col.addLayout(actions)
        self.mode.currentIndexChanged.connect(self.change)
        self.response.connect(self.on_response)
        self.change(save=False)

    def showEvent(self,event):
        super().showEvent(event)
        self.closed=False
        if self.manual():self.find()

    def done(self,result):
        if self.writing:return
        self.closed=True
        self.generation+=1
        self.running=False
        self.token.setText('')
        self.devices.clear()
        self.graphs.clear()
        self.out.clear()
        super().done(result)

    def manual(self):
        return not self.closed and self.mode.currentData()==MANUAL and load_policy(self.db)==MANUAL

    def change(self,*_,save=True):
        if save:
            import setup_actions
            current=load_policy(self.db)
            if current!=self.mode.currentData() and self.mode.currentData()==MANUAL:
                if not setup_actions.confirm(self,'Allow local controller connections',
                        'Monitor only currently blocks connections. Allow PulseBench to query CoolerControl and OpenRGB on this PC. This setting persists. Sending a curve, assigning a fan or switching lighting still requires separate approval. No service is started.'):
                    self.mode.blockSignals(True)
                    self.mode.setCurrentIndex(self.mode.findData(current))
                    self.mode.blockSignals(False)
                    return
            try:save_policy(self.db,self.mode.currentData())
            except sqlite3.Error:
                self.mode.blockSignals(True)
                self.mode.setCurrentIndex(0)
                self.mode.blockSignals(False)
                self.change(save=False)
                self.out.setPlainText('Cannot save controller permissions. Monitor only for this dialog.')
                return
        self.repair.hide()
        if not self.manual():
            window=self.parent()
            while window is not None and not hasattr(window,'lighting'):window=window.parent()
            if window and window.lighting.active:window.lighting.stop()
        self.generation+=1
        self.running=False
        self.token.setText('')
        self.devices.clear()
        self.graphs.clear()
        self.source_sets=([],[],[])
        self.sources.clear();self.gpu.clear()
        self.out.setPlainText('Ready to check CoolerControl on this PC.' if self.manual() else
            'Monitor only. PulseBench reads Linux sensors locally. No requests go to CoolerControl.')
        self.controls()
        if save and self.isVisible() and self.manual():self.find()

    def controls(self,*_):
        enabled=self.manual() and not self.running
        for widget in (self.token,self.discover,self.devices,self.channels,self.open,self.fetch,self.graphs):
            widget.setEnabled(enabled)
        self.read_sources.setEnabled(enabled and self.draft is not None)
        self.sources.setEnabled(enabled)
        self.combine.setEnabled(enabled)
        self.gpu.setEnabled(enabled)
        self.upload.setEnabled(enabled and self.draft is not None and bool(self.sources.currentData()) and (not self.combine.currentIndex() or bool(self.gpu.currentData())))
        self.refresh.setEnabled(enabled and bool(self.devices.currentData()))
        self.import_btn.setEnabled(enabled and bool(self.graphs.currentData()))
        can_assign=self.import_btn.isEnabled() and bool(self.channels.currentData())
        reason='Select an existing graph and a channel first.'
        if can_assign:
            try:validate_assignment(self.devices.currentData(),self.channels.currentData(),self.graphs.currentData())
            except ValueError as exc:
                can_assign=False
                reason=str(exc)
        self.assign.setEnabled(can_assign)
        self.assign.setToolTip('One-time permission required.' if can_assign else reason)
        self.mode.setEnabled(not self.writing)

    def picked(self,*_):
        self.channels.clear()
        device=self.devices.currentData()
        if device:
            for key,opt in device[2].items():
                self.channels.addItem(f"{opt['role']} · {opt['label']} ({key})",key)
            if not self.running:self.out.setPlainText('Read current curve for the selected device.')
        self.controls()

    def dispatch(self,kind,worker):
        if not self.manual() or self.running:return
        self.running=True
        self.writing=kind in ('assignment','upload')
        self.controls()
        self.out.setPlainText('Sending and verifying…' if self.writing else 'Reading local CoolerControl…')
        stamp=self.generation
        def work():
            try:value=worker();error=''
            except ValueError as exc:value=None;error=str(exc)
            except Exception:value=None;error='The local request failed. Check CoolerControl before retrying.'
            try:self.response.emit((stamp,kind,value,error))
            except RuntimeError:pass
        threading.Thread(target=work,daemon=True).start()

    def find(self):
        tok=self.token.text().strip()
        self.dispatch('devices',lambda:list_hwmon(tok))

    def profiles(self):
        tok=self.token.text().strip()
        self.dispatch('profiles',lambda:graph_profiles(tok))

    def snapshot(self):
        device=self.devices.currentData()
        if device:
            tok=self.token.text().strip()
            self.dispatch('curve',lambda:describe(device,tok))

    def preview(self,*_):
        graph=self.graphs.currentData()
        if graph:
            self.out.setPlainText(f"Source · {profile_source(graph) or 'Unavailable'}\n{points_text(graph['speed_profile'])}\n\nImport copies the points into a local draft. Assignment uses the existing controller graph and its functions.")
        self.controls()

    def import_graph(self):
        from fanplan import FanPlan,check_curve
        graph=self.graphs.currentData()
        if not graph or not self.manual() or self.running:return
        try:points=check_curve([(str(t),str(d)) for t,d in graph['speed_profile']])
        except ValueError as exc:
            self.out.setPlainText('Cannot import this graph without changing points. '+str(exc))
            return
        editor=FanPlan(self.parent(),(clean(graph.get('name'),'Imported'),profile_source(graph),points))
        editor.exec()
        editor.deleteLater()

    def fetch_sources(self):
        if not self.manual() or self.running or not self.draft:return
        self.source_sets=([],[],[])
        self.sources.clear();self.gpu.clear()
        tok=self.token.text().strip()
        self.dispatch('sources',lambda:source_choices(tok))

    def fill_sources(self,*_):
        combined=bool(self.combine.currentIndex())
        all_sources,cpus,gpus=self.source_sets
        self.gpu.setVisible(combined)
        self.sources.setPlaceholderText('Select CPU temperature' if combined else 'Select temperature source')
        for box,options in ((self.sources,cpus if combined else all_sources),(self.gpu,gpus)):
            box.clear()
            for src in options:box.addItem(src[2],src)
            box.setCurrentIndex(-1)
        if combined:
            self.out.setPlainText('Select the CPU and GPU inputs. The hotter reading drives the curve. Check which GPU and sensor you choose.' if cpus and gpus else 'Both CPU and GPU temperatures must be available. Find temperatures or choose a single input.')
        else:self.out.setPlainText('Choose the exact temperature input for this graph.' if all_sources else 'No temperature sources available.')
        self.controls()

    def confirm_upload(self):
        if not self.manual() or self.running or not self.draft or not self.upload.isEnabled():return
        source=self.sources.currentData()
        gpu=self.gpu.currentData() if self.combine.currentIndex() else None
        if not source or (self.combine.currentIndex() and not gpu):return
        name,ok=QInputDialog.getText(self,'New CoolerControl graph','Unique graph name (up to 50 characters)',text=self.draft['name'][:50])
        if not ok or not name.strip():return
        points=[list(p) for p in self.draft['points']]
        box=QMessageBox(self)
        box.setTextFormat(Qt.PlainText)
        box.setWindowTitle('Create an unassigned graph?')
        box.setText(f"Create {name.strip()} with CoolerControl’s default function. No existing graph or fan assignment will be changed.\n\nWorksheet source · {self.draft['sensor']}\nSelected source · {source[2]}\n{source[0]}\n{points_text(points)}\n\nVerify these refer to the same temperature.")
        if gpu:
            box.setText(f"Create {name.strip()} using the hotter reading. CoolerControl will create or reuse a maximum temperature sensor. The sensor may remain if graph upload fails. No fan assignment changes.\n\nWorksheet · {self.draft['sensor']}\nCPU · {source[2]}\n{source[0]}\nGPU · {gpu[2]}\n{gpu[0]}\n{points_text(points)}")
        box.setStandardButtons(QMessageBox.Ok|QMessageBox.Cancel)
        box.setDefaultButton(QMessageBox.Cancel)
        if box.exec()!=QMessageBox.Ok:return
        token,ok=QInputDialog.getText(self,'One-time permission','CoolerControl write token for this graph',QLineEdit.Password)
        if ok and token.strip() and self.manual() and source==self.sources.currentData():
            self.dispatch('upload',lambda:create_graph(name.strip(),points,source,token.strip(),confirmed=True,gpu=gpu))

    def confirm_assignment(self):
        if not self.manual() or self.running or not self.assign.isEnabled():return
        device=self.devices.currentData()
        channel=self.channels.currentData()
        profile=self.graphs.currentData()
        source=profile['temp_source']
        box=QMessageBox(self)
        box.setWindowTitle('Assign a live CoolerControl profile?')
        box.setTextFormat(Qt.PlainText)
        box.setText(f"This changes the actual controller and may persist after PulseBench closes. Verify the channel and cooling limits first.\n\n{device[1]} · {device[0]}\n{self.channels.currentText()}\nProfile: {clean(profile.get('name'))} · {profile['uid']}\nSource: {profile_source(profile)} · {source['device_uid']}\n{points_text(profile['speed_profile'])}\n\nNo local draft will be uploaded.")
        apply=box.addButton('Authorize one assignment',QMessageBox.AcceptRole)
        cancel=box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton()!=apply:return
        token,ok=QInputDialog.getText(self,'One-time control permission','CoolerControl control token for this assignment',QLineEdit.Password)
        if ok and token.strip() and self.manual():
            self.dispatch('assignment',lambda:assign_profile(device,channel,profile,token.strip(),confirmed=True))

    def on_response(self,payload):
        stamp,kind,value,error=payload
        if stamp!=self.generation or not self.manual():return
        self.running=False
        self.writing=False
        if kind=='devices':self.repair.setVisible(bool(error))
        if error:
            if kind=='devices':self.devices.clear()
            if kind=='profiles':self.graphs.clear()
            self.out.setPlainText(error+(' Check the service above or review its token.' if kind=='devices' else ''))
        elif kind=='sources':
            self.source_sets=value
            self.fill_sources()
        elif kind=='devices':
            self.devices.clear()
            for device in value:self.devices.addItem(device[1]+' · '+device[0][:8],device)
            self.out.setPlainText('Connected. Read current curve or list existing graphs.' if value else 'CoolerControl answered but reported no speed channels.')
        elif kind=='profiles':
            self.graphs.clear()
            for graph in value:self.graphs.addItem(clean(graph.get('name'),'Unnamed')+' · '+graph['uid'],graph)
            if not value:self.out.setPlainText('No graph profiles available.')
        else:self.out.setPlainText(value)
        self.controls()

    def open_controller(self):
        if self.manual():QDesktopServices.openUrl(QUrl(LOCAL_URL))
