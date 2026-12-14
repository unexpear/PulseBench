# SPDX-License-Identifier: GPL-3.0-or-later
import temp_units as tu
"""Offline fan curve worksheet. This module does not access fan controls."""
import json,sqlite3,re
from faninspect import inventory,report
from theme import heading,role
from PySide6.QtCore import Qt
from PySide6.QtGui import QIntValidator,QPainter,QPen,QColor
from PySide6.QtCore import QPointF,QRectF
from PySide6.QtWidgets import (QWidget,QScrollArea,QComboBox,QSpinBox,QCheckBox,QDialog,QFormLayout,QGridLayout,QHBoxLayout,QLabel,QLineEdit,QPlainTextEdit,QMessageBox,QPushButton,QVBoxLayout)

def check_curve(rows):
    points=[]
    for temp,duty in rows:
        temp,duty=temp.strip(),duty.strip()
        if not temp and not duty:continue
        if not re.fullmatch(r'[0-9]{1,3}(?:\.[0-9]{1,12})?',temp) or not duty.isdecimal():raise ValueError('Enter a temperature and a duty percentage for every point you use.')
        t,p=float(temp),int(duty)
        if t.is_integer():t=int(t)
        if not (0<=t<=110 and 1<=p<=100):raise ValueError('Use 0–110 °C and 1–100% in the worksheet. Fan Stop is not a curve point.')
        points.append((t,p))
    if not 2<=len(points)<=64:raise ValueError('Enter at least two and at most 64 points.')
    if any(b[0]<=a[0] or b[1]<a[1] for a,b in zip(points,points[1:])):
        raise ValueError('Temperatures must increase. Duty must stay steady or rise.')
    return points

def get_draft(db):
    try:
        row=db.execute('SELECT header,sensor,points FROM fan_plan WHERE id=1').fetchone()
        if not row:return None
        header,sensor,raw=row
        points=check_curve([(str(t),str(d)) for t,d in json.loads(raw)])
        if not header.strip() or not sensor.strip():return None
        draft={'header':header[:100],'sensor':sensor[:100],'points':points,'source':'user_confirmed_external'}
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='fan_profiles'").fetchone():
            active=db.execute('SELECT name,role,members FROM fan_profiles WHERE active=1 AND header=? AND sensor=? AND points=?',(header,sensor,raw)).fetchone()
            if active:draft.update(name=active[0],role=active[1],members=active[2])
        return draft
    except (sqlite3.Error,ValueError,TypeError,AttributeError):
        return None

def curve_text(draft):
    if not draft:return ''
    prefix=(draft['name']+' · ') if draft.get('name') else ''
    if draft.get('members',1)>1:prefix+=str(draft['members'])+' fans sharing one header · '
    return prefix+f"{draft['header']} ({draft['sensor']}): "+', '.join(f'{tu.absolute(t):g}{tu.symbol()}/{d}%' for t,d in draft['points'])

def confirm_tag(parent,db):
    draft=get_draft(db)
    if not draft:
        QMessageBox.information(parent,'No labeled fan draft','Save a fan draft with a header and a temperature source first. Uncheck the fan tag to start without it.')
        return None
    reply=QMessageBox.question(parent,'Record the fan curve used?',
        'Only confirm if you applied these points outside PulseBench and will keep them unchanged for this run.\n\n'
        +curve_text(draft)+'\n\nPulseBench will not change any fan settings.',
        QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)
    return draft if reply==QMessageBox.Yes else None

class CurvePlot(QWidget):
    def __init__(self):
        super().__init__()
        self.points=[]
        self.setMinimumSize(240,170)
        self.setAccessibleName('Temperature versus fan duty')
    def set_points(self,points):
        self.points=points
        self.update()
    def paintEvent(self,event):
        p=QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(),QColor('#111923'))
        a=QRectF(44,16,self.width()-66,self.height()-52)
        xmax=max([100]+[t for t,d in self.points])
        for v in (0,25,50,75,100):
            y=a.bottom()-v*a.height()/100
            p.setPen(QColor('#35485b'))
            p.drawLine(QPointF(a.left(),y),QPointF(a.right(),y))
            p.setPen(QColor('#adc0d1'))
            p.drawText(QRectF(0,y-10,40,20),Qt.AlignRight|Qt.AlignVCenter,f'{v}%')
        for v in (0,xmax/2,xmax):
            x=a.left()+a.width()*v/xmax
            p.drawText(QRectF(x-27,a.bottom()+6,54,24),Qt.AlignCenter,f'{tu.absolute(v):g}{tu.symbol()}')
        prev=None
        if not self.points:p.drawText(a,Qt.AlignCenter,'Enter at least two points')
        if self.points:
            p.setPen(QPen(QColor('#72e4c4'),2))
            t,d=self.points[0]
            y=a.bottom()-d*a.height()/100
            p.drawLine(QPointF(a.left(),y),QPointF(a.left()+t*a.width()/xmax,y))
            t,d=self.points[-1]
            if d==100:
                p.drawLine(QPointF(a.left()+t*a.width()/xmax,a.top()),a.topRight())
        for t,d in self.points:
            point=QPointF(a.left()+t*a.width()/xmax,a.bottom()-d*a.height()/100)
            p.setPen(QPen(QColor('#72e4c4'),2))
            if prev is not None:p.drawLine(prev,point)
            p.setBrush(QColor('#72e4c4'))
            radius=2 if len(self.points)>10 else 4
            p.drawEllipse(point,radius,radius)
            prev=point
        p.end()

