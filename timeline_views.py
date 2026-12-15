# SPDX-License-Identifier: GPL-3.0-or-later
import graph_axes
import temp_units as tu
import fan_pwm
import sample_codec
"""Timeline preset selection, custom visibility and explicit unit ranges."""
import json, math, re
from collections import Counter
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox,QComboBox,QMessageBox,QDialog,QLabel,QLineEdit,QListWidget,QListWidgetItem,
    QPushButton,QHBoxLayout,QVBoxLayout)
from theme import heading,role,SERIES
from game_context import GAME_KEYS,FPS_KEY,FRAME_KEY,AVG_KEY

PALETTE=(*SERIES,'#82dfed','#aad4a5','#f6a4ce','#a1aeff','#ffd5a1','#dddb94','#ffa7a0','#adcbfd')
STORE='timeline_custom_view'
CUSTOM_LABEL='Custom sensors'
PRESETS=('CPU + cooling','CPU load / RAM','Graphics adapters','Fan speeds','Storage','DIMM / board temperatures','Reported power','Wi-Fi','Gameplay + Wi-Fi','RAM usage','System usage','Ethernet','CPU clock','Battery','Logical CPU load','Memory and swap','GPU clocks',fan_pwm.PRESET)
PWM_GROUP=PRESETS.index(fan_pwm.PRESET)

def unit(key):
    return 'MiB/s' if key.endswith(' MiB/s') else key.rsplit(' ',1)[-1]

def is_cpu_temperature(key):
    return key.startswith('CPU ') and key.endswith(' °C')

def belongs(group,key):
    if group==0:return is_cpu_temperature(key)
    if group==1:return key in ('CPU usage %','RAM used %','RAM used GiB')
    if group==2:return key.startswith('GPU ') and key.endswith((' usage %',' VRAM used GiB',' VRAM used %',' VRAM total GiB',' °C',' RPM',' fan speed %',' W'))
    if group==PWM_GROUP:return key.endswith((' PWM %',fan_pwm.AUTO_SUFFIX)) or key==fan_pwm.HEAT
    if group==3:return key.endswith(' RPM')
    if group==4:return not key.startswith(('Wi-Fi [','Ethernet [')) and key.endswith((' MiB/s',' drive °C',' busy %'))
    if group==5:return key.endswith(' °C') and not is_cpu_temperature(key) and not key.startswith('GPU ') and not key.endswith(' drive °C')
    if group==6:return key.endswith(' W')
    if group==7:return key.startswith('Wi-Fi [')
    if group==11:return key.startswith('Ethernet [')
    if group==12:return key.startswith('CPU ') and key.endswith(' MHz')
    if group==14:return key.startswith('CPU ') and key.endswith(' load %')
    if group==15:return key.startswith(('RAM ','Swap ')) and key.endswith((' GiB',' %'))
    if group==16:return key.startswith('GPU ') and key.endswith(' MHz')
    if group==13:return key.startswith('Battery [')
    if group==10:return key in ('CPU usage %','RAM used %') or key.endswith(' busy %') or key.startswith('GPU ') and key.endswith((' usage %',' VRAM used %'))
    if group==9:return key.startswith('RAM ') and key.endswith(' °C') or key in ('RAM used GiB','RAM available GiB','RAM used %','RAM usable GiB')
    return group==8 and (key in GAME_KEYS or key.startswith('Wi-Fi ['))

def natural(key):
    return tuple((0,int(x)) if x.isdigit() else (1,x.casefold()) for x in re.split(r'(\d+)',key))

