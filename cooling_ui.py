# SPDX-License-Identifier: GPL-3.0-or-later
import temp_units as tu
"""Cooling dashboard. Only recorded samples feed the paired temperature/RPM plot."""
import time
from cooling_analysis import show_response,temperature
from PySide6.QtCore import Qt,QTimer,QPointF,QRectF
from PySide6.QtGui import QPainter,QColor,QPen
from PySide6.QtWidgets import QWidget,QHBoxLayout,QVBoxLayout,QLabel,QComboBox,QPushButton,QDialog,QPlainTextEdit
from fanplan import FanPlan,curve_text,get_draft
from faninspect import inventory,report
from cooling_sync import load_policy,MONITOR
from cooling_sync_ui import CoolingSettings
from telemetry import history
from timeline_views import display_names,natural
from theme import role,ACCENT,MUTED,GRID,FIELD

def paired(rows,temp,fan):
    return [(v,d[fan]) for _,d in rows if fan in d and (v:=temperature(d,temp)) is not None]

class ResponsePlot(QWidget):
    def __init__(self):
        super().__init__()
        self.points=[]
        self.setMinimumHeight(145)
        self.setAccessibleName('Measured RPM against temperature')
    def paintEvent(self,event):
        p=QPainter(self)
        p.fillRect(self.rect(),QColor(FIELD))
        p.setPen(QColor(MUTED))
        if not self.points:
            p.drawText(self.rect(),Qt.AlignCenter,'Waiting for temperature and RPM in the same sample')
            p.end()
            return
        p.setRenderHint(QPainter.Antialiasing)
        a=QRectF(84,18,self.width()-120,self.height()-56)
        lo=min(x for x,_ in self.points)-1
        hi=max(x for x,_ in self.points)+1
        cap=max(100,100*(int(max(y for _,y in self.points)/100)+1))
        for i in range(5):
            y=a.bottom()-i*a.height()/4
            x=a.left()+i*a.width()/4
            p.setPen(QColor(GRID))
            p.drawLine(QPointF(a.left(),y),QPointF(a.right(),y))
            p.drawLine(QPointF(x,a.top()),QPointF(x,a.bottom()))
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(0,y-10,77,20),Qt.AlignRight|Qt.AlignVCenter,f'{cap*i/4:g} RPM')
            p.drawText(QRectF(x-35,a.bottom()+7,70,22),Qt.AlignCenter,f'{tu.absolute(lo+(hi-lo)*i/4):.1f} {tu.symbol()}')
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(ACCENT))
        for t,r in self.points:
            p.drawEllipse(QPointF(a.left()+(t-lo)*a.width()/(hi-lo),a.bottom()-r*a.height()/cap),3,3)
        p.end()

