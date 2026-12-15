# SPDX-License-Identifier: GPL-3.0-or-later
"""Session-only traffic overlays from opt-in process history."""
import bisect
import math
from collections import defaultdict
from app_traffic import recorded_intervals

RX='RX KiB/s'
TX='TX KiB/s'
BOTH='UDP + TCP'

def intervals(db,start,end):
    for stamp,since,data in recorded_intervals(db,start,end):
        try:
            active=defaultdict(dict)
            seconds=data.get('network_seconds')
            if seconds and math.isfinite(seconds) and seconds>0:
                for name,proto,rx,tx in data['network_protocols']:
                    if proto not in ('UDP','TCP'):continue
                    active[name,proto]={RX:rx/1024/seconds,TX:tx/1024/seconds}
                source='partial' if data.get('network_partial') else ''
            elif data.get('tcp_only'):
                for name,direction,rate in data['network']:
                    if direction in ('RX','TX'):active[name,'TCP'][RX if direction=='RX' else TX]=rate
                source='established TCP only'
            else:continue
            if active or source=='partial':yield stamp,since,active,source
        except (AttributeError,ValueError,TypeError,KeyError,OverflowError):
            continue

def frame_matches(db,start,end,times):
    """Pair sorted frame peaks with the same (since, end] intervals as Timeline."""
    traffic=iter(intervals(db,start,end))
    row=next(traffic,None)
    for at in times:
        while row and row[0]<at:row=next(traffic,None)
        if row and row[1]<at<=row[0]:
            yield row
        else:yield None

def choices(db,start,end):
    names=defaultdict(set)
    for _,__,active,___ in intervals(db,start,end):
        for name,protocol in active:names[name].add(protocol)
    return names

def readings(db,start,end,selection):
    name,protocol,keys=selection
    for stamp,since,active,source in intervals(db,start,end):
        data={}
        for p in (('TCP','UDP') if protocol==BOTH else (protocol,)):
            for key,value in active.get((name,p),{}).items():
                if key in keys:data[key]=data.get(key,0)+value
        if data:yield stamp,dict(data,since=since,source=source)

def covering(rows,times,stamp):
    i=bisect.bisect_left(times,stamp)
    if i<len(rows) and rows[i][1]['since']<stamp:return rows[i]

def pick(window,start,end):
    from PySide6.QtWidgets import (QDialog,QVBoxLayout,QComboBox,QLabel,QCheckBox,
                                   QDialogButtonBox)
    names=choices(window.db,start,end)
    dialog=QDialog(window)
    dialog.setWindowTitle('Game traffic on the Timeline')
    dialog.setMinimumWidth(430)
    layout=QVBoxLayout(dialog)
    def note(text):
        label=QLabel(text);label.setWordWrap(True);layout.addWidget(label)
    note('Choose an active game or app in this range. A game may appear under its executable, launcher or relay.')
    apps=QComboBox()
    for name in sorted(names,key=str.casefold):
        apps.addItem(name+'   ·   '+' + '.join(sorted(names[name])),name)
    layout.addWidget(apps)
    protocol=QComboBox();protocol.addItems([BOTH,'UDP','TCP']);layout.addWidget(protocol)
    rx=QCheckBox('Received (RX)');tx=QCheckBox('Sent (TX)')
    for box in (rx,tx):layout.addWidget(box);box.setChecked(True)
    if window.traffic_choice:
        name,proto,keys=window.traffic_choice
        if apps.findData(name)>=0:apps.setCurrentIndex(apps.findData(name))
        protocol.setCurrentText(proto)
        rx.setChecked(RX in keys);tx.setChecked(TX in keys)
    if not names:note('No recorded traffic here. Changes only apply to future samples. Try a wider time range.')
    import setup_actions
    layout.addWidget(setup_actions.offer_button(dialog,window,setup_actions.network_needs))
    def request_protocol(*_):
        if protocol.currentText()=='UDP' and not any('UDP' in types for types in names.values()):
            setup_actions.offer_missing(dialog,window,'network')
    protocol.activated.connect(request_protocol)
    note(f'Rates are interval averages. Your recording interval is {window.period} s. For brief spikes choose 1 s in Settings and overlay a MangoHud log. Traffic volume alone cannot measure ping or prove the cause of lag.')
    buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
    ok=buttons.button(QDialogButtonBox.Ok);ok.setText('Show traffic')
    def validate():
        ok.setEnabled(bool(names) and (rx.isChecked() or tx.isChecked()) and
                      (protocol.currentText()==BOTH or protocol.currentText() in names[apps.currentData()]))
    for box in (rx,tx):box.toggled.connect(validate)
    apps.currentIndexChanged.connect(validate);protocol.currentIndexChanged.connect(validate);validate()
    if window.traffic_choice:
        hide=buttons.addButton('Hide traffic',QDialogButtonBox.ResetRole)
        hide.clicked.connect(lambda:dialog.done(2))
    buttons.accepted.connect(dialog.accept);buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    answer=dialog.exec()
    if not answer:return False
    keys=tuple(k for k,box in ((RX,rx),(TX,tx)) if box.isChecked())
    window.traffic_choice=(apps.currentData(),protocol.currentText(),keys) if answer==1 else None
    return True