def default_series(group,available,rows=()):
    if group==3:return default_fans(available,rows,limit=5)
    keys=sorted((k for k in available if belongs(group,k)),key=natural)
    if group==PWM_GROUP:
        # Fixed startup settings are selectable for inspection, never
        # default lines alongside changing duty and thermal demand.
        keys=[k for k in keys if not k.endswith(fan_pwm.AUTO_SUFFIX)]
        preferred=[k for k in fan_pwm.KEYS if k in available]
        roles=[k for k in keys if k.startswith(('CPU fan','GPU fan','Case fan','Radiator fan','Pump fan')) and k not in preferred]
        return (preferred+roles)[:8] if preferred or roles else keys[:6]
    if group==12:keys.sort(key=lambda k:k!='CPU policy mean MHz')
    if group==15:keys.sort(key=lambda k:k not in ('RAM used GiB','RAM available GiB','Swap used GiB','RAM cached GiB','RAM buffers GiB'))
    if group==10:return keys
    if group==0:
        # Prefer clearly labeled package readings; otherwise use detected CPU temperatures.
        keys.sort(key=lambda k:not any(t in k.casefold() for t in ('tctl','package')))
        # CoolerControl's demand temperature copies the mapped CPU sensor.
        # Only hide that alias, never two independent sensors that happen to agree.
        alias='CPU demand °C'
        if alias in keys and len(keys)>1:
            if any(all(k in d and d[k]==d[alias] for _,d in rows if alias in d)
                   for k in keys if k!=alias):
                keys.remove(alias)
        return keys[:3]
    if group==8:
        fps=[k for k in (AVG_KEY,FPS_KEY,FRAME_KEY) if k in available]
        wifi=[k for k in keys if k.startswith('Wi-Fi [')]
        wifi.sort(key=lambda k:0 if k.endswith(' link state') else 1 if k.endswith(' dBm') else 2)
        return fps+wifi[:4]
    if group==2:
        usage=[k for k in keys if k.endswith(' usage %')]
        thermal=[k for k in keys if k.endswith(' °C')]
        vram=[k for k in keys if k.endswith(' VRAM used GiB')]
        return list(dict.fromkeys(usage[:2]+thermal[:2]+vram[:1]+keys))[:5]
    return keys[:5]

def default_fans(available,rows=(),limit=3):
    keys=sorted((k for k in available if k.endswith(' RPM')),key=natural)
    # Use the whole window so a stopped fan stays visible alongside its history.
    if len(keys)>limit:
        active={k for k in keys if any((d.get(k) or 0)>0 for _,d in reversed(rows))}
        keys.sort(key=lambda k:k not in active)
    return keys[:limit]

def save_view(db,selected,points_only):
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS '+STORE+'(id INTEGER PRIMARY KEY, data TEXT NOT NULL)')
        db.execute('INSERT OR REPLACE INTO '+STORE+' VALUES (1,?)',
                   (json.dumps({'selected':selected,'points':points_only}),))

def load_view(db):
    entry=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(STORE,)).fetchone()
    if not entry:return [],False
    row=db.execute('SELECT data FROM '+STORE+' WHERE id=1').fetchone()
    if not row:return [],False
    try:
        data=json.loads(row[0])
        selected=[k for k in data['selected'] if isinstance(k,str) and k]
        return list(dict.fromkeys(selected)),data.get('points') is True
    except (TypeError,ValueError,KeyError):return [],False

def latest_keys(db,limit=180):
    out=set()
    for raw, in db.execute('SELECT payload FROM samples ORDER BY ts DESC LIMIT ?',(limit,)):
        try:
            data=sample_codec.decode(db,raw)
            if isinstance(data,dict):out.update(data)
        except (ValueError,TypeError):continue
    return out

def scales(keys,rows,ref=0):
    """One numeric scale per unit (not one per line). Absent signals get no scale."""
    lows={};highs={}
    for _,values in rows:
        for k in keys:
            x=values.get(k)
            if type(x) not in (int,float) or not math.isfinite(x):continue
            u=unit(k);lows[u]=min(lows.get(u,x),x);highs[u]=max(highs.get(u,x),x)
    out={}
    for k in keys:
        u=unit(k)
        if u not in lows or u in out:continue
        if u=='%':out[u]=(0,100)
        elif u=='state':out[u]=(0,1)
        elif u=='dBm':
            lo,hi=lows[u],highs[u];pad=max(3,(hi-lo)*.10);out[u]=(lo-pad,min(0,hi+pad))
        elif u=='°C':
            lo,hi=lows[u],highs[u]
            if ref and any(is_cpu_temperature(k) for k in keys):lo,hi=min(lo,ref),max(hi,ref)
            pad=max(3,(hi-lo)*.12);out[u]=(lo-pad,hi+pad)
        else:
            lo,hi=min(0,lows[u]),max(1,highs[u]*1.12)
            out[u]=(lo,hi)
    return out

