# SPDX-License-Identifier: GPL-3.0-or-later
import temp_units as tu
"""Read-only discovery. Saving changes local labels and learning scope only."""
from pathlib import Path
import shutil
from guided import file_detected

from PySide6.QtWidgets import (QWizard,QWizardPage,QVBoxLayout,QLabel,QPlainTextEdit,
    QTableWidget,QTableWidgetItem,QHeaderView,QComboBox,QFormLayout,QMessageBox,QCheckBox)
from telemetry import Sensors,hardware_report
from hardware_profiles import ROLES,activate,load
from fan_pwm import discover,config_paths,auto_key,AUTO_SUFFIX
from cooling_sync import load_policy,MONITOR


AUTO_HINT=('For channels marked Auto, firmware controls fan speed. Linux reports the start setting only. '
           'Live PWM is unavailable. A relay reading this setting gets a fixed value even as RPM changes.')


def compatibility(sensor,values,mixes):
    lines=[]
    def check(label,available,hint):
        lines.append(label+'  ·  '+('Detected' if available else hint))
    for name,prefix in [('CPU temperature','CPU '),('GPU temperature','GPU ')]:
        check(name,any(k.startswith(prefix) and k.endswith(' °C') for k in values),
              'No readable temperature. Check the driver and sleeping devices.')
    check('Memory','RAM used %' in values,'Linux memory counters unavailable.')
    check('Fan speed',any(k.endswith(' RPM') for k in values),'No RPM input. Check the motherboard monitoring driver.')
    check('Fan duty',any(k.endswith(' PWM %') for k in values),'No readable PWM duty. RPM alone cannot establish duty.')
    if any(k.endswith(AUTO_SUFFIX) for k in values):
        lines.append(AUTO_HINT)
    from telemetry import gpu_devices,pci_identity,gpu_display,txt
    sys=sensor.root/'sys'
    for gpu in gpu_devices(sensor.root):
        prefix=gpu_display(sys,gpu)
        vendor,_,driver=pci_identity(sys,gpu)
        keys=[k[len(prefix):].strip() for k in values if k.startswith(prefix+' ')]
        lines.append('\n'+prefix+' · '+(driver or 'driver not reported'))
        if txt(gpu/'power/runtime_status') in ('suspended','suspending'):
            lines.append('Sleeping. Check again while the GPU is in use.')
        else:
            lines.append(', '.join(keys) or 'Inventory only. No readable telemetry.')
            if 'usage %' not in keys:
                lines.append('Check NVIDIA driver and nvidia-smi access.' if vendor=='0x10de' else
                             'GPU utilization is unavailable through this driver’s counters.')
    lines.append('')
    check('CoolerControl',any(file_detected(p) for p in config_paths()) or shutil.which('coolercontrold'),
          'No local configuration or daemon found. Linux sensors still work.')
    lines.append(f'Compatible Higher PWM assignments · {len(mixes)}. Analysis requires fresh CPU and GPU relay files.')
    check('MangoHud',shutil.which('mangohud'),'No native launcher found. Automatic game recording requires MangoHud and game launch setup.')
    from cooling_sync import PORT
    lines.append(f'CoolerControl loopback port · {PORT}. For live channel discovery use Cooling → CoolerControl with local reads enabled.')
    lines.append('Per-game traffic needs the optional network helper. System totals use Linux counters.')
    return '\n'.join(lines)


