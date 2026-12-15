# SPDX-License-Identifier: GPL-3.0-or-later
"""Display-only limits. Sensor values and controller settings are never edited."""
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QLabel,QDoubleSpinBox,
    QSpinBox,QScrollArea,QWidget,QGridLayout,QCheckBox,QDialogButtonBox,QPushButton)
import temp_units as tu

def explain(text):
    text=text.lower()
    for match,hint in [
        ('worst frame','Longest single frame during this second. Taller spikes can feel like a hitch.'),
        ('fps','Frames per second. Higher values usually mean smoother motion.'),
        ('hotspot','Hottest reported area of the GPU die. It can be warmer than the edge sensor.'),
        ('junction','Temperature at the GPU hotspot, distinct from the edge sensor.'),
        ('gpu memory','Temperature of the graphics memory chips. Compare it with previous runs of the same game.'),
        ('gpu edge','GPU temperature source used for the case curve when mapped.'),
        ('cpu control','Temperature used by the mapped CPU cooling source. It may differ from the hottest core.'),
        ('wine udp','UDP traffic reported under Wine. Shared processes can include other games. This does not measure ping.'),
        ('udp','Connectionless traffic during the interval containing the peak frame. Volume alone cannot diagnose lag.'),
        ('tcp','Traffic using reliable streams. The selected process can include downloads or background activity.'),
        ('heat demand','Duty requested by the thermal curve before comparing CPU and GPU fan demands.'),
        ('duty','Requested fan output as a percentage. Compare with RPM to check the actual response.'),
        ('auto start','Firmware startup setting. Live fan duty is unavailable in automatic mode. Check RPM for actual speed.'),
        ('pwm','Reported fan drive percentage. Equal percentages can produce different speeds on different fans.'),
        ('rpm','Revolutions per minute. A shared header may report only one fan.'),
        ('vram','Graphics memory in use. Compare high usage with slow frames.'),
        ('ram','System memory in use. Sustained pressure may cause extra disk activity.'),
        ('mhz','Clock frequency. Compare at similar load and power before drawing conclusions.'),
        ('load','Share of processing capacity in use. An average can hide short peaks.'),
        ('power','Reported component power in watts. This excludes other parts of the computer.'),
        ('°','Temperature at this sensor. Compare like sensors and similar workloads.'),
        ('%','Measured share of capacity. Compare changes at similar workloads.')]:
        if match in text:return hint
    return 'Sensor reading over time. A gap means no matching sample was available.'

class Editor(QDialog):
    def __init__(self,parent,span,channels,limits,window=None):
        super().__init__(parent)
        self.setWindowTitle('Graph axes')
        self.resize(620,440)
        col=QVBoxLayout(self)
        row=QHBoxLayout()
        col.addLayout(row)
        self.begin=None
        if window:
            a,b,end=window
            row.addWidget(QLabel('X · From second'))
            self.begin=QSpinBox()
            self.begin.setRange(0,end-1);self.begin.setValue(a)
            row.addWidget(self.begin)
            row.addWidget(QLabel('to'))
            low,high,value=1,end,b
        else:
            row.addWidget(QLabel('X · Time shown in seconds'))
            low,high,value=span
        self.end=QSpinBox()
        self.end.setRange(low,high);self.end.setValue(round(value))
        row.addWidget(self.end)
        col.addWidget(QLabel('Y · Uncheck Auto to set a linear range. Values outside it are clipped.'))
        area=QScrollArea()
        area.setWidgetResizable(True)
        widget=QWidget()
        area.setWidget(widget)
        grid=QGridLayout(widget)
        col.addWidget(area)
        self.fields={}
        for j,text in enumerate(('Reading','Auto','Minimum','Maximum')):grid.addWidget(QLabel(text),0,j)
        for i,(key,title,default) in enumerate(channels,1):
            name=QLabel(title);name.setWordWrap(True);name.setToolTip(explain(title))
            grid.addWidget(name,i,0)
            auto=QCheckBox()
            auto.setChecked(key not in limits)
            grid.addWidget(auto,i,1)
            pair=[]
            for j,v in enumerate(limits.get(key,default),2):
                box=QDoubleSpinBox()
                box.setDecimals(4);box.setRange(-1e12,1e12);box.setValue(v)
                box.setDisabled(auto.isChecked());auto.toggled.connect(box.setDisabled)
                grid.addWidget(box,i,j)
                pair.append(box)
            self.fields[key]=(auto,*pair)
        grid.setRowStretch(len(self.fields)+1,1)
        self.note=QLabel()
        col.addWidget(self.note)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept);buttons.rejected.connect(self.reject)
        reset=buttons.addButton('Auto Y',QDialogButtonBox.ResetRole)
        reset.clicked.connect(lambda:[a.setChecked(True) for a,_,_ in self.fields.values()])
        col.addWidget(buttons)

    def accept(self):
        if self.begin is not None and self.begin.value()>=self.end.value():
            self.note.setText('End time must be later than start time.')
            return
        self.bounds={k:(a.value(),b.value()) for k,(auto,a,b) in self.fields.items() if not auto.isChecked()}
        if any(a>=b for a,b in self.bounds.values()):
            self.note.setText('Each maximum must be larger than its minimum.')
            return
        super().accept()