def short_label(key):
    return tu.label(_short_label(key))

def _short_label(key):
    from faninspect import header_name
    pwm=re.fullmatch(r'(\w+) \[[^]]+\] (fan\d+) PWM %',key)
    if pwm:
        name=header_name(*pwm.groups())
        if name:return name+' PWM %'
    m=re.fullmatch(r'(\w+) \[[^]]+\] (fan\d+) RPM',key)
    if m:
        name=header_name(*m.groups())
        if name:return name+' RPM'
    # Keep the measurement and channel. PCI addresses distinguish identical cards.
    key=re.sub(r'^GPU \[0000:([\da-fA-F:.]+)\] .*?(?:amdgpu \[[^]]+\] |(?=usage %|VRAM (?:used|total) (?:GiB|%)))',r'GPU \1 ',key)
    if key.startswith('GPU '):
        from resources import models
        m=re.match(r'GPU (\w\w:\w\w\.\d) ',key)
        if m:
            name=models().get('0000:'+m[1])
            if name:key=name+' '+key[m.end():]
    key=re.sub(r'^CPU k10temp \[[^]]+\] ', 'CPU ',key)
    return re.sub(r' \[[^]]+/[a-f0-9]{12}\] ', ' ',key)

def display_names(keys):
    labels={k:short_label(k) for k in keys}
    counts=Counter(labels.values())
    return {k:label if counts[label]==1 else tu.label(k) for k,label in labels.items()}

