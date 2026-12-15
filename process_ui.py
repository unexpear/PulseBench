# SPDX-License-Identifier: GPL-3.0-or-later
"""Opt-in policy and exact-timestamp process context viewer."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox,QDialog,QHBoxLayout,QLabel,QMessageBox,QPlainTextEdit,
    QPushButton,QVBoxLayout)
from chart_time import stamp_text,as_local
from app_traffic import interval_bounds
from process_context import ALL,CAPTURES,NETWORK,OFF,at,policy,set_mode
from theme import heading,role

class ProcessPolicy(QDialog):
    def __init__(self,window):
        super().__init__(window);self.db=window.db
        self.setWindowTitle('Process context settings');self.resize(580,320)
        layout=QVBoxLayout(self);heading(layout,'Process context')
        note=QLabel('Network only saves active app names and traffic totals or rates. The optional local helper includes UDP and short connections. Without it, Network only uses established TCP. Other enabled modes include process names, counts, CPU, resident memory, GPU engine activity and network rates for apps with systemd IP accounting. Cardwire can identify integrated graphics when installed. PulseBench reads only processes it can see under your Linux account. It does not log tabs, window titles, command lines, files, or text you typed. Nothing is uploaded or added to CSV exports.')
        note.setWordWrap(True);layout.addWidget(note)
        self.mode=QComboBox();self.mode.setAccessibleName('When to record process context')
        for label,value in [('Off (default)',OFF),('During captures and benchmarks',CAPTURES),('Whenever PulseBench is recording',ALL),('Network only · active apps while recording',NETWORK)]:
            self.mode.addItem(label,value)
        self.mode.setCurrentIndex(self.mode.findData(policy(self.db)[0]))
        layout.addWidget(self.mode)
        self.status=QLabel('Turning it off stops new entries. Use Clear saved process context to remove existing entries from this history.')
        self.status.setWordWrap(True);layout.addWidget(self.status);layout.addStretch()
        bar=QHBoxLayout()
        clear=role(QPushButton('Clear saved process context…'),'danger');clear.clicked.connect(self.clear);bar.addWidget(clear);bar.addStretch()
        cancel=QPushButton('Close');cancel.clicked.connect(self.reject);bar.addWidget(cancel)
        self.save=role(QPushButton('Save preference'));self.save.clicked.connect(self.save_choice);bar.addWidget(self.save)
        layout.addLayout(bar)

    def save_choice(self):
        from sqlite3 import Error
        import setup_actions
        mode=self.mode.currentData()
        if mode!=OFF and mode!=policy(self.db)[0]:
            what='active app names and traffic counters' if mode==NETWORK else 'app names, CPU, memory, GPU activity and available network counters'
            if not setup_actions.confirm(self,'Change process recording',f'{self.mode.currentText()}. Save {what} on this computer. No retroactive records. You can stop recording or delete these details here.'):return
        try:
            with self.db:set_mode(self.db,mode)
        except Error as exc:self.status.setText('Could not save preference: '+str(exc));return
        self.accept()

    def clear(self):
        prompt=QMessageBox(QMessageBox.Warning,'Clear saved process context?',
            'Remove all saved app resource details from this history? Sensor readings, captures and benchmark scores stay.',parent=self)
        clear=prompt.addButton('Clear process context',QMessageBox.DestructiveRole)
        cancel=prompt.addButton(QMessageBox.Cancel);prompt.setDefaultButton(cancel);prompt.setEscapeButton(cancel)
        prompt.exec()
        if prompt.clickedButton()!=clear:return
        # Retain the existing policy unless the user explicitly saves another one.
        from sqlite3 import Error
        try:
            with self.db:set_mode(self.db,policy(self.db)[0],clear=True)
        except Error as exc:self.status.setText('Could not clear process context: '+str(exc));return
        self.status.setText('Saved process context cleared. Sensor readings and benchmark results are unchanged.')

def interval_text(stamp,data):
    if data.get('network_seconds') is not None or data.get('tcp_only'):
        bounds=interval_bounds(stamp,data)
        if not bounds:return 'Interval timing unavailable.'
    else:bounds=data['since'],data.get('until',stamp)
    def display(t):
        dt=as_local(t)
        return f'{dt:%b %d · %I:%M:%S}.{dt.microsecond//1000:03d} {dt:%p}'
    return f'From {display(bounds[0])} to {display(bounds[1])}'

def network_lines(data):
    if 'network_protocols' in data:
        lines=['APPLICATION NETWORK · UDP + TCP','Includes local traffic and IP headers. RX = received, TX = sent.']
        seconds=data.get('network_seconds')
        if not seconds:lines.append('Collecting a baseline. Check the next reading.')
        elif not data['network_protocols']:lines.append('No attributed traffic in this interval.')
        else:
            for name,proto,rx,tx in data['network_protocols']:
                lines.append(f'{name} · {proto}   RX {rx:,} B ({rx/1024/seconds:.3f} KiB/s)   TX {tx:,} B ({tx/1024/seconds:.3f} KiB/s)')
        if data.get('network_partial'):lines.append('Partial totals. Some traffic could not be attributed or exceeded the display limit.')
        return lines
    if data.get('tcp_only'):
        lines=['APPLICATION NETWORK · TCP ONLY',
               'Established connections seen at both readings. UDP and short connections can be missed.']
        if not data.get('tcp_seen'):lines.append('No readable TCP counters for this account.')
        elif not data.get('network'):lines.append('Waiting for active traffic across two samples.')
    else:
        lines=['APPLICATION NETWORK · SYSTEMD UNITS']
        if not data.get('ip_accounting'):lines.append('Per-app IP accounting unavailable.')
        elif not data.get('network'):lines.append('Waiting for comparable per-app counters.')
    lines.extend(f'{name} · {direction} {rate:g} KiB/s' for name,direction,rate in data.get('network',[]))
    return lines

class ProcessContext(QDialog):
    def __init__(self,window):
        super().__init__(window);self.w=window
        self.setWindowTitle('Processes around this reading');self.resize(665,490)
        layout=QVBoxLayout(self);heading(layout,'Processes around this reading')
        hint=QLabel('This shows which recognized apps were running, not which window you were using. Process counts are not tab counts. CPU use nearby is a clue, not proof of what caused the peak.')
        hint.setWordWrap(True);layout.addWidget(hint)
        self.body=QPlainTextEdit();self.body.setReadOnly(True);layout.addWidget(self.body,1)
        bar=QHBoxLayout()
        self.high=QPushButton('Show CPU peak in view');self.high.clicked.connect(self.peak)
        self.high.setEnabled(any('CPU usage %' in r for _,r in self.w.graph.rows))
        bar.addWidget(self.high)
        totals=QPushButton('Traffic in view…');totals.clicked.connect(self.traffic_view)
        totals.setEnabled(bool(window.graph.rows));bar.addWidget(totals);bar.addStretch()
        settings=QPushButton('Process context settings…');settings.clicked.connect(self.settings);bar.addWidget(settings)
        close=QPushButton('Close');close.clicked.connect(self.reject);bar.addWidget(close);layout.addLayout(bar)
        selected=window.graph.selected
        if selected is None and window.graph.rows:selected=window.graph.rows[-1][0]
        self.stamp=selected;self.render()

    def render(self):
        stamp=self.stamp;data=at(self.w.db,stamp)
        lines=[stamp_text(stamp,True,True)] if stamp is not None else ['No Timeline sample selected.']
        lines.append('')
        if not isinstance(data,dict):
            lines.append('No process context was saved for this exact sample. It cannot be reconstructed from old sensor readings.')
            if policy(self.w.db)[0]==OFF:lines.append('Process logging is off. Turn it on in Process context settings if you want it for future samples.')
        elif not data.get('accessible'):
            lines.append('No readable processes from this account were reported for this sample.')
        elif data.get('network_only'):
            if data.get('since') is not None:lines.append(interval_text(stamp,data))
            lines.extend(network_lines(data))
            if data.get('partial'):lines.append('Some processes could not be counted.')
        else:
            lines.append('RECOGNIZED APPS RUNNING AT THIS SAMPLE')
            for name,n in data.get('apps',[]):
                lines.append(f'{name}  ·  {n} process'+('' if n==1 else 'es'))
            if not data.get('apps'):lines.append('No recognized app names were found. Other processes may still have been running.')
            lines.extend(['','TOP CPU PROCESS GROUPS SINCE THE PRIOR SAMPLE'])
            if data.get('since') is not None:lines.append(interval_text(stamp,data))
            if data.get('top') is None:lines.append('Not enough consecutive CPU counter readings yet.')
            elif not data['top']:lines.append('No measurable CPU activity for processes visible at both samples.')
            else:
                for name,pct in data['top']:lines.append(f'{name}  ·  {pct:g}% of one core')
                lines.append('A group can use more than 100% if it uses multiple cores.')
            if 'memory' in data:
                from resources import describe_activity,models
                lines.extend(['','RESIDENT MEMORY · SHARED PAGES MAY COUNT MORE THAN ONCE'])
                lines.extend(f'{name} · {v:g} MiB' for name,v in data['memory'])
                lines.extend(['','GPU ENGINE ACTIVITY SINCE THE PRIOR SAMPLE'])
                lines.extend(describe_activity(data.get('graphics',[]),data.get('adapters') or self.w.cardwire,models()) or ['No measurable GPU engine deltas.'])
                if data.get('limited'):lines.append('Some graphics counters were inaccessible or the scan reached its budget.')
                lines.extend(['',*network_lines(data)])
            if data.get('partial'):lines.extend(['','This sample was partial. Some processes may not have been counted.'])
        self.body.setPlainText('\n'.join(lines))

    def traffic_view(self):
        from app_traffic import range_lines
        rows=self.w.graph.rows
        if not rows:return
        start,end=self.w.graph.t0,self.w.graph.t1
        dialog=QDialog(self);dialog.setWindowTitle('Traffic in view · UDP + TCP');dialog.resize(640,420)
        layout=QVBoxLayout(dialog)
        text=QPlainTextEdit();text.setReadOnly(True)
        text.setPlainText('\n'.join([stamp_text(start,True,True)+' to '+stamp_text(end,True,True),
                                   *range_lines(self.w.db,start,end)]))
        layout.addWidget(text);dialog.exec()

    def peak(self):
        points=[(r['CPU usage %'],stamp) for stamp,r in self.w.graph.rows if 'CPU usage %' in r]
        if points:
            _,stamp=max(points,key=lambda p:(p[0],-p[1]));self.stamp=stamp
            self.w.freeze()
            idx=self.w.graph.timestamps.index(stamp)
            self.w.graph.choose(idx)
            self.render()

    def settings(self):
        ProcessPolicy(self.w).exec()
        self.render()
