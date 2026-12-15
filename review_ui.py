# SPDX-License-Identifier: GPL-3.0-or-later
"""Local history review panels. Analysis runs with a separate read-only connection."""
import html,json,sqlite3,threading,time
from pathlib import Path
from contextlib import closing
from PySide6.QtCore import Signal,Qt
from PySide6.QtWidgets import (QWidget,QLabel,QPushButton,QComboBox,QHBoxLayout,
    QVBoxLayout,QTextBrowser,QSizePolicy)
import session_report as sr
from session_ui import Graphs
from PySide6.QtCore import QTimer
import knowledge,temp_units as tu
import findings,auto_frames,traffic_view,game_protection
from PySide6.QtWidgets import QMessageBox
from theme import role
from PySide6.QtWidgets import QTabWidget
from equations import Analysis
from measure_ui import Measurements,METHODS


def box():
    b=QComboBox()
    b.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    b.setMinimumContentsLength(10)
    return b

class Review(QWidget):
    ready=Signal(object)
    completed=Signal(object)
    def __init__(self,w,gaming=False):
        super().__init__()
        self.w=w
        self.gaming=gaming
        self.serial=0
        self.path=w.db.execute('pragma database_list').fetchone()[2]
        layout=QVBoxLayout(self)
        layout.setContentsMargins(20,16,20,14)
        row=QHBoxLayout()
        title=QLabel('Gaming' if gaming else 'Insights')
        title.setObjectName('brand')
        row.addWidget(title)
        row.addStretch()
        self.refresh_button=role(QPushButton('Refresh'))
        self.refresh_button.clicked.connect(self.reload)
        row.addWidget(self.refresh_button)
        if gaming:
            self.protect=QPushButton('Protect session')
            self.protect.setEnabled(False)
            self.protect.clicked.connect(self.toggle_protection)
            row.addWidget(self.protect)
        layout.addLayout(row)
        self.note=QLabel()
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        row=QHBoxLayout()
        self.range=box()
        row.addWidget(self.range,2)
        self.before=box()
        self.app=box()
        if gaming:
            row.addWidget(self.before,2)
            row.addWidget(self.app,1)
        else:
            for name,seconds in [('Latest hour',3600),('Latest 24 hours',86400),('Last 7 days',604800),('Last 30 days',2592000),('All matching history',-1),('Timeline selection',0)]:
                self.range.addItem(name,seconds)
        layout.addLayout(row)
        self.report=QTextBrowser()
        self.report.setOpenLinks(False)
        self.pages=QTabWidget()
        self.measure=Measurements(gaming)
        self.measure.changed.connect(self.run)
        self.pages.addTab(self.report,'Findings')
        self.pages.addTab(self.measure,'Measurements')
        methods=QTextBrowser()
        methods.setHtml(METHODS+knowledge.METHODS)
        self.pages.addTab(methods,'Equations')
        hardware=QWidget()
        panel=QVBoxLayout(hardware)
        controls=QHBoxLayout()
        controls.addWidget(QLabel('Quieter trial target'))
        self.target=tu.spin()
        self.target.setRange(55,95)
        self.target.setValue(80)
        controls.addWidget(self.target)
        controls.addStretch()
        profiles=QPushButton('Fan profiles…')
        profiles.clicked.connect(lambda:w.cooling.profiles())
        controls.addWidget(profiles)
        panel.addLayout(controls)
        self.hardware=QTextBrowser()
        panel.addWidget(self.hardware)
        self.data=None
        self.target.valueChanged.connect(self.show_hardware)
        self.pages.addTab(hardware,'Hardware && cooling')
        if gaming:
            self.graphs=Graphs(w.db)
            self.pages.addTab(self.graphs,'Session graphs')
            self.recent={}
            self.pending=set()
            self.completed.connect(self.receive,Qt.QueuedConnection)
            if not getattr(w,'testing',False) and self.path:
                self.poll=QTimer(self)
                self.poll.timeout.connect(self.finish_sessions)
                self.poll.start(30000)
                QTimer.singleShot(5000,self,self.finish_sessions)
        layout.addWidget(self.pages,1)
        bottom=QHBoxLayout()
        self.view=QPushButton('Open timeline')
        self.view.clicked.connect(self.timeline)
        bottom.addWidget(self.view)
        if gaming:
            graphs=QPushButton('Load graphs')
            graphs.clicked.connect(self.open_graphs)
            self.pages.tabBarClicked.connect(self.check_tab)
            self.graphs.choice.activated.connect(self.check_layout)
            bottom.addWidget(graphs)
        for text,action in ([('MangoHud logs…',w.capture.open_game_log),('Setup…',w.hardware_setup)] if gaming else
                            [('Cooling',lambda:w.tabs.setCurrentWidget(w.cooling)),('Processes…',w.settings.process_settings)]):
            btn=QPushButton(text);btn.clicked.connect(action);bottom.addWidget(btn)
        bottom.addStretch()
        layout.addLayout(bottom)
        self.range.currentIndexChanged.connect(self.selected)
        self.app.currentIndexChanged.connect(self.run)
        self.before.currentIndexChanged.connect(self.run)
        self.ready.connect(self.display,Qt.QueuedConnection)

    def open_graphs(self):
        if self.range.currentData() is None:
            import setup_actions
            setup_actions.offer_missing(self,self.w,'games')
            self.reload()
        else:self.pages.setCurrentWidget(self.graphs)

    def check_tab(self,index):
        import setup_actions
        if self.gaming and self.pages.widget(index)==self.graphs and self.range.currentData() is None:
            self.open_graphs()
        if self.pages.tabText(index).startswith('Hardware') and self.w.period>5:
            setup_actions.attempt(self,self.w,setup_actions.local_period)

    def check_layout(self,*_):
        if self.graphs.choice.currentText()=='Traffic' and self.graphs.reports:
            import setup_actions
            d=self.graphs.reports[0]
            if not any(row[10]!=None or row[12]!=None for row in d['rows']):
                setup_actions.offer_missing(self,self.w,'network')

    def finish_sessions(self):
        # Keep only two completed reports in memory. Never write a second history.
        if self.pending:return
        try:
            latest=self.w.db.execute('SELECT max(bucket) FROM game_frames').fetchone()[0]
            if not latest:
                self.recent.clear()
                self.finished=None
                return
            if time.time()-latest<121 or latest==getattr(self,'finished',None):return
            sessions=sorted(auto_frames.sessions(self.w.db),key=lambda s:s[2],reverse=True)[:2]
        except sqlite3.Error:return
        if not sessions:return
        self.finished=latest
        units=tu.fahrenheit
        def worker():
            result={}
            try:
                with closing(sqlite3.connect(Path(self.path).as_uri()+'?mode=ro',uri=True)) as reader:
                    reader.execute('BEGIN')
                    for item in sessions:
                        try:result[item]=sr.build(reader,item)
                        except (ValueError,sqlite3.Error):continue
            finally:
                try:self.completed.emit((units,result))
                except RuntimeError:pass
        self.pending.add(latest)
        threading.Thread(target=worker,daemon=True).start()

    def receive(self,payload):
        self.pending.clear()
        self.recent=payload[1] if payload[0]==tu.fahrenheit else {}
        self.cached_units=payload[0]
        if self.isVisible() and self.recent:
            current=self.range.currentData()
            if not current or (current[0]==next(iter(self.recent))[0] and current[1]==next(iter(self.recent))[1] and current not in self.recent):
                self.reload()
            else:self.refresh_button.setText('Refresh · report ready')

    def showEvent(self,event):
        super().showEvent(event)
        self.reload()

    def hideEvent(self,event):
        self.serial+=1
        super().hideEvent(event)

    def reload(self):
        if self.gaming:
            self.refresh_button.setText('Refresh')
            prior=self.range.currentData()
            self.range.blockSignals(True)
            self.range.clear()
            titles=sr.titles()
            self.sessions=sorted(auto_frames.sessions(self.w.db),key=lambda x:x[2],reverse=True)
            self.recent={k:v for k,v in self.recent.items() if k in self.sessions}
            for game,a,b in self.sessions:
                name=titles.get(str(game),f'Steam {game}')
                self.range.addItem(f'{name} · {findings.when(a)} · {(b-a)/60:.1f} min',(game,a,b))
            if prior and prior in self.sessions:self.range.setCurrentIndex(self.sessions.index(prior))
            self.range.blockSignals(False)
        self.selected()

    def toggle_protection(self):
        item=self.range.currentData()
        if not item:return
        protect=not game_protection.pinned(self.w.db,item)
        note=('Keep this session, its FPS, hardware and app history through automatic and manual background cleanup. '
              'Protected history can exceed the storage target.' if protect else
              'Allow background cleanup to delete this session, including its FPS and app history. '
              'Automatic cleanup may apply on the next reading.')
        if QMessageBox.question(self,'Change game protection?',sr.title(item)+'\n\n'+note,
                QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)!=QMessageBox.Yes:return
        try:game_protection.change(self.w.db,item,protect)
        except (ValueError,sqlite3.Error) as exc:
            QMessageBox.warning(self,'Could not update protection',str(exc))
        self.reload()

    def selected(self,*_):
        if self.gaming:
            item=self.range.currentData()
            self.protect.setEnabled(bool(item))
            locked=item and game_protection.pinned(self.w.db,item)
            self.protect.setText('Protected · unprotect…' if locked else 'Protect session')
            self.protect.setToolTip('Keep the selected game and its sensor and traffic history during cleanup.')
            for b in (self.app,self.before):
                b.blockSignals(True);b.clear()
            self.before.addItem('No comparison',None)
            self.app.addItem('All tracked apps',None)
            if item:
                game,start,end=item
                for i,x in enumerate(self.sessions):
                    if x!=item:self.before.addItem('vs '+self.range.itemText(i),x)
                for name in sorted(traffic_view.choices(self.w.db,start,end)):
                    self.app.addItem(name,name)
            for b in (self.app,self.before):b.blockSignals(False)
        self.run()

    def run(self,*_):
        self.data=None
        if self.gaming:self.graphs.load([])
        self.target.update_units()
        self.hardware.setPlainText('Waiting for matching records…')
        self.serial+=1
        serial=self.serial
        self.view.setEnabled(False)
        reference=self.measure.ref.currentData()
        self.measure.table.setRowCount(0)
        self.measure.setEnabled(False)
        session=self.range.currentData() if self.gaming else None
        comparison=self.before.currentData()
        app=self.app.currentData()
        if self.gaming and not session:
            self.pages.setCurrentIndex(0)
            self.note.setText('No automatic Steam sessions yet.')
            import setup_actions
            needs=setup_actions.game_needs(self.w)
            self.report.setPlainText((needs[0][1]+' Select Load graphs to review the change. ' if needs else 'Launch a configured Steam game to collect frames. ')+'You can also import a MangoHud log.')
            return
        if session:start,end=session[1:]
        elif self.range.currentData():
            end=self.w.db.execute('SELECT max(ts) FROM samples').fetchone()[0] or time.time()
            start=end-self.range.currentData() if self.range.currentData()>0 else self.w.db.execute('SELECT min(ts) FROM samples').fetchone()[0] or end
        else:start,end=self.w.end-self.w.span,self.w.end
        self.span=start,end
        self.note.setText(f'Calculating…   {findings.when(start)} – {findings.when(end)}   ·   Local estimates. Sample counts describe coverage, not causality.')
        self.report.setPlainText('Reading local evidence…')
        cached=self.recent if self.gaming and not app and getattr(self,'cached_units',None)==tu.fahrenheit else {}
        def work():
            db=None
            analysis=Analysis(reference)
            try:
                db=sqlite3.connect(Path(self.path).as_uri()+'?mode=ro',uri=True)
                db.execute('BEGIN')
                lines=findings.analyze(db,start,end,session,app,lambda:serial!=self.serial,analysis)
                if session and serial==self.serial:
                    result=cached.get(session) or sr.build(db,session,app,lambda:serial!=self.serial)
                    reports=[result]
                    result=dict(result,notes=result['notes']+lines[1:])
                    # Only add the derived event findings once.
                    lines[1:1]=[s for s in reports[0]['notes'] if s.startswith(('GPU hotspot · median','GPU memory · median','Possible menu','Wine traffic ·')) or (len(s)>8 and s[2]==':' and s[5]==':')]
                    reports[0]=result
                    if comparison:
                        try:
                            from hardware_profiles import check_trial
                            check_trial(db,comparison[1],comparison[2]-.001)
                            second=cached.get(comparison) or sr.build(db,comparison,app,lambda:serial!=self.serial)
                            reports.append(second)
                            text=sr.compare(result,second)
                            lines.insert(1,text)
                            result['notes'].append(text)
                            if session[0]==comparison[0]:lines.insert(1,findings.comparison(db,session,comparison))
                            else:lines.insert(1,'Different titles · compare cooling conditions only. Frame rates are workload specific.')
                        except ValueError as e:lines.insert(1,str(e))
                    analysis.reports=reports
            except Exception as e:lines=[str(e)];analysis=None
            finally:
                if db:db.close()
            if serial==self.serial:
                try:self.ready.emit((serial,lines,analysis))
                except RuntimeError:pass
        if self.path:threading.Thread(target=work,daemon=True).start()

    def display(self,payload):
        if payload[0]!=self.serial:return
        self.note.setText(self.note.text().removeprefix('Calculating…   '))
        self.view.setEnabled(True)
        if payload[2] is not None:
            if self.gaming:self.graphs.load(getattr(payload[2],'reports',[]))
            self.data=payload[2].hardware
            self.show_hardware()
            self.measure.fill(payload[2])
            self.measure.setEnabled(True)
        else:self.pages.setCurrentIndex(0)
        self.report.setHtml(self.render_lines(payload[1]))

    def show_hardware(self,*_):
        if self.data is not None:
            self.hardware.setHtml(self.render_lines(knowledge.report(self.data,self.target.value())))

    @staticmethod
    def render_lines(lines):
        text=[]
        for line in lines:
            label,sep,value=line.partition(' · ')
            text.append('<p><b style="color:#72e4c4">'+html.escape(label)+'</b> '+html.escape(sep+value)+'</p>')
        return ''.join(text)

    def timeline(self):
        if self.gaming:
            self.w.clear_game_overlay()
            self.w.auto_game=self.range.currentData()[0]
            self.w.pick.setCurrentIndex(8)
            self.w.traffic_choice=(self.app.currentData(),traffic_view.BOTH,(traffic_view.RX,traffic_view.TX)) if self.app.currentData() else None
        self.w.focus_window(*self.span,False)
