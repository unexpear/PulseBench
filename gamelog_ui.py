# SPDX-License-Identifier: GPL-3.0-or-later
"""Frame timing preview aligned optionally to the separately recorded PulseBench history."""
import csv
from pathlib import Path
from chart_time import QTIME_FORMAT,stamp_text,tick_list
from theme import heading,role,PLOT,TEXT,MUTED,SERIES
from PySide6.QtCore import QDateTime,QRectF,Qt
from PySide6.QtGui import QColor,QPainter,QPen
from PySide6.QtWidgets import (QCheckBox,QComboBox,QDateTimeEdit,QDialog,QFileDialog,QHBoxLayout,
 QLabel,QMessageBox,QPushButton,QScrollArea,QVBoxLayout,QWidget)
from gamelog import guess_start,percentile,pixel_extrema,read_log
from telemetry import history,period_at
from game_context import interfaces,nearby,wifi_defaults,worst,overlay_samples

class Tracks(QWidget):
    def __init__(self,dialog):
        super().__init__();self.dialog=dialog;self.cache={};self.setMinimumHeight(245);self.setMouseTracking(True)
    def resizeEvent(self,event):
        self.cache.clear();super().resizeEvent(event)
    def paintEvent(self,event):
        p=QPainter(self);p.setRenderHint(QPainter.Antialiasing)
        if not self.dialog.rows:
            p.setPen(Qt.NoPen);p.setBrush(QColor(PLOT));p.drawRoundedRect(self.rect().adjusted(0,0,-1,-1),8,8)
            p.setPen(QColor(MUTED));p.drawText(self.rect(),Qt.AlignCenter,'Open a MangoHud CSV to view FPS and frame times.')
            p.end();return
        dur=self.dialog.duration
        plots=[]
        width=max(2,self.width()-92)
        for field,caption,color,toggle in [('fps','FPS',SERIES[0],self.dialog.show_fps),('ms','Frame time · ms',SERIES[2],self.dialog.show_ms)]:
            if not toggle.isChecked():continue
            key=(field,width)
            if key not in self.cache:self.cache[key]=pixel_extrema(self.dialog.rows,width,dur,field)
            b=self.cache[key]
            plots.append((caption,color,b))
        for j,sensor in enumerate(self.dialog.active_context()):
            data={}
            for t,m in self.dialog.hardware:
                if sensor in m:
                    x=min(width-1,max(0,int(t/dur*(width-1))))
                    v=m[sensor];data[x]=(v,v)
            plots.append((sensor,SERIES[(j+1)%len(SERIES)],data))
        if not plots:
            p.setPen(QColor(MUTED));p.drawText(self.rect(),Qt.AlignCenter,'Choose a track to display.');p.end();return
        height=self.height()/len(plots)
        for i,(name,color,bins) in enumerate(plots):
            area=QRectF(70,i*height+24,width,height-43)
            p.fillRect(area,QColor(PLOT));p.setPen(QColor(TEXT))
            p.drawText(QRectF(3,i*height+1,self.width()-6,21),Qt.AlignLeft,name)
            if not bins:
                p.drawText(area,Qt.AlignCenter,'No readings');continue
            hi=max(max(x) for x in bins.values());bottom=0
            state=name.endswith(' link state')
            if state:cap=1
            elif name.endswith(' dBm'):
                bottom=min(min(x) for x in bins.values())-3;cap=min(0,hi+3)
            else:cap=max(1,hi)
            p.drawText(QRectF(0,area.top(),66,20),Qt.AlignRight,'Up' if state else f'{cap:g}')
            p.drawText(QRectF(0,area.bottom()-14,66,18),Qt.AlignRight,'Down' if state else f'{bottom:g}')
            p.setPen(QPen(QColor(color),1.5))
            for k,(a,b) in bins.items():
                x=area.left()+k
                ytop=area.bottom()-(b-bottom)/(cap-bottom)*area.height()
                ybottom=area.bottom()-(a-bottom)/(cap-bottom)*area.height()
                p.drawLine(round(x),round(ytop),round(x),max(round(ytop)+1,round(ybottom)))
            p.setPen(QColor(MUTED))
            if self.dialog.alignment.isChecked():
                start=self.dialog.start.dateTime().toMSecsSinceEpoch()/1000
                for wall,label in tick_list(start,start+dur,width):
                    x=area.left()+(wall-start)/dur*width
                    p.drawText(QRectF(max(2,min(self.width()-100,x-50)),area.bottom()+1,100,18),Qt.AlignCenter,label)
            else:
                p.drawText(QRectF(70,area.bottom()+1,width,18),Qt.AlignLeft,'0 s')
                p.drawText(QRectF(70,area.bottom()+1,width,18),Qt.AlignRight,f'{dur:g} s')
        p.end()

