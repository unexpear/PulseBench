# SPDX-License-Identifier: GPL-3.0-or-later
"""Local hardware profiles and time ranges used by cooling recommendations."""
import bisect
import hashlib
import json
import re
import time
from pathlib import Path

ROLES = ('Unassigned', 'CPU', 'GPU', 'Case', 'Radiator', 'Pump')


def identity(root=Path('/')):
    from telemetry import txt, gpu_devices, pci_identity
    sys = root/'sys'
    parts = [txt(root/'etc/machine-id'), txt(sys/'class/dmi/id/board_vendor'),
             txt(sys/'class/dmi/id/board_name')]
    parts += sorted(set(re.findall(r'^model name\s*:\s*(.+)$', txt(root/'proc/cpuinfo'), re.M)))
    parts += sorted(pci_identity(sys, gpu)[:2] for gpu in gpu_devices(root))
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def activate(db, key=None):
    key = key or identity()
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS machines(id TEXT PRIMARY KEY, config TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS learning_periods(start REAL PRIMARY KEY, machine TEXT, signature TEXT)')
        prev = current(db)
        if not prev or prev[0] != key:
            # Never silently attribute imported history or control permissions to a new PC.
            db.execute("INSERT OR REPLACE INTO preferences VALUES('fan_integration',0)")
            mark(db,key,load(db,key))
    return key


def current(db):
    return db.execute('SELECT machine,signature FROM learning_periods ORDER BY start DESC LIMIT 1').fetchone()


def load(db,key):
    row = db.execute('SELECT config FROM machines WHERE id=?',(key,)).fetchone()
    return json.loads(row[0]) if row else {}


def mark(db,key,cfg):
    signature = hashlib.sha256(json.dumps(cfg,sort_keys=True).encode()).hexdigest()
    if current(db) != (key,signature):
        db.execute('INSERT INTO learning_periods VALUES(?,?,?)',(time.time(),key,signature))


def save(db,key,cfg):
    if not key or current(db)[0] != key:
        raise ValueError('Active computer changed. Reopen hardware setup.')
    for role in cfg['roles'].values():
        if role not in ROLES[1:]:
            raise ValueError('Unknown fan role')
    with db:
        db.execute('INSERT OR REPLACE INTO machines VALUES(?,?)',(key,json.dumps(cfg)))
        mark(db,key,cfg)


def periods(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='learning_periods'").fetchone():
        return []
    return db.execute('SELECT start,machine,signature FROM learning_periods ORDER BY start').fetchall()


def learning_history(db,begin,end):
    from telemetry import iter_history
    spans = periods(db)
    if not spans:
        yield from iter_history(db,begin,end)
        return
    for i,(start,*profile) in enumerate(spans):
        if tuple(profile)!=spans[-1][1:]:continue
        stop=spans[i+1][0] if i+1<len(spans) else float('inf')
        if stop<=begin or start>end:continue
        for ts,row in iter_history(db,max(start,begin),min(stop,end)):
            if ts<stop:yield ts,row


def check_trial(db,start,end):
    spans=periods(db)
    if not spans:return
    i=bisect.bisect_right([x[0] for x in spans],start)-1
    if i<0 or spans[i][1:]!=spans[-1][1:] or (i+1<len(spans) and spans[i+1][0]<=end):
        raise ValueError('Choose runs recorded entirely under this computer and fan mapping.')


def assigned(roles):
    counts={}
    result={}
    for channel,role in sorted(roles.items()):
        counts[role]=counts.get(role,0)+1
        suffix='' if counts[role]==1 else ' '+str(counts[role])
        result[channel]=role+' fan'+suffix+' PWM %'
    return result


def historical_rise(parent,db,sensor):
    """Analyze up to 30 days on a reader connection, allowing cancellation."""
    import sqlite3,threading
    from curve_tools import learn
    from PySide6.QtWidgets import QProgressDialog
    from PySide6.QtCore import Qt,QTimer
    path=db.execute('PRAGMA database_list').fetchone()[2]
    end=db.execute('SELECT max(ts) FROM samples').fetchone()[0] or time.time()
    start=end-30*86400
    if not path:return learn(learning_history(db,start,end),sensor)
    dialog=QProgressDialog('Checking 30 days of matching history…','Cancel',0,0,parent)
    dialog.setWindowModality(Qt.WindowModal)
    stopped=threading.Event()
    result=[]
    def work():
        try:
            reader=sqlite3.connect(Path(path).as_uri()+'?mode=ro',uri=True)
            try:
                def rows():
                    for row in learning_history(reader,start,end):
                        if stopped.is_set():return
                        yield row
                result.append(learn(rows(),sensor))
            finally:reader.close()
        except Exception as e:result.append(str(e))
    timer=QTimer(dialog)
    timer.timeout.connect(lambda:dialog.accept() if result else None)
    timer.start(80)
    threading.Thread(target=work,daemon=True).start()
    dialog.exec()
    stopped.set();timer.stop();dialog.deleteLater()
    if not result:raise ValueError('Analysis cancelled.')
    if isinstance(result[0],str):raise ValueError(result[0])
    return result[0]