class Setup(QWizard):
    def __init__(self,w):
        super().__init__(w)
        self.db=w.db
        self.key=getattr(w.collector,'machine',None) or activate(w.db)
        self.old=load(self.db,self.key)
        self.setWindowTitle('PulseBench · Hardware setup')
        self.resize(830,620)
        self.setButtonText(QWizard.FinishButton,'Save this profile')
        sensor=Sensors()
        values=sensor.sample()
        self.channels=sensor.channels
        self.mixes=list(discover())
        def page(title,sub):
            p=QWizardPage()
            p.setTitle(title)
            p.setSubTitle(sub)
            self.addPage(p)
            return QVBoxLayout(p)
        policy='Monitor only' if load_policy(w.db)==MONITOR else 'Manual integration enabled'
        layout=page('Quick setup',policy+' · Choose a simple start or continue to advanced setup.')
        report=QPlainTextEdit()
        report.setReadOnly(True)
        from guided import health
        report.setPlainText('\n'.join(health(w))+ '\n'+compatibility(sensor,values,self.mixes)+'\n\n'+hardware_report())
        from guided import integration_page,quick_page
        quick_page(self,w,layout,values,report)
        integration_page(self,w,page)
        layout=page('Identify fan channels','Choose roles for graphs. These labels never change speeds. Zero RPM can mean a stopped fan or an unused header.')
        self.table=table=QTableWidget(len(self.channels),4)
        table.setHorizontalHeaderLabels(['Linux channel','RPM','PWM','Role'])
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
        self.boxes={}
        from faninspect import header_name
        for i,(key,channel) in enumerate(sorted(self.channels.items())):
            hint=header_name(key.split()[0],channel)
            name=(hint+' · ' if hint else '')+key
            prefix=key.split(' '+channel)[0]
            duty_key=prefix+' '+channel+' PWM %'
            duty=values.get(duty_key)
            start=values.get(auto_key(duty_key))
            pwm=f'{duty:.1f}%' if duty is not None else '—'
            if start is not None:pwm=f'Auto · start {start:.1f}%'
            for j,text in enumerate((name,str(values.get(key+' RPM','—')),pwm)):
                item=QTableWidgetItem(text)
                item.setToolTip(AUTO_HINT if j==2 and start is not None else text)
                table.setItem(i,j,item)
            box=QComboBox()
            box.addItems(ROLES)
            box.setToolTip("Select what is physically attached to the header. This affects graph labels and learned comparisons only.")
            guess='Unassigned'
            if key.startswith('GPU '):guess='GPU'
            elif hint=='CPU_FAN' or 'cpu_fan' in key.lower():guess='CPU'
            elif 'pump' in key.lower():guess='Pump'
            box.setCurrentText(self.old.get('roles',{}).get(key,guess))
            table.setCellWidget(i,3,box)
            self.boxes[key]=box
        table.resizeColumnsToContents()
        table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
        layout.addWidget(table)
        note=QLabel('No fan channels reported. You can skip this step.' if not self.channels else
                    'Review suggested roles. Channels sharing a role are numbered in Linux channel order. One shared header may report one fan.')
        note.setWordWrap(True)
        layout.addWidget(note)
        layout=page('Cooling analysis','Computer '+self.key[:10]+' · Recommendations use readings from this computer and matching assignments only.')
        form=QFormLayout()
        layout.addLayout(form)
        self.mix=QComboBox()
        self.mix.addItem('No attribution · show measured duty only','')
        for uid,channel,_,device,inputs in self.mixes:
            self.mix.addItem(f'{channel} · {device[:10]} · '+', '.join(f'{d[:8]} / {n}' for d,n in inputs),uid)
        self.mix.setCurrentIndex(max(0,self.mix.findData(self.old.get('binding',''))))
        form.addRow('CoolerControl Higher PWM mix',self.mix)
        self.sources={}
        for kind in ('CPU','GPU'):
            box=QComboBox()
            box.setMinimumContentsLength(22)
            box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            box.addItem('Choose matching source','')
            for k in sorted(values):
                if k.startswith(kind+' ') and k.endswith(' °C'):box.addItem(tu.label(k),k)
            box.setCurrentIndex(max(0,box.findData(self.old.get(kind.lower(),''))))
            self.sources[kind.lower()]=box
            form.addRow(kind+' temperature',box)
        msg=QLabel('Optional. Select a mix only if its header and both temperature sources match CoolerControl. Unverified, stale or missing inputs leave attribution unclear. No changes are sent to CoolerControl.')
        msg.setWordWrap(True)
        layout.addWidget(msg)
        self.confirm=QCheckBox('I verified the case header and sources in CoolerControl')
        self.confirm.setChecked(bool(self.old.get('binding')))
        for box in [self.mix,*self.sources.values(),*self.boxes.values()]:
            box.currentIndexChanged.connect(self.invalidate)
        layout.addWidget(self.confirm)
        layout.addStretch()

    def invalidate(self,*_):
        self.confirm.setChecked(False)

    def accept(self):
        roles={k:v for k,v in self.old.get('roles',{}).items() if k not in self.boxes}
        roles.update({k:b.currentText() for k,b in self.boxes.items() if b.currentIndex()})
        cfg={'roles':roles}
        binding=self.mix.currentData()
        if binding:
            channel=next(x[1] for x in self.mixes if x[0]==binding)
            cfg.update({k:b.currentData() for k,b in self.sources.items()})
            cfg['binding']=binding
            if (not self.confirm.isChecked() or not cfg['cpu'] or not cfg['gpu'] or
                any(list(roles.values()).count(k)!=1 for k in ('CPU','GPU','Case')) or
                not any(self.channels.get(k)==channel and v=='Case' for k,v in roles.items())):
                QMessageBox.warning(self,'Check assignments','Choose one CPU, GPU and matching case channel, confirm both temperature sources or disable attribution.')
                return
        changes=[]
        if self.old!=cfg:
            changes.append('Save fan labels and start a matching learning period for this mapping.\n'+
                ('\n'.join(f'{k} → {v}' for k,v in roles.items()) or 'No assigned channels')+
                ('\nTemperature inputs: '+cfg['cpu']+' and '+cfg['gpu'] if binding else '\nHigher PWM attribution off.'))
        if not self.apply_quick(changes,cfg):return
        super().accept()
