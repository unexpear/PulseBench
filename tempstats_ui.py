# SPDX-License-Identifier: GPL-3.0-or-later
import temp_units as tu
"""Temperature summary for an existing recording window."""
import threading
from datetime import datetime
from chart_time import stamp_text
from theme import heading,table
from PySide6.QtCore import Qt,Signal,QTimer
from PySide6.QtWidgets import (QDialog,QHeaderView,QHBoxLayout,QLabel,QPushButton,
 QTableWidget,QTableWidgetItem,QVBoxLayout)
from tempstats import read_summary

class TemperatureSummary(QDialog):
    results_ready=Signal(object)
    def __init__(self,parent,db,begin,end):
        super().__init__(parent)
        self.setWindowTitle('Recording temperature summary');self.resize(820,460)
        self.stop=threading.Event()
        row=next((r for r in db.execute('PRAGMA database_list') if r[1]=='main'),None)
        self.db_path=row[2] if row else ''
        self.begin=begin;self.end=end
        col=QVBoxLayout(self);heading(col,'Temperature summary')
        stamp=QLabel(f"Recording window: {self.when(begin)} to {self.when(end)}")
        stamp.setWordWrap(True);col.addWidget(stamp)
        note=QLabel('Each average uses the readings recorded for that sensor. Missing readings are skipped. Peaks between snapshots may be missed.')
        note.setWordWrap(True);col.addWidget(note)
        self.status=QLabel('Reading saved temperatures…')
        self.status.setTextFormat(Qt.PlainText);self.status.setWordWrap(True);col.addWidget(self.status)
        self.table=QTableWidget(0,5);table(self.table);self.table.setHorizontalHeaderLabels(['Sensor','Average','Peak','Peak recorded at','Samples'])
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.verticalHeader().hide()
        h=self.table.horizontalHeader();h.setSectionResizeMode(QHeaderView.ResizeToContents);h.setSectionResizeMode(0,QHeaderView.Stretch)
        col.addWidget(self.table,1)
        row=QHBoxLayout();row.addStretch();close=QPushButton('Close');close.clicked.connect(self.accept);row.addWidget(close);col.addLayout(row)
        self.results_ready.connect(self.on_results)
        self.finished.connect(lambda _:self.stop.set())
        QTimer.singleShot(0,self.start)
    @staticmethod
    def when(t):return stamp_text(t,True,True)
    def start(self):
        if self.stop.is_set():return
        def worker():
            try:results=read_summary(self.db_path,self.begin,self.end,self.stop.is_set);error=''
            except Exception:results={};error='Could not read the temperature history for this recording.'
            if not self.stop.is_set():self.results_ready.emit((results,error))
        threading.Thread(target=worker,daemon=True).start()
    def on_results(self,result):
        if self.stop.is_set():return
        temps,error=result
        if error or not temps:
            self.status.setText(error or 'No temperature readings were recorded in this window.')
            return
        self.status.setText(f'{len(temps)} temperature sensor(s) with readings.')
        labels=sorted(temps,key=lambda k:(not k.startswith('CPU '),not k.startswith('GPU '),k.casefold()))
        self.table.setRowCount(len(labels))
        for idx,name in enumerate(labels):
            s=temps[name]
            for j,value in enumerate((name.removesuffix(' °C'),f'{tu.absolute(s.average):.2f} {tu.symbol()}',f'{tu.absolute(s.peak):.2f} {tu.symbol()}',self.when(s.peak_at),str(s.count))):
                item=QTableWidgetItem(value)
                if j in (1,2,4):item.setTextAlignment(Qt.AlignRight|Qt.AlignVCenter)
                self.table.setItem(idx,j,item)