def refresh(window,begin,end,force,summary=None):
    track=window.traffic_plot
    choice=window.traffic_choice
    track.setVisible(bool(choice))
    if not choice:
        track.intervals=[];track.ends=[];track.rows=[];track.timestamps=[]
        return
    # Keep app labels out of sample records, saved sensor presets and exports.
    old=track.intervals
    if summary is not None:data=summary
    elif not force and track.rows and track.t0<=begin and track.t1<=end:
        left=bisect.bisect_left(track.ends,begin)
        # A process interval may end after the corresponding sensor timestamp
        # or span the old viewport edge. Replace the tail before appending.
        cutoff=max(begin,track.t1)
        right=bisect.bisect_left(track.ends,cutoff)
        data=old[left:right]+list(readings(window.db,cutoff,end,choice))
    else:data=list(readings(window.db,begin,end,choice))
    track.intervals=data
    track.ends=[t for t,_ in data]
    track.set_data(data,choice[2],begin,end)
    track.rows=window.graph.rows
    track.timestamps=window.graph.timestamps
    track.selected=window.graph.selected
    track.setToolTip(f'{choice[0]} · {choice[1]} · RX received / TX sent · interval averages in KiB/s. Gaps indicate no attributed reading.')

def paint(track,p,a,x,y,colors):
    from PySide6.QtCore import QPointF,QRectF,Qt
    from PySide6.QtGui import QColor,QPen
    name,protocol,keys=track.wnd.traffic_choice
    title=f'{name}  ·  {protocol}  ·  interval averages'
    if any(d['source']=='established TCP only' for _,d in track.intervals):title+='  ·  includes TCP-only samples'
    if any(d['source']=='partial' for _,d in track.intervals):title+='  ·  partial coverage'
    p.setPen(QColor('#cfdfeb'))
    p.drawText(QRectF(a.left(),3,a.width(),19),Qt.AlignLeft,p.fontMetrics().elidedText(title,Qt.ElideRight,int(a.width())))
    p.save();p.setClipRect(a.adjusted(0,-2,1,2))
    for j,key in enumerate(keys):
        p.setPen(QPen(QColor(colors[j]),2))
        last=None
        for ts,data in track.intervals:
            if key not in data:continue
            yy=y(key,data[key]);left=x(data['since'])
            if last and last[0]==data['since']:p.drawLine(QPointF(left,last[1]),QPointF(left,yy))
            p.drawLine(QPointF(left,yy),QPointF(x(ts),yy))
            last=(ts,yy)
    if track.selected is not None:
        xx=x(track.selected)
        p.setPen(QPen(QColor('#eff7f9'),1,Qt.DashLine))
        p.drawLine(QPointF(xx,a.top()),QPointF(xx,a.bottom()))
    p.restore()
    if not track.intervals:p.drawText(a,Qt.AlignCenter,'No attributed traffic in this range')

def detail(track,stamp):
    match=covering(track.intervals,track.ends,stamp)
    if not match:return 'No traffic reading'
    end,data=match
    values=' · '.join(f'{key.split()[0]} {data[key]:.3f}' for key in track.series if key in data)
    return f'{values} KiB/s ({end-data["since"]:.1f} s average)' + (' · '+data['source'] if data['source'] else '')
