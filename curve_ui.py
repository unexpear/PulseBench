# SPDX-License-Identifier: GPL-3.0-or-later
import temp_units as tu
"""Review measured evidence before editing a local fan profile."""
from xml.etree.ElementTree import ParseError
from sqlite3 import Error
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QFormLayout,QComboBox,QSpinBox,QLabel,
    QCheckBox,QPushButton,QPlainTextEdit,QHBoxLayout)
from timeline_views import display_names,latest_keys
from hardware_profiles import learning_history as iter_history
from curve_tools import PRESETS,template,replay,capture,quietest
from fanadvice import trial
from theme import heading,role

class CurveGuide(QDialog):
    def __init__(self,editor):
        super().__init__(editor)
        self.db=editor.db
        self.bench=editor.bench
        self.setWindowTitle('Fan presets and recommendations')
        self.resize(715,570)
        col=QVBoxLayout(self)
        heading(col,'Choose a curve for a temperature target')
        form=QFormLayout()
        col.addLayout(form)
        def box(label):
            b=QComboBox()
            b.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            b.setMinimumContentsLength(18)
            form.addRow(label,b)
            return b
        def number(label,low,high,value,suffix):
            n=tu.spin(label=='Peak headroom') if suffix==' °C' else QSpinBox()
            n.setRange(low,high)
            n.setValue(value)
            if suffix!=' °C':n.setSuffix(suffix)
            form.addRow(label,n)
            return n
        self.method=box('Starting point')
        self.method.addItems([*PRESETS,'Adaptive · recent temperature rises',
            'Lowest RPM · tagged captures','Lowest RPM · tagged benchmarks','Custom · start blank'])
        self.method.setCurrentIndex(1)
        self.target=number('Keep below',55,95,editor.target,' °C')
        self.margin=number('Peak headroom',0,10,editor.margin,' °C')
        self.floor=number('Minimum duty (verify before use)',1,100,editor.floor,'%')
        self.a=box('Run A')
        self.b=box('Run B')
        self.sensor=box('Temperature')
        self.second=box('Also consider GPU')
        self.fan=box('Fan speed')
        self.confirm=QCheckBox('I matched the workload, fan group, RPM channel and temperature source.')
        col.addWidget(self.confirm)
        self.note=QLabel()
        self.note.setWordWrap(True)
        col.addWidget(self.note)
        self.result=QPlainTextEdit()
        self.result.setReadOnly(True)
        col.addWidget(self.result,1)
        row=QHBoxLayout()
        col.addLayout(row)
        for text,action in [('Preview',self.preview),('Use in worksheet',self.accept),('Cancel',self.reject)]:
            button=QPushButton(text)
            button.clicked.connect(action)
            row.addWidget(button)
            if action==self.accept:self.use=role(button)
        self.form=form
        self.method.currentIndexChanged.connect(self.setup)
        for field in (self.target,self.margin,self.floor):field.valueChanged.connect(self.invalidate)
        for field in (self.sensor,self.second,self.fan):field.currentIndexChanged.connect(self.reset)
        for field in (self.a,self.b):field.currentIndexChanged.connect(self.channels)
        self.confirm.toggled.connect(self.invalidate)
        self.setup()

    def invalidate(self,*_):
        self.draft=None
        self.use.setEnabled(False)
        self.result.setPlaceholderText('Choose inputs and click Preview. No fan settings will change.')
        self.result.clear()

    def reset(self,*_):
        self.confirm.setChecked(False)
        self.invalidate()

    def setup(self,*_):
        idx=self.method.currentIndex()
        compare=idx in (4,5)
        for field,show in ((self.a,compare),(self.b,compare),(self.sensor,idx!=6),
                           (self.second,idx!=6),(self.fan,compare),(self.margin,compare),(self.floor,idx<4),(self.target,idx!=6)):
            self.form.setRowVisible(field,show)
        self.confirm.setVisible(compare)
        self.a.blockSignals(True)
        self.b.blockSignals(True)
        for box in (self.a,self.b,self.sensor,self.fan):box.clear()
        if compare:
            sql=("SELECT id,label FROM captures WHERE status='Complete' AND cooling!='null'" if idx==4 else
                 """SELECT id,profile FROM benchmark_runs WHERE status='Complete' AND context LIKE '%"fan_curve_snapshot"%'""")
            for uid,label in self.db.execute(sql+' ORDER BY id DESC'):
                for box in (self.a,self.b):box.addItem(f'#{uid} · {label}',uid)
            self.b.setCurrentIndex(1 if self.b.count()>1 else -1)
            self.note.setText('Tag two different curves during comparable runs. Record at least 60 seconds and 12 samples each. Prefer 1–5 s intervals. Benchmarks need 3 matching passes. RPM estimates relative noise only. Peaks between samples can be missed.')
        elif idx==3:self.note.setText('Uses up to 30 days of matching hardware and fan history to advance the Quiet ramp where temperatures rise quickly. Preview replays the draft against past readings. This estimate needs testing under your workload.')
        elif idx==6:self.note.setText('Start with empty points. Keep the existing header and fan type.')
        else:self.note.setText('Starting points only. Check the minimum duty that reliably starts your fans and the limits for your hardware. The target is not guaranteed.')
        self.a.blockSignals(False)
        self.b.blockSignals(False)
        self.channels()
        if idx<3 or idx==6:self.preview()

    def channels(self,*_):
        idx=self.method.currentIndex()
        compare=idx in (4,5)
        self.second.clear()
        self.second.addItem('Single sensor')
        self.sensor.clear()
        self.fan.clear()
        if idx!=6:
            if compare:
                sql=('SELECT start,end FROM captures WHERE id=?' if idx==4 else
                     'SELECT started,ended FROM benchmark_runs WHERE id=?')
                shared=[]
                for run in (self.a,self.b):
                    span=self.db.execute(sql,(run.currentData(),)).fetchone()
                    keys=set()
                    if span:
                        for _,data in iter_history(self.db,span[0],min(span[0]+300,span[1])):
                            keys.update(data)
                    shared.append(keys)
                keys=shared[0]&shared[1]
            else:keys=latest_keys(self.db,3600 if idx==3 else 180)
            names=display_names(keys)
            for key in sorted(keys,key=lambda k:(not k.startswith('CPU '),names[k])):
                if key.endswith(' °C'):self.sensor.addItem(names[key],key)
                if key.startswith('GPU ') and key.endswith(' °C'):self.second.addItem('Maximum with '+names[key],key)
                if key.endswith(' RPM'):self.fan.addItem(names[key],key)
            if compare:self.fan.setCurrentIndex(-1)
        self.reset()

    def preview(self):
        self.invalidate()
        i=self.method.currentIndex()
        target=self.target.value()
        sensor=self.sensor.currentData()
        lines=[]
        try:
            second=self.second.currentData()
            if second and i!=6:
                if not sensor or not sensor.startswith('CPU '):raise ValueError('Select a CPU temperature first to combine CPU and GPU readings.')
                sensor=(sensor,second)
            if i==6:
                draft=dict(name='',points=[])
            elif i<4:
                rise=0
                bands=None
                if i==3:
                    if not sensor:raise ValueError('Record a temperature channel first.')
                    from hardware_profiles import historical_rise
                    rise,count,bands,histogram=historical_rise(self,self.db,sensor)
                    lines.append(f'{count} warming windows · 95th percentile rise {tu.delta(rise):.1f} {tu.symbol()} in about 20 s')
                name=self.method.currentText() if i<3 else 'Adaptive'
                points=template(name if i<3 else 'Quiet',target,self.floor.value(),rise,bands)
                if i==3:
                    from knowledge import confidence
                    evidence=min([count]+[n for _,n in bands.values()])
                    lines.append(f'{confidence(evidence)} confidence in the rise estimate · based on {evidence} or more rises per estimate. Cooling performance needs a trial.')
                    lines.append(replay(points,histogram))
                    lines.append('Local 95th percentile rises by starting temperature · bands with fewer than 10 rises use the overall estimate.')
                    for low,(local,n) in sorted(bands.items()):
                        lines.append(f'{tu.absolute(low):g}–{tu.absolute(low+5):g} {tu.symbol()} · +{tu.delta(local):.1f} {tu.symbol()} ({n} rises)')
                lines.append('Smooth ramp sampled into editable points. Review these before sending.')
                draft=dict(name=f'{name} {tu.absolute(target):g}{tu.symbol()}',points=points)
                if sensor:draft['sensor']=self.sensor.currentText()
                lines.append(f'Full duty at {tu.absolute(points[-1][0]):g} {tu.symbol()}. Verify temperatures and actual fan speeds after testing.')
            else:
                ids=[box.currentData() for box in (self.a,self.b)]
                if not all(ids):raise ValueError('Tag two runs with the curves you actually used first.')
                if not self.confirm.isChecked():raise ValueError('Confirm the conditions and channels first.')
                channels=(sensor,self.fan.currentData())
                if not all(channels):raise ValueError('Select shared temperature and RPM channels first.')
                pair=[capture(self.db,x,channels) if i==4 else
                      trial(self.db,x,self.bench.result_xml((x,)),all_fans=True,channels=channels) for x in ids]
                best,lines=quietest(pair,sensor,self.fan.currentData(),target,self.margin.value())
                if not best:
                    self.result.setPlainText('Neither curve met the criteria. No suggestion.\n'+'\n'.join(lines))
                    return
                draft=dict(best.curve,name=f'Under {tu.absolute(target):g}{tu.symbol()} · run {best.uid}')
                lines.append(f"Header · {draft['header']} · source {draft['sensor']}")
                lines.append('Low confidence · one pair of measured trials. Repeat under the same conditions to check consistency.')
                lines.append(f'Lowest qualifying mean RPM from run #{best.uid}. Only tested conditions are represented.')
            if second and i!=6:
                lines.append('Uses the hotter of the selected CPU and GPU readings. Confirm the same two sensors when sending to CoolerControl.')
                draft['sensor']='Max · '+self.sensor.currentText()+' + '+self.second.currentText().removeprefix('Maximum with ')
            lines.append('  ·  '.join(f'{tu.absolute(t):g} {tu.symbol()} → {v}%' for t,v in draft['points']) or 'Blank custom curve')
            self.result.setPlainText('\n'.join(lines))
            self.draft=draft
            self.use.setEnabled(True)
        except (ValueError,TypeError,KeyError,Error,ParseError,OSError) as exc:
            self.result.setPlainText(str(exc))