class GameLogs(QDialog):
    def __init__(self,window):
        super().__init__(window);self.w=window;self.rows=[];self.hardware=[];self.duration=1;self.wifi={}
        self.setWindowTitle('Gameplay diagnostics');self.resize(870,650)
        col=QVBoxLayout(self);heading(col,'Gameplay diagnostics')
        self.open_btn=role(QPushButton('Open MangoHud CSV…')); self.open_btn.clicked.connect(self.open);col.addWidget(self.open_btn,alignment=Qt.AlignLeft)
        from auto_frames import sessions,switch
        import json
        try:titles=json.loads((switch().parent/'games.json').read_text())
        except (OSError,ValueError):titles={}
        session_bar=QHBoxLayout()
        self.automatic=QComboBox();self.automatic.setAccessibleName('Recorded Steam sessions')
        self.automatic.setMinimumContentsLength(20)
        self.automatic.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        for game,start,end in sorted(sessions(window.db),key=lambda r:-r[2]):
            name=titles.get(str(game),f'Steam {game}')
            self.automatic.addItem(f'{name} · {stamp_text(start)} · {end-start} s',(game,start,end))
        if not self.automatic.count():self.automatic.addItem('No automatic recordings yet')
        session_bar.addWidget(self.automatic,1)
        show_auto=QPushButton('View recorded session');show_auto.setEnabled(bool(self.automatic.currentData()))
        show_auto.clicked.connect(self.view_auto);session_bar.addWidget(show_auto)
        col.addLayout(session_bar)
        self.info=QLabel('Automatic recordings appear on Gameplay + Wi-Fi. Use Open MangoHud CSV for other logs.')
        self.info.setWordWrap(True);self.info.setTextFormat(Qt.PlainText);col.addWidget(self.info)
        bar=QHBoxLayout()
        self.alignment=QCheckBox('Align with hardware history')
        self.start=QDateTimeEdit(QDateTime.currentDateTime());self.start.setDisplayFormat(QTIME_FORMAT);self.start.setCalendarPopup(True)
        self.sensor=QComboBox();self.sensor.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon);self.sensor.setMinimumContentsLength(15)
        for x in (self.alignment,self.start,self.sensor):bar.addWidget(x)
        col.addLayout(bar)
        self.note=QLabel('Alignment is optional. Confirm the local log start time; the filename is only a guess.')
        self.note.setWordWrap(True);col.addWidget(self.note)
        toggles=QHBoxLayout()
        self.show_fps=QCheckBox('FPS');self.show_fps.setChecked(True)
        self.show_ms=QCheckBox('Frame time');self.show_ms.setChecked(True)
        self.show_wifi=QCheckBox('Wi-Fi tracks');self.show_wifi.setChecked(True)
        self.wifi_select=QComboBox();self.wifi_select.setAccessibleName('Wi-Fi interface')
        for widget in (self.show_fps,self.show_ms,self.show_wifi,self.wifi_select):toggles.addWidget(widget)
        toggles.addStretch();col.addLayout(toggles)
        self.events=QLabel('');self.events.setWordWrap(True);self.events.setTextFormat(Qt.PlainText);self.events.setObjectName('details');self.events.hide();col.addWidget(self.events)
        self.chart=Tracks(self)
        scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setWidget(self.chart);col.addWidget(scroll,1)
        actions=QHBoxLayout()
        self.detail=QPushButton('Show in Timeline');self.detail.clicked.connect(self.show_history);actions.addWidget(self.detail)
        self.clear_overlay=QPushButton('Remove Timeline overlay');self.clear_overlay.clicked.connect(self.clear_history_overlay);actions.addWidget(self.clear_overlay)
        actions.addStretch();b=QPushButton('Close');b.clicked.connect(self.accept);actions.addWidget(b);col.addLayout(actions)
        self.alignment.toggled.connect(self.align);self.start.dateTimeChanged.connect(self.align)
        self.sensor.currentIndexChanged.connect(self.update_context)
        self.wifi_select.currentIndexChanged.connect(self.update_context)
        for checkbox in (self.show_fps,self.show_ms,self.show_wifi):checkbox.toggled.connect(self.update_context)
        self.align()
    def view_auto(self):
        game,start,end=self.automatic.currentData()
        self.w.clear_game_overlay()
        self.w.auto_game=game
        self.w.pick.setCurrentIndex(8)
        self.w.focus_window(start,end,False)
        self.accept()

    def open(self):
        file,_=QFileDialog.getOpenFileName(self,'Open MangoHud run CSV',str(Path.home()),'CSV files (*.csv)')
        if not file:return
        try:self.load(Path(file))
        except (OSError,ValueError,UnicodeError,csv.Error) as e:QMessageBox.warning(self,'Cannot open game log',str(e))
    def load(self,path):
        self.rows,skipped=read_log(path)
        self.chart.cache.clear()
        self.duration=max(.001,self.rows[-1].sec)
        cfg=guess_start(path)
        self.alignment.setChecked(False)
        self.start.setDateTime(QDateTime(cfg) if cfg else QDateTime.currentDateTime())
        fps=[r.fps for r in self.rows if r.fps is not None]
        ms=[r.ms for r in self.rows if r.ms is not None]
        metrics=[f'{len(self.rows):,} logged samples · {self.duration:.2f} s']
        if fps:metrics.append(f'{sum(fps)/len(fps):.1f} mean sampled FPS')
        if ms:metrics.append(f'{percentile(ms,.99):.2f} ms p99 sampled frame time · {max(ms):.2f} ms peak')
        if skipped:metrics.append(f'{skipped:,} unreadable rows skipped')
        self.info.setText(path.name+'\n'+'  |  '.join(metrics)+'\nSample summaries are not per-frame 1% lows.')
        self.align()
    def align(self,*unused):
        enabled=bool(self.rows and self.alignment.isChecked())
        self.alignment.setEnabled(bool(self.rows));self.start.setEnabled(enabled)
        self.sensor.setEnabled(enabled);self.detail.setEnabled(enabled)
        self.hardware=[]
        if enabled:
            begin=self.start.dateTime().toMSecsSinceEpoch()/1000
            self.hardware=[(t-begin,p) for t,p in history(self.w.db,begin,begin+self.duration)]
            options=sorted({k for _,d in self.hardware for k in d})
            current=self.sensor.currentText()
            self.sensor.blockSignals(True);self.sensor.clear();self.sensor.addItem('No extra sensor');self.sensor.addItems(options)
            if current in options:self.sensor.setCurrentText(current)
            else:
                usage=[k for k in options if k.startswith('GPU ') and k.endswith(' usage %')]
                if len(usage)==1:self.sensor.setCurrentText(usage[0])
            self.sensor.blockSignals(False)
            self.wifi=interfaces(options)
            prior=self.wifi_select.currentText();self.wifi_select.blockSignals(True);self.wifi_select.clear();self.wifi_select.addItems(self.wifi)
            chosen=prior if prior in self.wifi else wifi_defaults(self.wifi,self.hardware)
            if chosen:self.wifi_select.setCurrentText(chosen)
            self.wifi_select.blockSignals(False)
            self.note.setText(f'Aligned to the start time you selected; {len(self.hardware)} independent hardware snapshots. Confirm the time before interpreting overlap.')
        else:
            self.wifi={}
            self.wifi_select.clear()
            self.note.setText('Alignment is optional. Confirm the local log start time; the filename is only a guess.')
        self.update_context()

    def active_context(self):
        if not self.alignment.isChecked() or not self.rows:return []
        wifi=self.wifi.get(self.wifi_select.currentText(),{}) if self.show_wifi.isChecked() else {}
        shown=[wifi[k] for k in ('link state','signal dBm','RX MiB/s','TX MiB/s') if k in wifi]
        sensor=self.sensor.currentText()
        if sensor and self.sensor.currentIndex()>0 and sensor not in shown:shown.append(sensor)
        return shown

    def update_context(self,*_):
        enabled=bool(self.rows and self.alignment.isChecked())
        self.show_wifi.setEnabled(enabled and bool(self.wifi));self.wifi_select.setEnabled(enabled and bool(self.wifi) and self.show_wifi.isChecked())
        self.clear_overlay.setEnabled(bool(self.w.game_overlay))
        self.chart.setMinimumHeight(max(245,124*(int(self.show_fps.isChecked())+int(self.show_ms.isChecked())+len(self.active_context()))))
        self.chart.update()
        self.events.setVisible(enabled)
        if not enabled:return
        channel=self.wifi.get(self.wifi_select.currentText(),{}) if self.show_wifi.isChecked() else {}
        worst_point,kind=worst(self.rows)
        start=self.start.dateTime().toMSecsSinceEpoch()/1000
        lines=[f'{kind}: {stamp_text(start+worst_point.sec)}.'] if worst_point else []
        if not channel:
            lines.append('No Wi-Fi track selected or reported in this window.')
        else:
            raw=[(t,{k:v for k,v in m.items() if k in channel.values()}) for t,m in self.hardware
                 if any(k in m for k in channel.values())]
            link=channel.get('link state')
            count=sum(m.get(link)==0 for _,m in raw)
            if link:lines.append(f'Link reported down at {count} of {sum(link in m for _,m in raw)} observed Wi-Fi link samples.')
            match=nearby(raw,worst_point.sec,period_at(self.w.db,start+worst_point.sec)) if worst_point else None
            if match:
                t,values=match
                vals=[f'Link {"up" if values[k]==1 else "down"}' if name=='link state' else
                      f'{values[k]:g} dBm signal' if name=='signal dBm' else f'{values[k]:g} MiB/s {name.split()[0]}'
                      for name,k in channel.items() if k in values]
                lines.append(f'Nearest Wi-Fi reading ({abs(t-worst_point.sec):.1f} s away): '+', '.join(vals)+'.')
            else:lines.append('No nearby Wi-Fi sample to compare.')
        lines.append('Nearby changes are clues, not proof of a crash cause. Traffic rate is not latency.')
        self.events.setText(' '.join(lines))

    def clear_history_overlay(self):
        self.w.clear_game_overlay();self.update_context()

    def show_history(self):
        begin=self.start.dateTime().toMSecsSinceEpoch()/1000
        self.w.set_game_overlay(self.rows,begin,self.duration)
        self.accept()
