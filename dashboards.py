# SPDX-License-Identifier: GPL-3.0-or-later
import graph_axes
import temp_units as tu
"""Local named sensor grids. Store stable sensor keys, not a copy of readings."""
import json
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QComboBox,QPushButton,QListWidget,
    QListWidgetItem,QListView,QAbstractItemView,QStyledItemDelegate,QInputDialog,QMessageBox,QStyle)
from PySide6.QtCore import Qt,QTimer,QSize,QRectF,QPointF
from PySide6.QtGui import QColor,QPen,QPainter
from theme import PANEL,ACCENT,MUTED,FIELD,TEXT,SERIES,SELECTED,role
from timeline_views import display_names,SeriesDialog,natural,latest_keys,unit
from telemetry import iter_history
from chart_time import stamp_text

class Tile(QStyledItemDelegate):
    def paint(self,p,opt,index):
        key=index.data(Qt.UserRole)
        board=self.parent().board
        pts=board.samples.get(key,[])
        p.save();p.setRenderHint(QPainter.Antialiasing)
        rect=QRectF(opt.rect).adjusted(5,5,-5,-5)
        rect.setWidth(max(180,board.grid.gridSize().width()-11))
        p.setClipRect(rect)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(SELECTED if opt.state & QStyle.State_Selected else PANEL))
        p.drawRoundedRect(rect,10,10)
        rect.adjust(13,9,-13,-8)
        p.setPen(QColor(MUTED))
        title=index.data().removesuffix(' '+tu.label(unit(key))).replace('AMD Radeon ','').replace('CPU policy mean','CPU average')
        p.drawText(rect,Qt.AlignTop|Qt.AlignLeft,p.fontMetrics().elidedText(title,Qt.ElideMiddle,int(rect.width())))
        if not pts:
            p.drawText(rect,Qt.AlignCenter,'No data in this range')
            p.restore();return
        low=min(v for _,v,_ in pts);high=max(v for _,v,_ in pts)
        color=QColor(SERIES[index.row()%len(SERIES)])
        y=rect.top()
        p.drawText(QRectF(rect.x(),rect.bottom()-21,rect.width(),21),Qt.AlignVCenter,
                   f'Low {tu.value(key,low):,.1f}    High {tu.value(key,high):,.1f}')
        font=p.font();font.setPixelSize(21);font.setBold(True);p.setFont(font)
        p.setPen(QColor(TEXT))
        value=f'{tu.value(key,pts[-1][1]):,.1f} {tu.label(unit(key))}' if pts[-1][0]==board.latest else '—'
        p.drawText(QRectF(rect.x(),y+21,rect.width(),31),Qt.AlignVCenter,value)
        chart=rect.adjusted(0,57,0,-25)
        p.fillRect(chart,QColor(FIELD));p.setPen(QPen(color,1.8))
        prev=None
        p.setPen(QPen(QColor(PANEL),1))
        p.drawLine(QPointF(chart.left(),chart.center().y()),QPointF(chart.right(),chart.center().y()))
        p.setPen(QPen(color,1.8))
        pad=max(.01,(high-low)*.08,{'%':1,'°C':1,'RPM':50,'MHz':50}.get(unit(key),0))
        if key in board.limits:
            low,high=board.limits[key]
            pad=0
        p.setClipRect(chart)
        for ts,val,period in pts:
            x=chart.right()-chart.width()*(board.latest-ts)/board.shown
            y=chart.bottom()-chart.height()*(val-low+pad)/(high-low+2*pad)
            point=QPointF(x,y)
            if prev and ts-prev[0]<=period*1.65:p.drawLine(prev[1],point)
            else:p.drawPoint(point)
            prev=ts,point
        p.restore()

