# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only sensor probe with an optional recording interval update."""
import queue
import threading
import time
from theme import heading,role,table
from PySide6.QtCore import Qt,QTimer
from PySide6.QtWidgets import (
    QCheckBox,QComboBox,QDialog,QHeaderView,QHBoxLayout,QLabel,QProgressBar,QPushButton,
    QTableWidget,QTableWidgetItem,QVBoxLayout,
)
from calibration import DURATION,INTERVAL,run_calibration,recommendation
from calibration import SCOPES,probe
from timeline_views import display_names,unit

class TemperatureCalibration(QDialog):
    def __init__(self,parent=None,*,sample=None,duration=DURATION,interval=INTERVAL,apply_period=None,session=False):
        super().__init__(parent)
        self.setWindowTitle('Sensor polling calibration')
        self.resize(1000,550)
        self.duration=duration
        self.interval=interval
        self.sample=sample;self.session=session
        self.cancel_event=None
        self.result_queue=queue.Queue(maxsize=1)
        layout=QVBoxLayout(self);heading(layout,'Sensor polling calibration')
        self.apply_period=apply_period
        controls=QHBoxLayout()
        self.scope=QComboBox();self.scope.addItems(SCOPES)
        self.scope.setAccessibleName('Sensors used for calibration')
        controls.addWidget(self.scope)
        controls.addWidget(QLabel('Test length'))
        self.length=QComboBox()
        for label,seconds in [('30 seconds',30),('1 minute',60),('5 minutes',300)]:
            self.length.addItem(label,seconds)
        if self.length.findData(int(duration))>=0:
            self.length.setCurrentIndex(self.length.findData(int(duration)))
        else:self.length.hide()
        self.length.currentIndexChanged.connect(lambda _:setattr(self,'duration',self.length.currentData()))
        controls.addWidget(self.length)
        self.auto=QCheckBox('Automatically save the recommended recording interval')
        self.auto.setChecked(apply_period is not None)
        self.auto.setVisible(apply_period is not None)
        controls.addWidget(self.auto)
        controls.addStretch()
        layout.addLayout(controls)
        intro=QLabel(f'Check selected sensors every {interval:g} s. The fastest reliable median change gap guides recording for all sensors. The one-second minimum produces up to 20 times as many samples as the 20-second default.')
        intro.setWordWrap(True);layout.addWidget(intro)
        caution=QLabel('Changes in reported values cannot establish the exact sensor refresh rate. Stopping early or getting too few changes leaves recording unchanged.')
        caution.setWordWrap(True);layout.addWidget(caution)
        tip=QLabel('For gaming, run this while playing. Network checks interface activity.'+
                   (' Session TCP/UDP shows bytes per poll for attributed sockets when the helper is available.' if session else ''))
        tip.setWordWrap(True);layout.addWidget(tip)
        self.outcome=QLabel()
        self.outcome.setTextFormat(Qt.PlainText)
        self.outcome.setWordWrap(True)
        self.outcome.setStyleSheet('color:#72e4c4')
        layout.addWidget(self.outcome)
        self.state=QLabel('Ready when you are.');self.state.setWordWrap(True);layout.addWidget(self.state)
        self.progress=QProgressBar();self.progress.setRange(0,1000);self.progress.setValue(0);layout.addWidget(self.progress)
        self.table=QTableWidget(0,6);table(self.table)
        self.table.setHorizontalHeaderLabels(('Sensor','Readings','Changes','Shortest gap','Median gap','Peak'))
        self.table.horizontalHeaderItem(3).setToolTip('Shortest interval between two observed value changes.')
        self.table.horizontalHeaderItem(4).setToolTip('Median interval between observed changes. Requires at least three intervals.')
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.verticalHeader().hide()
        header=self.table.horizontalHeader();header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(0,QHeaderView.Stretch)
        layout.addWidget(self.table)
        actions=QHBoxLayout()
        self.start_button=role(QPushButton('Start calibration'))
        self.start_button.clicked.connect(self.start)
        self.stop_button=QPushButton('Stop')
        self.stop_button.clicked.connect(self.stop)
        self.stop_button.setEnabled(False)
        close=QPushButton('Close');close.clicked.connect(self.reject)
        actions.addWidget(self.start_button);actions.addWidget(self.stop_button);actions.addStretch();actions.addWidget(close)
        layout.addLayout(actions)
        self.check=QTimer(self);self.check.setInterval(150);self.check.timeout.connect(self.update_result)
        self.finished.connect(self.finish)

    def start(self):
        if self.check.isActive():return
        self.auto.setEnabled(False)
        self.length.setEnabled(False)
        self.outcome.clear()
        self.state.setText('Reading sensors…')
        self.table.setRowCount(0)
        self.progress.setValue(0)
        self.start_button.setEnabled(False);self.stop_button.setEnabled(True)
        self.started=time.monotonic()
        self.cancel_event=threading.Event()
        sample,stop,result_queue=self.sample,self.cancel_event,self.result_queue
        scope=self.scope.currentText();session=self.session
        self.scope.setEnabled(False)
        duration,interval=self.duration,self.interval
        def worker():
            try:result=run_calibration(sample or probe(scope,session),stop,duration=duration,interval=interval)
            except Exception:result=None
            result_queue.put(result)
        threading.Thread(target=worker,daemon=True).start()
        self.check.start()

    def stop(self):
        if self.cancel_event:self.cancel_event.set()
        self.stop_button.setEnabled(False)
        self.state.setText('Stopping after the current read…')

    def finish(self,_):
        if self.cancel_event:self.cancel_event.set()
        self.check.stop()

    def update_result(self):
        try:result=self.result_queue.get_nowait()
        except queue.Empty:
            self.progress.setValue(min(1000,int(1000*(time.monotonic()-self.started)/self.duration)))
            return
        self.check.stop()
        self.auto.setEnabled(True)
        self.length.setEnabled(True);self.scope.setEnabled(True)
        self.start_button.setEnabled(True);self.stop_button.setEnabled(False)
        if result is None:
            self.state.setText('The test could not finish reading the exposed sensors.')
            return
        self.progress.setValue(min(1000,int(1000*result.elapsed/self.duration)) if result.stopped else 1000)
        summary=f'{"Stopped early" if result.stopped else "Finished"}: {result.polls} polls in {result.elapsed:.1f} seconds.'
        if result.mean_poll_gap:summary+=f' Average poll gap: {result.mean_poll_gap:.2f} s ({1/result.mean_poll_gap:.2f} checks/s).'
        if not result.sensors:summary+=' No readable sensors reported.'
        self.state.setText(summary)
        self.table.setRowCount(len(result.sensors))
        names=display_names(result.sensors)
        choice=recommendation(result)
        if choice:
            period,key,median_gap=choice
            action='Suggested'
            if self.auto.isChecked() and self.apply_period:
                action='Saved' if self.apply_period(period) else 'Could not save'
            self.outcome.setText(f'{action} · {period} s recording interval. Fastest median change gap {median_gap:.2f} s on {names[key]}.')
        else:
            self.outcome.setText('Recording unchanged. Test stopped.' if result.stopped else 'Recording unchanged. Too few repeatable readings. Try a longer test.')
        for idx,(name,s) in enumerate(sorted(result.sensors.items())):
            fastest='Not enough changes' if s.fastest is None else f'{s.fastest:.2f} s'
            typical='Not enough changes' if s.typical is None else f'{s.typical:.2f} s'
            for col,value in enumerate((names[name],str(s.samples),str(s.changes),fastest,typical,f'{s.peak:g} {unit(name)}')):
                item=QTableWidgetItem(value)
                if col==0:item.setToolTip(name)
                self.table.setItem(idx,col,item)