def convert(unit,pair,inverse=False):
    if unit!='°C' or not tu.fahrenheit:return pair
    return tuple((v-32)/1.8 if inverse else tu.absolute(v) for v in pair)

def timeline(w):
    from chart_time import MIN_SPAN,MAX_SPAN
    plots=(w.graph,w.fans,w.traffic_plot)
    channels=[];limits={}
    for p,title in zip(plots,('Sensors','Fans','Network')):
        if p.isHidden():continue
        for u,pair in p.unit_scales.items():
            if u=='state':continue
            channels.append(((p,u),title+' · '+tu.label(u),convert(u,pair)))
            if u in p.limits:limits[p,u]=convert(u,p.limits[u])
    dialog=Editor(w,(MIN_SPAN,MAX_SPAN,w.span),channels,limits)
    if dialog.exec():
        for p in plots:p.limits={}
        for (p,u),pair in dialog.bounds.items():p.limits[u]=convert(u,pair,True)
        w.span=dialog.end.value()
        w.mark_custom_range()
        w.refresh(True)

def overview(board):
    from timeline_views import display_names,unit
    names=display_names(board.keys)
    channels=[];limits={}
    for k in board.keys:
        values=[v for _,v,_ in board.samples.get(k,[])]
        low,high=(min(values),max(values)) if values else (0,100)
        channels.append((k,names[k],convert(unit(k),(low,max(low+1,high)))))
        if k in board.limits:limits[k]=convert(unit(k),board.limits[k])
    dialog=Editor(board,(5,3600,board.span.currentData()),channels,limits)
    if dialog.exec():
        board.limits={k:convert(unit(k),v,True) for k,v in dialog.bounds.items()}
        board.select_seconds(dialog.end.value())
        board.change_span()

def add_help(w):
    tips=['Watch current sensors. Drag tiles to reorder them and use Axes to change ranges.',
          'Explore history. Scroll to zoom, drag to pan and click to freeze readings.',
          'Compare recent readings with earlier periods at similar loads.',
          'Review recorded games and compare frame timing, network traffic and cooling.',
          'Choose a repeatable workload. Tests run only when you start them.',
          'Inspect fan response and create curve drafts. Monitor only leaves controller settings alone.',
          'Choose units, sampling, storage, privacy and optional integrations.']
    for i,text in enumerate(tips):w.tabs.setTabToolTip(i,text)
    for widget,text in [
        (w.settings.interval,'Time between saved sensor readings. One second gives more detail but consumes more storage.'),
        (w.settings.units,'Changes displayed temperatures. Stored values and controller thresholds remain in Celsius.'),
        (w.settings.calibrate,'Measure how often sensor readings change before choosing a recording interval.'),
        (w.gaming.range,'Choose an automatically recorded Steam session. A two-minute break separates sessions.'),
        (w.gaming.before,'Compare the same elapsed time since launch. Different scenes can change performance.'),
        (w.gaming.app,'Filter application traffic. Wine processes may serve more than one game.'),
        (w.gaming.graphs.choice,'Choose a layout. Customize saves a new channel selection.'),
        (w.gaming.graphs.events,'Jump to a slow second to inspect nearby sensor changes. This is not a diagnosis.'),
        (w.traffic_btn,'Overlay received and sent data for a process. Traffic volume cannot determine latency.'),
        (w.rec_btn,'Pause or resume background recording. Paused intervals leave a gap in history.'),
        (w.live_btn,'Freeze time to inspect a reading or return to the newest samples.'),
        (w.startup,'Start the recorder automatically after you sign in to Linux.')]:
        widget.setToolTip(text)