def install_profiles(db):
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS fan_plan (id INTEGER PRIMARY KEY CHECK(id=1), header TEXT, sensor TEXT, points TEXT)')
        db.execute("""CREATE TABLE IF NOT EXISTS fan_profiles (
            name TEXT PRIMARY KEY COLLATE NOCASE,role TEXT,members INTEGER,header TEXT,
            sensor TEXT,points TEXT,active INTEGER DEFAULT 0)""")
        db.execute('CREATE TABLE IF NOT EXISTS fan_goals (name TEXT PRIMARY KEY COLLATE NOCASE,target INTEGER,floor INTEGER,margin INTEGER)')
        if not db.execute('SELECT 1 FROM fan_profiles LIMIT 1').fetchone():
            db.execute("""INSERT INTO fan_profiles SELECT 'Default','Case fan',1,header,sensor,points,1
                          FROM fan_plan WHERE id=1""")

class FanPlan(QDialog):
    def __init__(self,w,imported=None):
        super().__init__(w)
        self.db=w.db
        self.bench=getattr(w,"bench",None)
        install_profiles(self.db)
        self.setWindowTitle('Local fan profiles')
        self.resize(900,660)
        self.target,self.floor,self.margin=80,35,2
        col=QVBoxLayout(self)
        heading(col,'Fan curve worksheet')
        note=QLabel('Save under a new name to keep multiple drafts. Saving selects a draft for run tags. Uploading a graph leaves fans unassigned.')
        note.setWordWrap(True)
        col.addWidget(note)
        row=QHBoxLayout()
        self.saved=QComboBox()
        self.saved.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.saved.addItem('New profile…')
        row.addWidget(self.saved,1)
        self.name=QLineEdit('Default')
        self.name.setMaxLength(80)
        self.name.setAccessibleName('Local profile name')
        self.name.setPlaceholderText('Profile name')
        row.addWidget(QLabel('Save as'))
        row.addWidget(self.name,1)
        col.addLayout(row)
        tools=QHBoxLayout()
        for label,fn in [('Presets and recommendations…',self.guide),('Send to CoolerControl…',self.send),('Delete saved draft…',self.remove)]:
            btn=QPushButton(label)
            btn.clicked.connect(fn)
            tools.addWidget(btn)
        col.addLayout(tools)
        self.header=QLineEdit()
        self.sensor=QLineEdit()
        self.header.setPlaceholderText('Confirmed header or group name')
        self.sensor.setPlaceholderText('Temperature source')
        for field in (self.header,self.sensor):field.setMaxLength(100)
        self.kind=QComboBox()
        self.kind.addItems(['Case fan','CPU fan','GPU fan','Pump','Unclassified'])
        self.members=QSpinBox()
        self.members.setRange(1,64)
        self.members.setPrefix('Count  ')
        self.members.setToolTip('Number of fans on this one header. One RPM reading represents only the reporting fan.')
        self.kind.currentTextChanged.connect(self.role_changed)
        fields=QGridLayout()
        for i,(text,widget) in enumerate([('Channel',self.header),('Type',self.kind),('Source',self.sensor),('Shared group',self.members)]):
            fields.addWidget(QLabel(text),i//2,2*(i%2))
            fields.addWidget(widget,i//2,2*(i%2)+1)
        fields.setColumnStretch(1,1)
        col.addLayout(fields)
        area=QScrollArea()
        area.setWidgetResizable(True)
        area.setMinimumWidth(255)
        area.setMaximumWidth(310)
        form=QWidget()
        area.setWidget(form)
        self.grid=QGridLayout(form)
        for i,label in enumerate(('#',tu.symbol(),'Duty %')):self.grid.addWidget(QLabel(label),0,i)
        self.inputs=[]
        self.plot=CurvePlot()
        for i in range(5):self.add_row()
        center=QHBoxLayout()
        center.addWidget(area)
        center.addWidget(self.plot,1)
        col.addLayout(center,1)
        self.status=QLabel('One shared header may report only one fan speed. Use the count as a label, never as proof that every fan is spinning.')
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        col.addWidget(self.status)
        bar=QHBoxLayout()
        self.add=QPushButton('+ Point')
        self.add.clicked.connect(self.add_row)
        bar.addWidget(self.add)
        self.save=role(QPushButton('Save draft'))
        self.save.clicked.connect(self.save_plan)
        bar.addWidget(self.save)
        for text,action in [('Smooth ramp',self.smooth),('Copy points',self.copy_plan),('Detect fans…',self.detect),('Close',self.accept)]:
            b=QPushButton(text)
            b.clicked.connect(action)
            bar.addWidget(b)
        col.addLayout(bar)
        active=0
        for name,selected in self.db.execute('SELECT name,active FROM fan_profiles ORDER BY name'):
            self.saved.addItem(name)
            if selected:active=self.saved.count()-1
        self.saved.currentIndexChanged.connect(self.load_profile)
        if imported:
            label,source,points=imported
            self.name.setText(label)
            self.sensor.setText(source)
            self.kind.setCurrentText('Unclassified')
            self.fill(points)
            self.status.setText('Imported graph points only. Confirm the channel and temperature source, then save a local copy.')
        elif active:self.saved.setCurrentIndex(active)

    def guide(self):
        from curve_ui import CurveGuide
        d=CurveGuide(self)
        if d.exec()!=QDialog.Accepted or d.draft is None:return
        draft=d.draft
        self.saved.blockSignals(True)
        self.saved.setCurrentIndex(0)
        self.saved.blockSignals(False)
        self.target,self.floor,self.margin=d.target.value(),d.floor.value(),d.margin.value()
        name=draft['name']
        n=1
        while name and self.db.execute('SELECT 1 FROM fan_profiles WHERE name=?',(name,)).fetchone():
            n+=1
            name=f"{draft['name']} ({n})"
        self.name.setText(name)
        if 'sensor' in draft:self.sensor.setText(draft['sensor'])
        if 'header' in draft:
            self.header.setText(draft['header'])
            self.kind.setCurrentText(draft.get('role','Case fan'))
            self.members.setValue(draft.get('members',1))
        self.fill(draft['points'])
        self.status.setText('Review the channel, source and duty limits. Save under a unique name to keep this version.')

    def send(self):
        from cooling_sync_ui import CoolingSettings
        try:points=self.points()
        except ValueError as e:self.status.setText(str(e));return
        name,sensor=self.name.text().strip(),self.sensor.text().strip()
        if not name or not sensor:
            self.status.setText('Enter a name and temperature source first.')
            return
        d=CoolingSettings(self,dict(name=name,sensor=sensor,points=points))
        d.exec()
        d.deleteLater()

    def remove(self):
        index=self.saved.currentIndex()
        if not index:return
        name=self.saved.currentText()
        if QMessageBox.question(self,'Delete local draft?',f'Delete {name} from this PC? Recorded tags and controller graphs stay intact.',QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)!=QMessageBox.Yes:return
        with self.db:
            self.db.execute('DELETE FROM fan_plan WHERE EXISTS (SELECT 1 FROM fan_profiles WHERE active=1 AND name=?)',(name,))
            self.db.execute('DELETE FROM fan_goals WHERE name=?',(name,))
            self.db.execute('DELETE FROM fan_profiles WHERE name=?',(name,))
        self.saved.setCurrentIndex(0)
        self.saved.removeItem(index)

    def role_changed(self,text):
        if text=='Pump':self.members.setValue(1)
        self.members.setEnabled(text!='Pump')

    def add_row(self):
        if len(self.inputs)>=64:return
        i=len(self.inputs)+1
        a,b=QLineEdit(),QLineEdit()
        a.setMaxLength(16)
        b.setMaxLength(3)
        b.setValidator(QIntValidator(1,100,b))
        self.grid.addWidget(QLabel(str(i)),i,0)
        self.grid.addWidget(a,i,1)
        self.grid.addWidget(b,i,2)
        self.inputs.append((a,b))
        a.textChanged.connect(self.preview)
        b.textChanged.connect(self.preview)
        if i==64:self.add.setEnabled(False)

    def smooth(self):
        from curve_tools import smooth_points
        try:points=smooth_points(self.points())
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        self.fill(points)
        self.status.setText('Smoothed between your original points. Review the editable draft before saving. No hardware changes.')

    def preview(self):
        try:points=self.points()
        except ValueError:points=[]
        self.plot.set_points(points)

    def fill(self,points):
        if len(points)>64:raise ValueError('Too many points.')
        while len(self.inputs)<len(points):self.add_row()
        for i,(a,b) in enumerate(self.inputs):
            t,d=points[i] if i<len(points) else ('','')
            shown=str(t) if t=='' or not tu.fahrenheit else f'{tu.absolute(t):.11f}'.rstrip('0').rstrip('.')
            a.setProperty('original',t)
            a.setProperty('shown',shown)
            a.setText(shown)
            b.setText(str(d))

    def load_profile(self,index):
        row=self.db.execute('SELECT name,role,members,header,sensor,points FROM fan_profiles WHERE name=?',(self.saved.currentText(),)).fetchone() if index else None
        name,kind,count,header,sensor,raw=row or ('','Case fan',1,'','','[]')
        goal=self.db.execute('SELECT target,floor,margin FROM fan_goals WHERE name=?',(name,)).fetchone()
        self.target,self.floor,self.margin=goal or (80,35,2)
        self.name.setText(name)
        self.kind.setCurrentText(kind)
        self.members.setValue(count)
        self.header.setText(header)
        self.sensor.setText(sensor)
        try:self.fill(json.loads(raw))
        except (ValueError,TypeError,IndexError):
            self.fill([])
            self.status.setText('This profile has invalid points.')

    def detect(self):
        d=QDialog(self);d.setWindowTitle('Detected Linux fan channels');d.resize(670,470)
        col=QVBoxLayout(d);heading(col,'Detected fan channels');hint=QLabel('Read-only. This checks what Linux already exposes; it does not install drivers, test fan speeds, or change the worksheet.')
        hint.setWordWrap(True);col.addWidget(hint)
        body=QPlainTextEdit(report(inventory()));body.setReadOnly(True);col.addWidget(body,1)
        close=QPushButton('Close');close.clicked.connect(d.accept);col.addWidget(close,alignment=Qt.AlignRight)
        d.exec()

    def points(self):
        rows=[]
        for a,b in self.inputs:
            text=a.text().strip()
            if tu.fahrenheit and text:
                if not re.fullmatch(r'[0-9]{1,3}(?:\.[0-9]{1,12})?',text) or not 32<=float(text)<=230:
                    raise ValueError('Use 32–230 °F in the worksheet.')
                if text==a.property('shown'):text=str(a.property('original'))
                else:text=f'{(float(text)-32)/1.8:.10f}'.rstrip('0').rstrip('.')
            rows.append((text,b.text()))
        return check_curve(rows)
    def save_plan(self):
        try:p=self.points()
        except ValueError as e:self.status.setText(str(e));return
        name,header,sensor=(field.text().strip() for field in (self.name,self.header,self.sensor))
        if not name or not header or not sensor:
            self.status.setText('Enter a profile name, a confirmed channel and a temperature source before saving.')
            return
        if name=='New profile…':
            self.status.setText('Choose a different profile name.')
            return
        existing=self.db.execute('SELECT name FROM fan_profiles WHERE name=?',(name,)).fetchone()
        if existing and (not self.saved.currentIndex() or existing[0]!=self.saved.currentText()):
            self.status.setText('Name already in use. Choose another name or select the existing profile to edit it.')
            return
        raw=json.dumps(p)
        try:
            with self.db:
                self.db.execute('INSERT OR REPLACE INTO fan_goals VALUES(?,?,?,?)',(name,self.target,self.floor,self.margin))
                self.db.execute('UPDATE fan_profiles SET active=0')
                self.db.execute('INSERT OR REPLACE INTO fan_profiles VALUES(?,?,?,?,?,?,1)',(name,self.kind.currentText(),self.members.value(),header,sensor,raw))
                self.db.execute('INSERT OR REPLACE INTO fan_plan VALUES (1,?,?,?)',(header,sensor,raw))
        except sqlite3.Error as error:
            self.status.setText(str(error))
            return
        if not existing:self.saved.addItem(name)
        self.saved.setCurrentText(name)
        self.status.setText('Draft saved for future tags. No fans or firmware settings were changed.')
    def copy_plan(self):
        try:p=self.points()
        except ValueError as e:self.status.setText(str(e));return
        from PySide6.QtWidgets import QApplication
        summary='MANUAL DRAFT · NOT APPLIED\n'
        summary+=f'Header: {self.header.text().strip() or "not specified"}\nTemperature: {self.sensor.text().strip() or "not specified"}\n'
        summary+='\n'.join(f'{tu.absolute(t):g} {tu.symbol()} → {v}%' for t,v in p)
        QApplication.clipboard().setText(summary)
        self.status.setText('Draft copied. No fans or firmware settings were changed.')