class SeriesDialog(QDialog):
    def __init__(self,parent,possible,selected,points,visible,board=False):
        super().__init__(parent)
        self.setWindowTitle('Timeline sensors');self.resize(680,505)
        c=QVBoxLayout(self);heading(c,'Choose dashboard charts' if board else 'Choose timeline sensors')
        intro=QLabel('Check any recorded sensor to overlay it on the same time axis. This creates a Custom view; the presets stay ready to use.')
        if board:intro.setText('Each selected reading gets a chart on this dashboard. Drag the charts to rearrange them.')
        intro.setWordWrap(True);c.addWidget(intro)
        self.db=None if board else getattr(parent,'db',None)
        library={}
        if self.db is not None:
            with self.db:
                self.db.execute('CREATE TABLE IF NOT EXISTS timeline_presets (name TEXT PRIMARY KEY COLLATE NOCASE, data TEXT NOT NULL)')
            for name,raw in self.db.execute('SELECT name,data FROM timeline_presets ORDER BY name'):
                try:
                    data=json.loads(raw)
                    if isinstance(data['selected'],list) and all(isinstance(k,str) for k in data['selected']):
                        library[name]=data
                        possible=set(possible)|set(data['selected'])
                except (KeyError,TypeError,ValueError):continue
            self.library=QComboBox()
            self.library.addItem('Current selection')
            self.library.addItems(list(library))
            self.library.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            self.initial=dict(selected=list(selected),points=points)
            self.library.currentIndexChanged.connect(self.load_named)
            self.title=QLineEdit()
            self.title.setPlaceholderText('Preset name')
            self.title.setMaxLength(80)
            bar=QHBoxLayout()
            bar.addWidget(self.library,1)
            bar.addWidget(self.title,1)
            for text,fn in [('Save preset',self.save_named),('Delete…',self.delete_named)]:
                btn=QPushButton(text)
                btn.clicked.connect(fn)
                bar.addWidget(btn)
            c.addLayout(bar)
        self.search=QLineEdit();self.search.setPlaceholderText('Filter by sensor, name, or unit');self.search.setAccessibleName('Filter sensors');c.addWidget(self.search)
        self.items=QListWidget();self.items.setAlternatingRowColors(True);self.items.setAccessibleName('Recorded sensors');c.addWidget(self.items,1)
        self.items.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        checked=set(selected)
        for key in sorted(set(possible)|checked,key=natural):
            prefix=short_label(key)
            label=(prefix+'  ·  '+tu.label(key) if prefix!=tu.label(key) else tu.label(key))+('' if key in visible else '  ·  No reading in this window')
            item=QListWidgetItem(label,self.items);item.setData(Qt.UserRole,key);item.setToolTip(label+" · "+graph_axes.explain(label))
            item.setFlags(item.flags()|Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if key in checked else Qt.Unchecked)
        self.points=QCheckBox('Show measured points only (hide connecting lines)')
        self.points.setChecked(points);c.addWidget(self.points)
        buttons=QHBoxLayout()
        clear=QPushButton('Clear selection');clear.clicked.connect(self.clear);buttons.addWidget(clear)
        self.count=QLabel();self.count.setObjectName('sub');buttons.addWidget(self.count);buttons.addStretch()
        cancel=QPushButton('Cancel');cancel.clicked.connect(self.reject);buttons.addWidget(cancel)
        self.apply=role(QPushButton('Show selected'));self.apply.clicked.connect(self.accept);buttons.addWidget(self.apply)
        c.addLayout(buttons)
        self.items.itemChanged.connect(self.update_count);self.search.textChanged.connect(self.filter)
        self.update_count()

    def load_named(self,index):
        data=self.initial
        if index:
            name=self.library.itemText(index)
            row=self.db.execute('SELECT data FROM timeline_presets WHERE name=?',(name,)).fetchone()
            if not row:return
            data=json.loads(row[0])
        self.title.setText(self.library.itemText(index) if index else '')
        keys=set(data['selected'])
        self.items.blockSignals(True)
        for i in range(self.items.count()):
            item=self.items.item(i)
            item.setCheckState(Qt.Checked if item.data(Qt.UserRole) in keys else Qt.Unchecked)
        self.items.blockSignals(False)
        self.points.setChecked(data.get('points') is True)
        self.search.clear()
        self.update_count()

    def save_named(self):
        name=self.title.text().strip()
        keys=self.selection()
        if not name or not keys:
            self.count.setText('Name the preset and select sensors first.')
            return
        existing=self.db.execute('SELECT name FROM timeline_presets WHERE name=?',(name,)).fetchone()
        if existing:
            name=existing[0]
            if QMessageBox.question(self,'Replace preset?',f'Update {name}?',QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)!=QMessageBox.Yes:return
        raw=json.dumps(dict(selected=keys,points=self.points.isChecked()))
        with self.db:self.db.execute('INSERT OR REPLACE INTO timeline_presets VALUES(?,?)',(name,raw))
        if not existing:self.library.addItem(name)
        self.library.setCurrentIndex(next(i for i in range(1,self.library.count()) if self.library.itemText(i)==name))
        self.count.setText('Saved · '+name[:24])

    def delete_named(self):
        i=self.library.currentIndex()
        if i<=0:return
        name=self.library.currentText()
        if QMessageBox.question(self,'Remove preset?',f'Delete {name}?',QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)!=QMessageBox.Yes:return
        with self.db:self.db.execute('DELETE FROM timeline_presets WHERE name=?',(name,))
        self.library.setCurrentIndex(0)
        self.library.removeItem(i)

    def selection(self):
        items=[self.items.item(i) for i in range(self.items.count())]
        return [i.data(Qt.UserRole) for i in items if i.checkState()==Qt.Checked]

    def clear(self):
        for n in range(self.items.count()):self.items.item(n).setCheckState(Qt.Unchecked)

    def filter(self,text):
        text=text.strip().casefold()
        for n in range(self.items.count()):
            i=self.items.item(n);i.setHidden(text not in i.text().casefold())

    def update_count(self,*_):
        self.count.setText(f'{len(self.selection())} selected' if self.items.count() else 'No readable sensors recorded yet')
