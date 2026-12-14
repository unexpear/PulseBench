# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicit, local evidence comparison. There is no Apply button."""
from datetime import datetime
from sqlite3 import Error as DbError
from xml.etree.ElementTree import ParseError
from chart_time import stamp_text
from theme import heading,role
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox,QComboBox,QDialog,QDialogButtonBox,QFormLayout,
    QLabel,QPlainTextEdit,QPushButton,QVBoxLayout)
from fanadvice import analyze,check_pair,trial

class FanAdvice(QDialog):
    def __init__(self,bench):
        super().__init__(bench)
        self.setWindowTitle('Suggest a case-fan curve');self.resize(740,540)
        self.bench=bench;self.pair=None
        col=QVBoxLayout(self);heading(col,'Suggest a case-fan curve')
        intro=QLabel('Compare two runs from this PC with the same benchmark and the same number of passes (at least three). Tag each run with the case-fan curve you applied manually. PulseBench can favor one tested curve for cooling; it never invents new points or applies anything.')
        intro.setWordWrap(True);col.addWidget(intro)
        form=QFormLayout();col.addLayout(form)
        self.a=QComboBox();self.b=QComboBox()
        for box in (self.a,self.b):
            box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon);box.setMinimumContentsLength(24);box.setPlaceholderText('No tagged run available')
        form.addRow('Run A',self.a);form.addRow('Run B',self.b)
        choices=[]
        for uid,profile,start,context in bench.db.execute("SELECT id,profile,started,context FROM benchmark_runs WHERE status='Complete' ORDER BY id DESC"):
            if '"fan_curve_snapshot"' in context and bench.result_xml((uid,)).is_file():
                choices.append((f'#{uid} · {profile} · {stamp_text(start,False)}',uid))
        for label,uid in choices:self.a.addItem(label,uid);self.b.addItem(label,uid)
        base=bench.row()
        if base and self.a.findData(base[0])>=0:self.a.setCurrentIndex(self.a.findData(base[0]))
        elif self.a.count():self.a.setCurrentIndex(0)
        if len(choices)>1:self.b.setCurrentIndex(0 if self.a.currentIndex()!=0 else 1)
        self.sensor=QComboBox();self.sensor.setPlaceholderText('Pick two comparable runs first');self.fan=QComboBox()
        form.addRow('Compare temperature',self.sensor);form.addRow('Optional fan RPM channel',self.fan)
        self.confirm=QCheckBox('I verified the case-fan header and kept the other test conditions comparable.')
        col.addWidget(self.confirm)
        self.action=role(QPushButton('Suggest from these runs'));self.action.setEnabled(False);col.addWidget(self.action,alignment=Qt.AlignLeft)
        self.status=QPlainTextEdit();self.status.setReadOnly(True);col.addWidget(self.status,1)
        end=QDialogButtonBox(QDialogButtonBox.Close);end.rejected.connect(self.reject);col.addWidget(end)
        self.a.currentIndexChanged.connect(self.load_pair);self.b.currentIndexChanged.connect(self.load_pair)
        self.confirm.toggled.connect(self.update_button);self.sensor.currentIndexChanged.connect(self.update_button)
        self.action.clicked.connect(self.suggest);self.load_pair()

    def update_button(self,*_):
        self.action.setEnabled(bool(self.pair and self.confirm.isChecked() and self.sensor.currentText()))

    def load_pair(self,*_):
        self.pair=None;self.sensor.clear();self.fan.clear();self.confirm.setChecked(False)
        self.fan.addItem('Do not compare RPM',None);self.update_button()
        a,b=self.a.currentData(),self.b.currentData()
        if not a or not b or self.b.count()<2:
            self.status.setPlainText('No comparable pair yet. In Cooling → Fan profiles, save the curve you applied. In Benchmarks choose 3 passes and turn on the fan tag before each run. A longer test gives more temperature readings.')
            return
        try:
            first,second=(trial(self.bench.db,uid,self.bench.result_xml((uid,))) for uid in (a,b))
            check_pair(first,second)
        except (OSError,ValueError,DbError,ParseError) as err:
            self.status.setPlainText(str(err));return
        self.pair=first,second
        sensors=[k for k,x in first.temperatures.items() if x.count>=5 and k in second.temperatures and second.temperatures[k].count>=5]
        self.sensor.addItems(sorted(sensors,key=lambda k:(not k.startswith('CPU '),k)))
        if self.sensor.count():self.sensor.setCurrentIndex(0)
        for name in sorted(first.rpm.keys() & second.rpm.keys()):self.fan.addItem(name,name)
        self.status.setPlainText('Pick the same temperature channel, confirm the conditions, then request a comparison.' if sensors else 'Not enough shared readings. Use a longer test with at least five real readings of the same sensor per run.')
        self.update_button()

    def suggest(self):
        if self.pair is None or not self.confirm.isChecked():return
        try:title,lines=analyze(*self.pair,self.sensor.currentText(),self.fan.currentData())
        except ValueError as err:self.status.setPlainText(str(err));return
        self.status.setPlainText(title+'\n\n'+'\n'.join(lines)+'\nThese are observed results, not a thermal safety check. Brief peaks may be missed. No fan settings changed.')