class Grid(QListWidget):
    def __init__(self,board):
        super().__init__()
        self.board=board
        self.setViewMode(QListView.IconMode)
        self.setResizeMode(QListView.Adjust)
        self.setMovement(QListView.Snap)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setItemDelegate(Tile(self))
        self.setWrapping(True)
        self.setSpacing(0)
        self.setUniformItemSizes(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
    def resizeEvent(self,event):
        super().resizeEvent(event)
        w=max(200,self.viewport().width()-6)
        size=QSize(w//max(1,w//245),174)
        if size!=self.gridSize():
            self.setGridSize(size)
            for i in range(self.count()):self.item(i).setSizeHint(size)
    def dropEvent(self,event):
        if event.source()!=self:return
        to=self.indexAt(event.position().toPoint()).row()
        if to<0:to=self.count()-1
        self.board.move(self.currentRow(),to)
        event.setDropAction(Qt.IgnoreAction)
        event.accept()

class Dashboard(QWidget):
    def __init__(self,w):
        super().__init__()
        self.w=w;self.db=w.db
        with self.db:
            self.db.execute('CREATE TABLE IF NOT EXISTS dashboards (name TEXT PRIMARY KEY COLLATE NOCASE,config TEXT)')
            self.db.execute('INSERT OR IGNORE INTO dashboards VALUES(?,?)',('Overview','{}'))
        self.keys=[];self.samples={};self.latest=None;self.stamp=None
        layout=QVBoxLayout(self)
        row=QHBoxLayout()
        self.pages=QComboBox()
        self.pages.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.pages.setMinimumContentsLength(6)
        self.pages.addItems([x[0] for x in self.db.execute('SELECT name FROM dashboards ORDER BY name')])
        row.addWidget(self.pages,1)
        for label,fn in [('Adaptive',self.adapt),('New page…',self.new_page),('Delete…',self.remove),('Sensors…',self.edit)]:
            b=QPushButton(label);b.clicked.connect(fn);row.addWidget(b)
            if label=='Sensors…':role(b)
        axes=QPushButton('Axes…')
        axes.clicked.connect(lambda:graph_axes.overview(self))
        axes.setToolTip('Set the time span and vertical ranges for this dashboard. The page remembers your choices.')
        row.addWidget(axes)
        self.span=QComboBox()
        for label,value in [('5 min',300),('15 min',900),('1 hour',3600)]:self.span.addItem(label,value)
        row.addWidget(self.span);layout.addLayout(row)
        self.hint=QLabel();self.hint.setWordWrap(True);layout.addWidget(self.hint)
        self.grid=Grid(self);layout.addWidget(self.grid,1)
        self.timer=QTimer(self);self.timer.setInterval(1000);self.timer.timeout.connect(self.refresh)
        self.pages.currentIndexChanged.connect(self.load)
        self.span.currentIndexChanged.connect(self.change_span)
        self.load()
    def select_seconds(self,seconds):
        self.span.blockSignals(True)
        if self.span.findData(seconds)<0:self.span.addItem(f'{seconds} s',seconds)
        self.span.setCurrentIndex(self.span.findData(seconds))
        self.span.blockSignals(False)

    def change_span(self,*_):
        self.store(self.pages.currentText())
        self.render()
    def adapt(self):
        if not self.auto and self.keys and QMessageBox.question(self,'Adapt dashboard?',
            'Replace the sensor selection on this page with automatic discovery?')!=QMessageBox.Yes:return
        self.auto=True
        self.store(self.pages.currentText())
        self.stamp=None
        self.refresh()
    def new_page(self):
        name,ok=QInputDialog.getText(self,'Copy dashboard','Name for a new copy of this page')
        name=name.strip()
        if not ok or not name:return
        if len(name)>60 or self.db.execute('SELECT 1 FROM dashboards WHERE name=?',(name,)).fetchone():
            QMessageBox.information(self,'Page name','Use a unique name up to 60 characters.');return
        self.store(name)
        self.pages.addItem(name);self.pages.setCurrentText(name)
    def remove(self):
        name=self.pages.currentText()
        if name=='Overview':
            QMessageBox.information(self,'Default page','Keep Overview and edit its sensors instead.');return
        if QMessageBox.question(self,'Delete dashboard?',f'Delete {name}? History stays intact.',QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)!=QMessageBox.Yes:return
        with self.db:self.db.execute('DELETE FROM dashboards WHERE name=?',(name,))
        self.pages.removeItem(self.pages.currentIndex())
    def store(self,name):
        cfg=dict(span=self.span.currentData(),limits=self.limits)
        if not self.auto or name!=self.pages.currentText():cfg['keys']=self.keys
        data=json.dumps(cfg)
        with self.db:self.db.execute('INSERT OR REPLACE INTO dashboards VALUES(?,?)',(name,data))
    def save(self,*_):
        self.auto=False
        self.store(self.pages.currentText())
        self.render()
    def load(self,*_):
        raw=self.db.execute('SELECT config FROM dashboards WHERE name=?',(self.pages.currentText(),)).fetchone()
        if not raw:return
        config=json.loads(raw[0])
        self.keys=config.get('keys',[])
        self.auto='keys' not in config
        self.limits=config.get('limits',{})
        self.select_seconds(config.get('span',900))
        self.render()
    def edit(self):
        d=SeriesDialog(self.w,latest_keys(self.db),self.keys,False,latest_keys(self.db),board=True)
        d.setWindowTitle('Dashboard sensors')
        d.points.hide()
        if d.exec():
            keys=d.selection()
            self.keys=[k for k in self.keys if k in keys]+[k for k in keys if k not in self.keys]
            self.auto=False;self.save()
    def move(self,start,end):
        if 0<=start<len(self.keys) and 0<=end<len(self.keys) and start!=end:
            self.keys.insert(end,self.keys.pop(start));self.auto=False;self.save();self.grid.setCurrentRow(end)
    def render(self):
        self.grid.clear()
        names=display_names(self.keys)
        from hardware_profiles import load
        machine=getattr(self.w.collector,'machine',None)
        roles=load(self.db,machine).get('roles',{}) if machine else {}
        for k in self.keys:
            label=roles.get(k[:-4]) if k.endswith(' RPM') else None
            item=QListWidgetItem((label+' · ' if label else '')+names[k]);item.setData(Qt.UserRole,k);item.setToolTip(names[k]+' · '+graph_axes.explain(k)+'\n'+k)
            item.setSizeHint(self.grid.gridSize() if self.grid.gridSize().isValid() else QSize(240,174));self.grid.addItem(item)
        self.stamp=None
        if self.isVisible():self.refresh()
    def showEvent(self,event):
        super().showEvent(event);self.refresh();self.timer.start()
    def hideEvent(self,event):
        self.timer.stop();super().hideEvent(event)
    def refresh(self):
        latest=self.db.execute('SELECT max(ts) FROM samples').fetchone()[0]
        if latest and self.stamp==latest:return
        if latest and self.auto:
            keys=sorted(latest_keys(self.db,3),key=natural)
            selected=[]
            for rule in ('CPU usage %','CPU policy mean MHz','CPU °C','RAM used %','Swap used GiB','GPU usage %','GPU °C',' RPM',' PWM %','Battery %','VRAM used %',' MHz'):
                if rule.startswith(('CPU ','GPU ')) and rule.endswith((' °C','usage %')) and rule!='CPU usage %':
                    matches=[k for k in keys if k.startswith(rule[:4]) and k.endswith(rule[3:])]
                elif rule=='Battery %':matches=[k for k in keys if k.startswith('Battery [') and k.endswith(' charge %')]
                elif rule in (' RPM',' PWM %','VRAM used %',' MHz'):
                    matches=[k for k in keys if k.endswith(rule) and (rule!=' MHz' or k.startswith('GPU '))]
                else:matches=[k for k in keys if k==rule]
                if rule=='CPU °C':matches.sort(key=lambda k:'tctl' not in k.lower())
                if rule==' RPM':
                    from hardware_profiles import load
                    machine=getattr(self.w.collector,'machine',None)
                    roles=load(self.db,machine).get('roles',{}) if machine else {}
                    matches.sort(key=lambda k:k[:-4] not in roles)
                if rule==' PWM %':matches.sort(key=lambda k:not k.startswith(('CPU fan','GPU fan','Case fan')))
                selected.extend(matches[:3 if rule in (' RPM','GPU °C',' PWM %') else 2 if rule=='GPU usage %' else 1])
            if selected!=self.keys:
                self.keys=selected;self.render();return
        self.stamp=self.latest=latest
        self.samples={k:[] for k in self.keys}
        if latest:
            first=self.db.execute('SELECT min(ts) FROM samples WHERE ts>=?',(latest-self.span.currentData(),)).fetchone()[0]
            self.shown=self.span.currentData()
            for ts,data in iter_history(self.db,latest-self.span.currentData(),latest):
                for key in self.keys:
                    if key in data:self.samples[key].append((ts,data[key],data.period))
        self.grid.viewport().update()
        label=f'{stamp_text(latest,True,True)} · {self.shown:.0f} s view' if latest else 'Waiting for recorded data'
        self.hint.setText(label+'   ·   Drag charts to reorder. Each chart has its own scale. Changes save locally.')
