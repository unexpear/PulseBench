# SPDX-License-Identifier: GPL-3.0-or-later
import graph_axes
"""Native synchronized session plots. Exports are generated only on request."""
import json,math,sqlite3
from datetime import datetime
from PySide6.QtCore import Qt,QPointF,QRectF,QSaveFile,QIODevice
from PySide6.QtGui import QPainter,QPixmap,QColor,QPen,QPainterPath
from PySide6.QtWidgets import (QWidget,QComboBox,QVBoxLayout,QHBoxLayout,QPushButton,
    QLabel,QScrollArea,QFileDialog,QMessageBox,QDialog,QLineEdit,QCheckBox,QGridLayout)
import session_report as sr

class Canvas(QWidget):
    def __init__(self,panel):
        super().__init__()
        self.panel=panel
        self.cache=None
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)

    def resizeEvent(self,event):
        self.cache=None

    def render_tracks(self):
        panel=self.panel
        self.cache=QPixmap(self.size())
        self.cache.fill(QColor('#101924'))
        p=QPainter(self.cache)
        p.setRenderHint(QPainter.Antialiasing)
        for col,d in enumerate(panel.reports):
            left,width=self.axis(col)
            x=lambda t:left+width*(t-panel.lo)/(panel.hi-panel.lo)
            p.setPen(QColor('#dce8f7'))
            p.drawText(QRectF(left-45,0,width+42,26),Qt.AlignVCenter,p.fontMetrics().elidedText(d['title'],Qt.ElideRight,int(width+40)))
            for j,k in enumerate(panel.keys):
                top=55+j*103
                p.fillRect(QRectF(left,top,width,69),QColor('#1b2a3d'))
                low,high=panel.limits.get(k,(0,panel.high[k]))
                p.setPen(QColor('#9bb0c6'))
                p.drawText(QPointF(left-44,top+12),f'{high:.5g}')
                p.drawText(QPointF(left-44,top+69),f'{low:.5g}')
                color=QColor(sr.COLORS[j%len(sr.COLORS)])
                p.setPen(QPen(color,1.4))
                p.drawText(QPointF(left,top-7),sr.label(k))
                p.save()
                p.setClipRect(QRectF(left,top-1,width+1,71))
                path=QPainterPath()
                gap=True
                for t in range(panel.lo,min(panel.hi+1,len(d['rows']))):
                    value=d['rows'][t][k]
                    if value is None:
                        gap=True
                        continue
                    scale=math.log1p(value)/math.log1p(high) if k in (0,1) and k not in panel.limits else (value-low)/(high-low)
                    point=QPointF(x(t),top+69*(1-scale))
                    if gap:
                        path.moveTo(point)
                        p.drawPoint(point)
                    else:path.lineTo(point)
                    gap=False
                p.drawPath(path)
                p.restore()
            p.setPen(QPen(QColor('#ff816c'),2))
            for t in d['events']:
                if panel.lo<=t<=panel.hi:p.drawLine(QPointF(x(t),51),QPointF(x(t),60))
            p.setPen(QColor('#c0d2e7'))
            for t in (panel.lo,panel.hi):
                p.drawText(QPointF(x(t)-35,self.height()-5),f'+{t} s')
        p.end()

    def axis(self,col):
        w=self.width()/len(self.panel.reports)
        return col*w+50,max(1,w-73)

    def paintEvent(self,event):
        panel=self.panel
        if not panel.reports:return
        if self.cache is None:self.render_tracks()
        p=QPainter(self)
        p.drawPixmap(0,0,self.cache)
        for col,d in enumerate(panel.reports):
            left,width=self.axis(col)
            x=left+width*(panel.cursor-panel.lo)/(panel.hi-panel.lo)
            p.setPen(QColor('#dae6f3'))
            p.drawLine(QPointF(x,52),QPointF(x,self.height()-23))
            for j,k in enumerate(panel.keys):
                v=d['rows'][panel.cursor][k] if panel.cursor<len(d['rows']) else None
                p.drawText(QRectF(left,26+103*j,width,25),Qt.AlignRight|Qt.AlignVCenter,'—' if v is None else f'{v:g}')
        p.end()

    def mouseMoveEvent(self,e):
        n=len(self.panel.reports)
        if n:
            j=int((e.position().y()-26)//103)
            if 0<=j<len(self.panel.keys):
                key=self.panel.keys[j]
                self.setToolTip(sr.label(key)+' · '+graph_axes.explain(sr.label(key))+'\nScroll to zoom time. Ctrl + scroll scales this reading. Axes sets exact limits.')
            left,width=self.axis(min(n-1,int(n*e.position().x()/self.width())))
            self.panel.move_to(round(self.panel.lo+(e.position().x()-left)*(self.panel.hi-self.panel.lo)/width))

    mousePressEvent=mouseMoveEvent

    def wheelEvent(self,e):
        panel=self.panel
        if not panel.reports:return
        full=max(1,max(len(d['rows']) for d in panel.reports)-1)
        step=.75 if e.angleDelta().y()>0 else 1.35
        j=int((e.position().y()-26)//103)
        if e.modifiers() & Qt.ControlModifier and 0<=j<len(panel.keys):
            k=panel.keys[j]
            low,high=panel.limits.get(k,(0,panel.high[k]))
            anchor=min(1,max(0,(55+j*103+69-e.position().y())/69))
            center=low+anchor*(high-low)
            if .0001<(high-low)*step<1e12:
                panel.limits[k]=(center-(center-low)*step,center+(high-center)*step)
        else:
            old=panel.hi-panel.lo
            width=min(full,max(1,round(old*step) if step<1 else math.ceil(old*step)))
            panel.lo=max(0,min(full-width,round(panel.cursor-width*(panel.cursor-panel.lo)/old)))
            panel.hi=panel.lo+width
        panel.redraw()
        e.accept()

    def keyPressEvent(self,e):
        if e.key() in (Qt.Key_Left,Qt.Key_Right):
            self.panel.move_to(self.panel.cursor+(1 if e.key()==Qt.Key_Right else -1))
        else:super().keyPressEvent(e)

class Graphs(QWidget):
    def __init__(self,db):
        super().__init__()
        self.db=db
        self.reports=[]
        self.layouts=dict(sr.PRESETS)
        with db:
            db.execute('CREATE TABLE IF NOT EXISTS report_layouts(name TEXT PRIMARY KEY,channels TEXT)')
        for name,raw in db.execute('SELECT * FROM report_layouts ORDER BY name'):
            try:keys=json.loads(raw)
            except (TypeError,ValueError):continue
            if isinstance(keys,list) and keys and all(type(k)==int and 0<=k<len(sr.LABELS) for k in keys):
                self.layouts[name]=keys
        layout=QVBoxLayout(self)
        row=QHBoxLayout()
        layout.addLayout(row)
        self.choice=QComboBox()
        self.choice.addItems(list(self.layouts))
        self.choice.currentIndexChanged.connect(self.redraw)
        self.choice.setMaximumWidth(165)
        row.addWidget(self.choice)
        for text,action in [('Axes…',self.axes),('Customize…',self.customize),('Full',lambda:self.full()),('Export HTML…',self.export)]:
            btn=QPushButton(text)
            btn.setToolTip({'Axes…':'Set elapsed seconds and Y limits shared by both games. Auto Y restores the original scales.','Full':'Restore the complete time range and automatic vertical scales.','Customize…':'Pick graphs and save them as a named layout.','Export HTML…':'Save a standalone interactive report locally. Includes hidden readings.'}[text])
            btn.clicked.connect(action)
            row.addWidget(btn)
        self.events=QComboBox()
        self.events.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.events.setMinimumContentsLength(10)
        self.events.activated.connect(self.jump)
        layout.addWidget(self.events)
        self.note=QLabel()
        self.note.setTextFormat(Qt.PlainText)
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.plot=Canvas(self)
        sc=QScrollArea()
        sc.setWidgetResizable(True)
        sc.setWidget(self.plot)
        layout.addWidget(sc,1)
        self.load([])

    def load(self,reports):
        self.limits={}
        self.reports=reports
        self.setEnabled(bool(reports))
        self.events.clear()
        self.events.addItem('Jump to slow second…')
        self.note.setText('Select a recorded game to view graphs.')
        self.plot.cache=None
        self.plot.update()
        if not reports:return
        for col,d in enumerate(reports):
            for t in d['events']:
                when=datetime.fromtimestamp(d['start']+t).strftime('%H:%M:%S')
                self.events.addItem(f'{"AB"[col]} · {when} · {d["rows"][t][0]:g} ms',(col,t))
        self.cursor=0
        self.full()

    def axes(self):
        end=max(1,max(len(d['rows']) for d in self.reports)-1)
        dialog=graph_axes.Editor(self,None,[(k,sr.label(k),(0,self.high[k])) for k in self.keys],self.limits,(self.lo,self.hi,end))
        if dialog.exec():
            self.lo,self.hi=dialog.begin.value(),dialog.end.value()
            self.limits=dialog.bounds
            self.redraw()

    def full(self,reset=True):
        if reset:self.limits.clear()
        self.lo=0
        self.hi=max(1,max(len(d['rows']) for d in self.reports)-1)
        self.events.setCurrentIndex(0)
        self.redraw()

    def jump(self,i):
        if not i:return self.full()
        col,t=self.events.itemData(i)
        self.full(False)
        self.events.setCurrentIndex(i)
        self.lo,self.hi=max(0,t-15),min(self.hi,t+15)
        self.cursor=t
        self.redraw()

    def redraw(self,*_):
        if not self.reports:return
        self.keys=self.layouts[self.choice.currentText()]
        self.high=sr.bounds(self.reports,self.keys)
        self.plot.setMinimumHeight(50+103*len(self.keys))
        self.plot.cache=None
        self.move_to(self.cursor)

    def move_to(self,t):
        self.cursor=t=min(self.hi,max(self.lo,t))
        details=[]
        for col,d in enumerate(self.reports):
            if t>=len(d['rows']):continue
            stamp=datetime.fromtimestamp(d['start']+t).strftime('%H:%M:%S')
            details.append(f'{"AB"[col]} {stamp}')
            if t in d['events']:details.append(sr.event_note(d['rows'],t,d['threshold']))
        self.note.setText(f'+{t} s   '+ '   '.join(details)+'   •   Red marks slow seconds. Auto FPS and frame time use log scales. Wine UDP can include other apps.')
        self.plot.update()

    def customize(self):
        d=QDialog(self)
        d.setWindowTitle('Save a graph layout')
        grid=QGridLayout(d)
        name=QLineEdit()
        name.setPlaceholderText('New layout name')
        name.setMaxLength(45)
        grid.addWidget(name,0,0,1,2)
        boxes=[]
        for k in range(len(sr.LABELS)):
            box=QCheckBox(sr.label(k))
            box.setToolTip(graph_axes.explain(sr.label(k)))
            box.setChecked(k in self.keys)
            boxes.append(box)
            grid.addWidget(box,k//2+1,k%2)
        save=QPushButton('Save layout')
        grid.addWidget(save,len(boxes)+1,0,1,2)
        def apply():
            key=name.text().strip()
            chosen=[k for k,box in enumerate(boxes) if box.isChecked()]
            if not key or key in self.layouts or not chosen:
                QMessageBox.warning(d,'Layout','Choose a new name and at least one graph.')
                return
            try:
                with self.db:self.db.execute('INSERT INTO report_layouts VALUES(?,?)',(key,json.dumps(chosen)))
            except sqlite3.Error as e:
                QMessageBox.warning(d,'Layout',str(e))
                return
            self.layouts[key]=chosen
            self.choice.addItem(key)
            self.choice.setCurrentText(key)
            d.accept()
        save.clicked.connect(apply)
        d.exec()

    def export(self):
        if QMessageBox.question(self,'Export session data?',
                'The offline file includes game names, dates, all report channels, traffic rates and findings, including channels hidden by the layout. Keep it private unless you intend to share this information.')!=QMessageBox.Yes:return
        path,_=QFileDialog.getSaveFileName(self,'Export offline report including game names, times, measurements and traffic','PulseBench-session.html','HTML (*.html)')
        if not path:return
        dest=QSaveFile(path)
        try:
            data=sr.export(self.reports,self.keys,self.limits,(self.lo,self.hi)).encode()
            if not dest.open(QIODevice.WriteOnly) or dest.write(data)!=len(data) or not dest.commit():
                raise OSError(dest.errorString())
        except (ValueError,OSError) as e:QMessageBox.warning(self,'Export failed',str(e))