class Cooling(QWidget):
    def __init__(self,w):
        super().__init__()
        self.w=w
        self.rows=[]
        col=QVBoxLayout(self)
        col.setContentsMargins(16,12,16,12)
        tools=QHBoxLayout()
        for text,fn in [('Fan profiles…',self.profiles),('Detect fans…',self.detect),('CoolerControl…',self.controller),('Compare runs…',w.bench.fan_advice),('Stability…',lambda:show_response(self))]:
            b=QPushButton(text)
            if text=='Fan profiles…':role(b)
            b.clicked.connect(fn)
            tools.addWidget(b)
        tools.addStretch()
        col.addLayout(tools)
        self.access=QLabel()
        self.access.setObjectName('sub')
        self.access.setWordWrap(True)
        col.addWidget(self.access)
        self.draft=QLabel()
        self.draft.setTextFormat(Qt.PlainText)
        self.draft.setObjectName('details')
        self.draft.setWordWrap(True)
        col.addWidget(self.draft)
        label=QLabel('FAN RESPONSE  /  RECORDED PAIRS')
        label.setObjectName('section')
        col.addWidget(label)
        row=QHBoxLayout()
        self.temp=QComboBox()
        self.fan=QComboBox()
        self.span=QComboBox()
        for text,seconds in [('Last 15 min',900),('Last hour',3600)]:self.span.addItem(text,seconds)
        for box,name in [(self.temp,'Temperature'),(self.fan,'Fan RPM')]:
            box.setAccessibleName(name)
            box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            box.setMinimumContentsLength(8)
            box.currentIndexChanged.connect(self.draw)
            row.addWidget(box,1)
        row.addWidget(self.span)
        col.addLayout(row)
        self.plot=ResponsePlot()
        col.addWidget(self.plot,1)
        self.stats=QLabel()
        self.stats.setWordWrap(True)
        col.addWidget(self.stats)
        note=QLabel('Each dot pairs two readings from one snapshot. A shared header may report just one fan. Selecting a temperature does not establish what controls the fan.')
        note.setWordWrap(True)
        note.setObjectName('sub')
        col.addWidget(note)
        self.span.currentIndexChanged.connect(self.reload)
        self.timer=QTimer(self)
        self.timer.timeout.connect(self.reload)

    def showEvent(self,event):
        super().showEvent(event)
        self.reload()
        self.timer.start(max(5000,self.w.period*1000))

    def hideEvent(self,event):
        self.timer.stop()
        super().hideEvent(event)

    def reload(self):
        self.access.setText('Monitor only  ·  Linux sensors  ·  No controller requests' if load_policy(self.w.db)==MONITOR else 'Local reads enabled  ·  Open CoolerControl to discover channels. Each assignment requires permission.')
        draft=curve_text(get_draft(self.w.db))
        self.draft.setText(('Draft for tagging  ·  '+draft[:125]+('…' if len(draft)>125 else '')) if draft else 'No saved draft yet. Open Fan profiles to draw a curve or import a graph through CoolerControl.')
        self.draft.setToolTip(draft)
        end=time.time()
        self.rows=history(self.w.db,end-self.span.currentData(),end)
        keys={k for _,d in self.rows for k in d if k.endswith((' RPM',' °C'))}
        labels=display_names(keys)
        initial=self.temp.currentData() is None
        for box,suffix in [(self.temp,' °C'),(self.fan,' RPM')]:
            old=box.currentData()
            box.blockSignals(True)
            box.clear()
            box.setPlaceholderText('No recorded '+('RPM' if suffix==' RPM' else 'temperatures'))
            for key in sorted(keys,key=lambda k:(not k.startswith('CPU '),natural(k))):
                if key.endswith(suffix):box.addItem(labels[key],key)
            if box is self.temp:
                for cpu in sorted(k for k in keys if k.startswith('CPU ') and k.endswith(' °C')):
                    for gpu in sorted(k for k in keys if k.startswith('GPU ') and k.endswith(' °C')):
                        box.addItem(f'Max · {labels[cpu]} + {labels[gpu]}',(cpu,gpu))
            if box.count():box.setCurrentIndex(max(0,box.findData(old)))
            box.blockSignals(False)
        rpm=self.fan.currentData() or ''
        if initial and rpm.startswith('GPU ['):
            prefix=rpm.split(']',1)[0]+']'
            same=[i for i in range(self.temp.count()) if str(self.temp.itemData(i)).startswith(prefix)]
            if same:self.temp.setCurrentIndex(next((i for i in same if '(edge)' in self.temp.itemData(i)),same[0]))
        self.draw()

    def draw(self):
        for box in (self.temp,self.fan):box.setToolTip(str(box.currentData() or ''))
        points=paired(self.rows,self.temp.currentData(),self.fan.currentData())
        self.plot.points=points
        self.plot.update()
        if points:
            temps,rpms=zip(*points)
            self.stats.setText(f'{len(points):,} pairs   ·   {tu.absolute(min(temps)):.1f}–{tu.absolute(max(temps)):.1f} {tu.symbol()}   ·   {min(rpms):g}–{max(rpms):g} RPM   ·   Mean {sum(rpms)/len(points):.0f} RPM')
        else:self.stats.setText('No matching samples in this time range.')

    def profiles(self):
        d=FanPlan(self.w)
        d.exec()
        d.deleteLater()
        self.reload()

    def controller(self):
        d=CoolingSettings(self.w)
        d.exec()
        d.deleteLater()
        self.reload()

    def detect(self):
        d=QDialog(self)
        d.resize(680,420)
        d.setWindowTitle('Linux fan channels')
        layout=QVBoxLayout(d)
        out=QPlainTextEdit(report(inventory()))
        out.setReadOnly(True)
        layout.addWidget(out)
        close=QPushButton('Close')
        close.clicked.connect(d.accept)
        layout.addWidget(close,0,Qt.AlignRight)
        d.exec()
        d.deleteLater()
