# SPDX-License-Identifier: GPL-3.0-or-later
import temp_units as tu
import fan_pwm
import recorder_state
import auto_frames
import traffic_view
import math, json, argparse, bisect, fcntl, html, os, shutil, sqlite3, subprocess, sys, tempfile, threading, time
import errno, stat
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from PySide6.QtCore import QDateTime, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel,
    QDateTimeEdit, QDialog, QDialogButtonBox, QMainWindow, QMenu, QMessageBox, QPushButton, QLineEdit, QListWidget, QListWidgetItem, QTextBrowser, QSizePolicy, QScrollArea, QSpinBox, QSystemTrayIcon, QTabWidget, QVBoxLayout, QWidget)
from chart_time import DAY,MIN_SPAN,MAX_SPAN,QTIME_FORMAT,bound_span,clock,span_label,stamp_text,tick_list,zoom_end
from theme import heading as dialog_heading
from theme import ACCENT,GRID,MUTED,PLOT,SERIES,WARN,PULSE_SVG,apply as apply_theme,role
from game_context import GAME_KEYS,overlay_samples
from process_context import OFF,CAPTURES,NETWORK,Tracker,policy as process_policy,store as save_process_context
from timeline_views import (CUSTOM_LABEL,PALETTE,PRESETS,PWM_GROUP,SeriesDialog,belongs,default_fans,default_series,
    is_cpu_temperature as cpu_temp,latest_keys,load_view,save_view,scales,natural,display_names,unit as axes)
from telemetry import MIB, size_limit, database_usage, trim_size, recording_period, RECORDING_PERIODS, memory_usage, PERIOD, RETENTION, Sensors, connect, history, prepare, record, prune, preferences
from cooling_ui import Cooling
from bench_ui import Benchmarks
from capture_ui import Capture, jumps
from settings_ui import Settings, SPANS, SPIKE_MULTIPLIERS
from storage import DB as DATA_DB, activate as activate_storage

NAME = 'PulseBench'
VERSION = '0.7.9'
COLORS = PALETTE
GROUPS = (*PRESETS,CUSTOM_LABEL)
CUSTOM = len(PRESETS)

def state_dir():
    return Path(os.environ.get('XDG_STATE_HOME') or Path.home()/'.local/state')/'pulsebench'

def when(t):
    return stamp_text(t)

def icon(paused=False):
    px=QPixmap(64,64); px.fill(Qt.transparent)
    p=QPainter(px);p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen);p.setBrush(QColor('#141c26'));p.drawRoundedRect(QRectF(2,2,60,60),15,15)
    pen=QPen(QColor(WARN if paused else ACCENT),5)
    pen.setJoinStyle(Qt.RoundJoin);pen.setCapStyle(Qt.RoundCap);p.setPen(pen)
    if paused:
        p.drawLine(25,20,25,44);p.drawLine(39,20,39,44)
    else:
        shape=QPainterPath(QPointF(12,36))
        for point in ((23,36),(28,22),(37,45),(43,32),(52,32)): shape.lineTo(*point)
        p.drawPath(shape)
    p.end(); return QIcon(px)

class Collector(threading.Thread):
    def __init__(self, database):
        super().__init__(daemon=True)
        self.db = database; self.cv=threading.Condition(); self.paused=False
        self.done=False; self.error=''; self.generation=0; self.requested=False
        self.last_saved=None; self.last_saved_mono=None; self.seen_readings=False
        self.period=PERIOD
        self.prune_generation=0
        self.storage_full=False
        self.trim_retry=0
        self.trim_limit=None
        self.period_set=False
        self.align_next=False
    def trim_for_sample(self,db,ts,now):
        # Once protected history alone exceeds the target, an unsuccessful
        # search for reclaimable rows can walk the entire database. Batch
        # background cleanup in that case, even at one-second recording.
        limit=size_limit(db)
        if not limit or database_usage(db)[0]<=limit*MIB:
            self.trim_retry=0
            return 0,False
        if self.trim_limit==limit and now<self.trim_retry:
            return 0,True
        removed=trim_size(db,latest=ts)
        full=database_usage(db)[0]>limit*MIB
        self.trim_limit=limit
        self.trim_retry=now+60 if full else 0
        return removed,full
    def set_period(self,seconds):
        if seconds not in RECORDING_PERIODS:raise ValueError('Unsupported recording interval')
        with self.cv:
            self.period_set=True
            if seconds!=self.period:
                self.period=seconds
                self.align_next=True
                self.generation+=1
                self.cv.notify()
    def set_paused(self,value):
        with self.cv:
            self.align_next=False
            self.paused=value; self.generation+=1; self.cv.notify()
    def sample_now(self):
        with self.cv:
            self.requested=True;self.cv.notify()
    def close(self):
        with self.cv:
            self.done=True; self.cv.notify()
    def run(self):
        while not self.done:
            self.collect()
            if not self.done:
                with self.cv:
                    self.cv.wait_for(lambda:self.done,timeout=5)
    def collect(self):
        # On Linux niceness applies to the calling thread. Don't lower the GUI
        # or make the foreground benchmark compete at a higher priority.
        try: os.setpriority(os.PRIO_PROCESS,0,8)
        except OSError: pass
        try:
            with connect(self.db) as db:
                with self.cv:
                    if not self.period_set:self.period=recording_period(db)
                due=time.monotonic(); next_prune=0; generation=-1
                tracker=None; old_policy=None
                frames=auto_frames.FrameReader()
                while True:
                    frames.cleanup(time.time())
                    with self.cv:
                        if self.done: return
                        now=time.monotonic()
                        housekeeping=now>=next_prune
                        forced=False
                        if not housekeeping:
                            if self.paused:
                                self.cv.wait(min(60,next_prune-now));continue
                            if generation!=self.generation:
                                generation=self.generation
                                period=self.period
                                sensor=Sensors(period=period)
                                tracker=None
                                due=now
                                if self.align_next and self.last_saved_mono is not None:
                                    due=max(now,self.last_saved_mono+period)
                                self.align_next=False
                            delay=min(due,next_prune)-now
                            if delay>0 and not self.requested:
                                self.cv.wait(delay);continue
                            forced=self.requested and now<due
                            self.requested=False
                    if housekeeping:
                        try:
                            deleted=prune(db)
                            db.commit()
                            if deleted:self.prune_generation+=1
                            self.error=''
                        except Exception as e:
                            self.error=str(e);db.rollback()
                        next_prune=time.monotonic()+3600
                        continue
                    started=time.monotonic(); ts=time.time()
                    try:
                        if hasattr(self,'machine'):
                            from hardware_profiles import load
                            sensor.mapping=load(db,self.machine)
                        readings=sensor.sample(started)
                        proc_data=None
                        try:
                            current=process_policy(db)
                            if current!=old_policy:tracker=None;old_policy=current
                            mode=current[0]
                            if mode==CAPTURES:
                                capture_active=db.execute("SELECT 1 FROM captures WHERE end IS NULL AND start<=? LIMIT 1",(ts,)).fetchone()
                                benchmark_active=db.execute("SELECT 1 FROM benchmark_runs WHERE status='Running' AND started<=? LIMIT 1",(ts,)).fetchone()
                                if not (capture_active or benchmark_active):mode=OFF
                            if mode!=OFF:
                                if tracker is None:tracker=Tracker()
                                proc_data=tracker.collect(period,network_only=True) if mode==NETWORK else tracker.collect(period)
                            else:tracker=None
                        except (OSError,ValueError,RuntimeError,sqlite3.Error):
                            # Optional metadata must not interrupt the sensor stream.
                            tracker=None
                        frame_batch={}
                        try:
                            if auto_frames.switch().is_file():frame_batch=frames.poll(time.time(),period)
                        except (OSError,ValueError,OverflowError):pass
                        with self.cv: keep=not self.paused and not self.done and generation==self.generation
                        if keep:
                            record(db,ts,readings,period)
                            if frame_batch:auto_frames.save(db,ts,frame_batch)
                            if proc_data is not None:
                                try:save_process_context(db,ts,proc_data,current)
                                except (sqlite3.Error,ValueError):pass
                            deleted,full=self.trim_for_sample(db,ts,time.monotonic())
                            db.commit()
                            self.storage_full=full
                            if deleted:self.prune_generation+=1
                            self.seen_readings |= bool(readings)
                            self.last_saved_mono=time.monotonic()
                            self.last_saved=ts
                        self.error=''
                    except Exception as e:
                        self.error=str(e); db.rollback()
                    if not forced:due=(started if started-due>period else due)+period
        except Exception as e: self.error=str(e)

class Plot(QWidget):
    def __init__(self, wnd):
        super().__init__(); self.wnd=wnd;self.setMinimumHeight(155);self.setMouseTracking(True);self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Timeline chart. Use left and right arrows to step through recorded readings.")
        self.series=[];self.rows=[];self.timestamps=[];self.t0=0;self.t1=1;self.selected=None
        self.limits={}
        self.setToolTip('Scroll to zoom time around the pointer. Drag to pan. Click to freeze. Use Axes to set the vertical range for each unit.')
        self.pwm_bands=[];self.unit_scales={};self.press=None;self.moved=False; self.initial_end=0
    def area(self):
        right=76 if len(self.unit_scales)>1 or (self.wnd.traffic_choice and len(self.wnd.graph.unit_scales)>1) else 29
        top=14 if self is self.wnd.fans and self.wnd.group==PWM_GROUP else 28
        return QRectF(74,top,max(1,self.width()-74-right),max(1,self.height()-top-32))
    def series_color(self,index):
        if self is self.wnd.fans and self.wnd.group==PWM_GROUP:
            index+=len(self.wnd.graph.series)
        return COLORS[index%len(COLORS)]
    def set_data(self, rows, keys, t0, t1):
        self.rows=rows; self.timestamps=[ts for ts,_ in rows]; self.series=keys
        self.t0=t0;self.t1=t1;self.unit_scales=scales(keys,rows,self.wnd.prefs['cpu_reference'])
        for unit in self.unit_scales:
            if unit in self.limits:self.unit_scales[unit]=self.limits[unit]
        self.pwm_bands=fan_pwm.bands(rows) if self is self.wnd.graph and self.wnd.group==PWM_GROUP else []
        if self.selected and self.selected not in self.timestamps: self.selected=None
        self.update()
    def near(self, x):
        if not self.timestamps: return None
        rect=self.area()
        t=self.t0+(x-rect.left())/rect.width()*(self.t1-self.t0)
        i=bisect.bisect_left(self.timestamps,t)
        return min(range(max(0,i-1),min(len(self.timestamps),i+1)),key=lambda j:abs(t-self.timestamps[j]))
    def choose(self,index):
        if index is None: return
        self.wnd.pin_sample(*self.rows[index])
    def mousePressEvent(self,e):
        if e.button()==Qt.LeftButton:
            self.press=e.position().x();self.initial_end=self.wnd.end;self.moved=False
    def mouseMoveEvent(self,e):
        x=e.position().x()
        if self.press is not None and abs(x-self.press)>7:
            self.moved=True
            self.wnd.pan(self.initial_end-(x-self.press)/self.area().width()*self.wnd.span)
        elif self.press is None and self.area().contains(e.position()):
            self.choose(self.near(x))
    def mouseReleaseEvent(self,e):
        if self.press is not None and not self.moved:
            self.wnd.freeze();self.choose(self.near(e.position().x()))
        self.press=None
    def wheelEvent(self,e):
        area=self.area()
        self.wnd.zoom(0.72 if e.angleDelta().y()>0 else 1.38,(e.position().x()-area.left())/area.width());e.accept()
    def keyPressEvent(self,event):
        key=event.key()
        if self.timestamps and key in (Qt.Key_Left,Qt.Key_Right,Qt.Key_Home,Qt.Key_End):
            if key==Qt.Key_Home:i=0
            elif key==Qt.Key_End:i=len(self.timestamps)-1
            elif self.selected is None:i=len(self.timestamps)-1 if key==Qt.Key_Left else 0
            else:i=bisect.bisect_left(self.timestamps,self.selected)+(1 if key==Qt.Key_Right else -1)
            self.wnd.freeze()
            self.choose(min(len(self.timestamps)-1,max(0,i)))
            event.accept()
        else:super().keyPressEvent(event)

    def paintEvent(self,event):
        p=QPainter(self);p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen);p.setBrush(QColor(PLOT));p.drawRoundedRect(QRectF(self.rect()).adjusted(0,0,-1,-1),12,12)
        a=self.area()
        by_unit=self.unit_scales
        tracks=[k for k in self.series if axes(k) in by_unit]
        units=list(by_unit)
        unit_colors={u:QColor(self.series_color(next(j for j,k in enumerate(self.series) if axes(k)==u))) for u in units}
        ranges={k:by_unit[axes(k)] for k in tracks}
        def x(t): return a.left()+a.width()*(t-self.t0)/(self.t1-self.t0)
        def y(k,v):
            bottom, top=ranges[k]; return a.bottom()-a.height()*(v-bottom)/(top-bottom)
        p.setFont(QFont('sans-serif',9))
        if self.pwm_bands:fan_pwm.paint(p,a,x,self.pwm_bands)
        for b0,b1,kind in self.wnd.intervals:
            x0=max(a.left(),x(b0));x1=min(a.right(),x(b1))
            if x1>x0: p.fillRect(QRectF(x0,a.top(),max(1,x1-x0),a.height()),
                                  QColor(79,168,230,32) if kind=='bench' else QColor(215,170,109,30))
        # Keep labels legible on the short fan track as well as the large plot.
        intervals=max(1,min(4,int(a.height()//23)))
        for i in range(intervals+1):
            fy=i/intervals; line=a.top()+a.height()*fy
            p.setPen(QColor(GRID));p.drawLine(QPointF(a.left(),line),QPointF(a.right(),line))
            for side,u in enumerate(units[:2]):
                low,high=by_unit[u];v=high-(high-low)*fy
                fmt='.4g' if high-low<1 else '.0f' if high-low>=35 else '.1f'
                if u=='state':
                    if i not in (0,intervals):continue
                    label='Up' if i==0 else 'Down'
                else:label=f'{tu.value(u,v):{fmt}} {tu.label(u)}'
                p.setPen(unit_colors[u])
                if side==0:p.drawText(QRectF(2,line-8,66,17),Qt.AlignRight,label)
                else:p.drawText(QRectF(a.right()+8,line-8,66,17),Qt.AlignLeft,label)
        for tick,label_text in tick_list(self.t0,self.t1,a.width()):
            xx=x(tick)
            p.setPen(QColor(GRID));p.drawLine(QPointF(xx,a.top()),QPointF(xx,a.bottom()))
            if self is self.wnd.traffic_plot or (not self.wnd.traffic_choice and (self is not self.wnd.graph or not self.wnd.fans.isVisible())):
                p.setPen(QColor(MUTED))
                label_width=p.fontMetrics().horizontalAdvance(label_text)+8
                left=max(3,min(xx-label_width/2,self.width()-label_width-3))
                p.drawText(QRectF(left,a.bottom()+7,label_width,20),Qt.AlignCenter,label_text)
        if self is self.wnd.traffic_plot:
            traffic_view.paint(self,p,a,x,y,COLORS)
            return
        ref=self.wnd.prefs['cpu_reference']
        ref_key=next((k for k in tracks if cpu_temp(k)),None)
        if ref and ref_key and ranges[ref_key][0]<=ref<=ranges[ref_key][1]:
            yy=y(ref_key,ref); pen=QPen(QColor('#8ea4b0'),1,Qt.DashLine);p.setPen(pen)
            p.drawLine(QPointF(a.left(),yy),QPointF(a.right(),yy))
            p.drawText(QRectF(a.right()-118,yy-19,114,18),Qt.AlignRight,f'{tu.absolute(ref):g}{tu.symbol()} reference')
        p.save();p.setClipRect(a.adjusted(-3,-3,3,3))
        for j,k in enumerate(self.series):
            if k not in ranges:continue
            color=QColor(self.series_color(j))
            path=QPainterPath();valid=[];prev=None
            for ts,data in self.rows:
                if k not in data:
                    if (k in GAME_KEYS and not GAME_KEYS.intersection(data)) or (k not in GAME_KEYS and data and data.keys()<=GAME_KEYS):continue
                    prev=None;continue
                point=QPointF(x(ts),y(k,data[k]))
                gap=2 if k in GAME_KEYS else getattr(data,'period',PERIOD)*1.65
                if k not in GAME_KEYS:gap=max(gap,getattr(data,'plot_width',0)*2)
                if prev is None or ts-prev>gap or getattr(data,'break_before',False): path.moveTo(point)
                else: path.lineTo(point)
                valid.append(point);prev=ts
            if not (self.wnd.group==CUSTOM and self.wnd.points_only):
                link=QColor(color);link.setAlpha(118)
                if k in (fan_pwm.CASE,fan_pwm.HEAT):
                    p.setPen(QPen(color,3 if k==fan_pwm.CASE else 1.7,Qt.DashLine if k==fan_pwm.HEAT else Qt.SolidLine))
                else:p.setPen(QPen(link,1.05))
                p.setBrush(Qt.NoBrush);p.drawPath(path)
            p.setPen(Qt.NoPen);p.setBrush(color)
            if k==fan_pwm.HEAT and not self.wnd.points_only and len(valid)>1:
                p.setPen(QPen(color,1));p.drawPoints(QPolygonF(valid))
            elif len(valid)<250:
                for point in valid: p.drawEllipse(point,2.45,2.45)
            else:
                # Keep isolated samples visible without synthesizing missing readings.
                p.setPen(QPen(color,1))
                p.drawPoints(QPolygonF(valid))
            # Mark observed highs and upward jumps without smoothing or inventing points.
            if valid:
                pk=min(valid,key=lambda q:q.y())
                p.setPen(QPen(QColor('#eff7f9'),1));p.setBrush(color)
                p.drawEllipse(pk,4.2,4.2)
                multiplier=SPIKE_MULTIPLIERS[self.wnd.prefs['spike_sensitivity']]
                if multiplier and len(self.rows)<=1000:
                    p.setPen(Qt.NoPen);p.setBrush(QColor(WARN))
                    for ts,v in jumps(self.rows,k,multiplier):
                        xx=x(ts);yy=y(k,v)
                        p.drawPolygon(QPolygonF([QPointF(xx,yy-8),QPointF(xx-4,yy-3),QPointF(xx+4,yy-3)]))
        if self.selected is not None:
            at=x(self.selected);p.setPen(QPen(QColor('#eff7f9'),1,Qt.DashLine))
            p.drawLine(QPointF(at,a.top()),QPointF(at,a.bottom()))
            i=bisect.bisect_left(self.timestamps,self.selected)
            if i<len(self.rows):
                for j,k in enumerate(self.series):
                    data=self.rows[i][1]
                    if k in data and k in ranges:
                        p.setPen(QPen(QColor('#e6f4f9'),1));p.setBrush(QColor(self.series_color(j)))
                        p.drawEllipse(QPointF(at,y(k,data[k])),4,4)
        p.restore()
        if not ranges:
            p.setPen(QColor(MUTED))
            text=('Open Sensors to choose chart lines' if not self.series and self.wnd.group==CUSTOM else
                  'No readings here yet' if not self.rows else 'No selected readings in this time range')
            p.drawText(a,Qt.AlignCenter,text)
        elif len(units)>1:
            p.setPen(QColor(MUTED))
            message='Separate scales by unit' if len(units)==2 else f'{len(units)} independent scales · ranges in legend below'
            p.drawText(QRectF(a.left(),4,a.width(),19),Qt.AlignLeft,message)
        if self.hasFocus():
            p.setPen(QPen(QColor(ACCENT),1));p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1,1,-2,-2),12,12)
        p.end()

def desktop_quote(path):
    # Exec field is parsed by the desktop launcher, not by a shell.
    s=str(path).replace('%','%%')
    for c in ('\\','"','`','$'): s=s.replace(c,'\\'+c)
    return '"'+s+'"'

def integration_folder():
    return Path(os.environ.get('XDG_CONFIG_HOME') or Path.home()/'.config')/'autostart'

def install_paths():
    base=Path(os.environ.get('XDG_DATA_HOME') or Path.home()/'.local/share')
    return base,base/'pulsebench'/'app'/'PulseBench'

def startup_state():
    entry=integration_folder()/'io.pulsebench.Recorder.desktop'
    try:
        if entry.is_symlink() or (entry.exists() and not entry.is_file()):
            return False,False
        return entry.is_file(),True
    except OSError:
        return False,False

def write_autostart(enable,dest,transaction=None):
    target=integration_folder()/'io.pulsebench.Recorder.desktop'
    if not startup_state()[1]:
        raise OSError('Cannot safely change the login entry. Check permissions and linked files.')
    text='[Desktop Entry]\nType=Application\nName=PulseBench\nExec='+desktop_quote(dest)+' --startup\nTerminal=false\n'
    if transaction is not None:
        if enable:transaction.stage(target).write_text(text,encoding='utf-8')
        elif target.exists():transaction.stage(target)  # no replacement means removal
        return
    if not enable:
        target.unlink(missing_ok=True)
        return
    target.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as workspace:
        staged=Path(workspace)/'entry'
        staged.write_text(text,encoding='utf-8')
        if not startup_state()[1]:
            raise OSError('Login entry changed during setup.')
        os.replace(staged,target)

def _install_stamp(path):
    """Identify an installed entry without following a replaced symlink."""
    def identity(p):
        try:s=p.lstat()
        except FileNotFoundError:return None
        return s.st_mode,s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns
    info=identity(path)
    if info is None:return None
    return info,identity(path/'PulseBench') if stat.S_ISDIR(info[0]) else None

def _place_entry(source,target):
    # Link regular files without clobbering an entry created concurrently.
    # Some home filesystems only support same-directory rename.
    if not stat.S_ISDIR(source.lstat().st_mode):
        try:
            os.link(source,target,follow_symlinks=False)
            return
        except OSError as e:
            if e.errno not in (errno.EOPNOTSUPP,errno.EPERM,errno.ENOSYS):raise
    if os.path.lexists(target):raise FileExistsError(f'{target} changed during setup.')
    os.replace(source,target)

class _InstallTransaction:
    """Stage on each target filesystem and hold backups through first launch."""
    def __init__(self):
        self.stages=[]
        self.changed=[]
        self.lock=None

    def begin(self,root):
        root.mkdir(parents=True,exist_ok=True)
        self.lock=os.open(root,os.O_DIRECTORY|os.O_NOFOLLOW)
        try:fcntl.flock(self.lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise RuntimeError('Another PulseBench installation is in progress.') from None

    def stage(self,target,folder=False):
        target.parent.mkdir(parents=True,exist_ok=True)
        original=_install_stamp(target)
        if original is not None:
            valid=stat.S_ISDIR if folder else stat.S_ISREG
            if not valid(original[0][0]) or (original[1] and not stat.S_ISREG(original[1][0])):
                raise OSError(f'Cannot safely replace {target}. Check for links or unexpected file types.')
            if folder and original[1] is None and any(target.iterdir()):
                raise OSError(f'{target} contains files but no PulseBench executable. Check this folder before installing.')
        work=Path(tempfile.mkdtemp(prefix='.install-',dir=target.parent))
        self.stages.append((target,work,original))
        return work/'new'

    def publish(self):
        for target,work,original in self.stages:
            new=work/'new'
            staged=_install_stamp(new)
            if _install_stamp(target)!=original:
                raise OSError(f'{target} changed during setup.')
            if original is not None:os.replace(target,work/'previous')
            self.changed.append((target,work,None))
            if _install_stamp(work/'previous')!=original or _install_stamp(target) is not None:
                raise OSError(f'{target} changed during setup.')
            if staged is not None:
                _place_entry(new,target)
                self.changed[-1]=(target,work,staged)

    def finish(self,*,rollback=False,keep=False):
        """Retain recovery files if another program changed a target."""
        retained=set()
        try:
            if rollback:
                for target,work,installed in reversed(self.changed):
                    try:
                        if _install_stamp(target)!=installed:
                            raise OSError('Entry changed during startup.')
                        previous=work/'previous'
                        failed=work/'failed'
                        if installed is not None:
                            os.replace(target,failed)
                            if _install_stamp(failed)!=installed:
                                raise OSError('Entry changed during restore.')
                        if os.path.lexists(previous):_place_entry(previous,target)
                    except OSError:
                        retained.add(work)
            for _,work,_ in self.stages:
                if keep and os.path.lexists(work/'previous'):retained.add(work)
                if work not in retained:shutil.rmtree(work,ignore_errors=True)
        finally:
            if self.lock is not None:os.close(self.lock)
            self.lock=None
            self.stages.clear()
            self.changed.clear()
        if retained:
            paths=', '.join(map(str,sorted(retained)))
            if rollback:raise RuntimeError('Could not safely restore every entry. Check recovery files in '+paths)
            return ' Previous files kept in '+paths
        return ''

def install_per_user(enable,transaction=None):
    if not getattr(sys,'frozen',False): raise RuntimeError('Use the packaged installer, not the Python source.')
    base,dest=install_paths()
    running=Path(sys.executable).resolve()
    batch=transaction or _InstallTransaction()
    try:
        batch.begin(dest.parent.parent)
        if dest.parent.is_symlink() or dest.is_symlink():
            raise OSError('Cannot safely replace a linked PulseBench installation.')
        if dest.resolve()!=running:
            staged=batch.stage(dest.parent,folder=True)
            staged.mkdir()
            shutil.copy2(running,staged/'PulseBench')
            for name in ('_internal','benchmark'):
                deps=running.parent/name
                if not deps.is_dir(): raise RuntimeError('The installer is missing its '+name+' folder.')
                shutil.copytree(deps,staged/name,symlinks=True)
            for name in ('README.txt','LICENSE','LICENSES.txt','licenses','source','net-accounting'):
                entry=running.parent/name
                if entry.is_dir():shutil.copytree(entry,staged/name)
                elif entry.is_file():shutil.copy2(entry,staged/name)
        image=base/'icons/hicolor/scalable/apps/io.pulsebench.Recorder.svg'
        batch.stage(image).write_text(PULSE_SVG,encoding='utf-8')
        text='[Desktop Entry]\nType=Application\nName=PulseBench\nComment=Local hardware trends and benchmarks\nIcon=io.pulsebench.Recorder\nExec='+desktop_quote(dest)
        desktop=base/'applications'/'io.pulsebench.Recorder.desktop'
        batch.stage(desktop).write_text(text+'\nTerminal=false\nCategories=System;Monitor;\n',encoding='utf-8')
        if enable is not None:write_autostart(enable,dest,batch)
        seen=state_dir()/'seen'
        if not seen.exists():batch.stage(seen).touch()
        batch.publish()
    except BaseException:
        batch.finish(rollback=True)
        raise
    if transaction is None:batch.finish()
    return dest

def set_autostart(enable):
    if not enable:
        write_autostart(False,install_paths()[1])
        return
    dest=install_paths()[1]
    if getattr(sys,'frozen',False) and Path(sys.executable).resolve()==dest.resolve():
        write_autostart(True,dest)
    else:
        install_per_user(True)

def startup_default(installed, seen, enabled):
    """Start on login for new installs, but don't re-enable it on upgrades."""
    return enabled or not (installed or seen)

@contextmanager
def _installer_lock(base):
    base.mkdir(parents=True,exist_ok=True)
    fd=os.open(base/'instance.lock',os.O_WRONLY|os.O_CREAT|os.O_NOFOLLOW,0o600)
    try:
        try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise RuntimeError('Quit PulseBench from its tray menu, then try again.') from None
        yield
    finally:os.close(fd)

def _failed_launch(batch,base,process):
    # Handing the instance lock to the new recorder also lets another launcher
    # win the race. Never swap an installation out from under a running app.
    if process is not None and process.poll() is None:
        return 'PulseBench is still running. Installed files left in place.'+batch.finish(keep=True)
    try:
        with _installer_lock(base):batch.finish(rollback=True)
    except (OSError,RuntimeError) as e:
        return 'Automatic restore incomplete. '+str(e)+batch.finish(keep=True)
    return 'Installation rolled back.'

def installer(app,test_click=False):
    base=state_dir()
    upgrading=install_paths()[1].is_file()
    box=QDialog();box.setWindowTitle(f'Install PulseBench {VERSION}');box.setWindowIcon(icon())
    box.setMinimumWidth(500);col=QVBoxLayout(box)
    col.setContentsMargins(24,21,24,20);col.setSpacing(13)
    banner=QHBoxLayout();mark=QLabel();mark.setPixmap(icon().pixmap(44,44));banner.addWidget(mark)
    h=QLabel(f'{"Update" if upgrading else "Install"} PulseBench');h.setObjectName('dialogHeading');banner.addWidget(h,1);col.addLayout(banner)
    bundle=Path(sys.executable).parent/'benchmark'
    included='Includes two offline CPU benchmarks.' if (bundle/'php').is_file() else 'Includes quick probes. Phoronix benchmarks are not bundled.'
    info=QLabel('Recording starts as soon as the app opens. '+included+' Installation requires no administrator access. Existing recordings stay as they are.')
    info.setWordWrap(True);col.addWidget(info)
    login=QCheckBox('Start recording when I log in')
    enabled,editable=startup_state()
    login.setChecked(editable and startup_default(upgrading,(base/'seen').exists(),enabled))
    if not editable:
        login.setEnabled(False)
        login.setText('Login entry unavailable. It will be left untouched.')
    col.addWidget(login)
    status=QLabel('');status.setObjectName('details');status.setWordWrap(True);status.setTextFormat(Qt.PlainText);status.hide();col.addWidget(status)
    buttons=QHBoxLayout();buttons.addStretch()
    cancel=QPushButton('Cancel');cancel.clicked.connect(box.reject);buttons.addWidget(cancel)
    yes=role(QPushButton('Update and open' if upgrading else 'Install and open'));yes.setDefault(True);buttons.addWidget(yes);col.addLayout(buttons)
    watch=QTimer(box);watch.setInterval(150)
    process=None;report=None;deadline=0
    batch=_InstallTransaction()
    with tempfile.TemporaryDirectory(prefix='pulsebench-ready-') as temp:
        report=Path(temp)/'status'
        def finish():
            watch.stop()
            batch.finish()
            box.accept()
        def check():
            if report.is_file():
                try:result=report.read_text(encoding='utf-8')
                except OSError:result=''
                if result=='saved' and process.poll() in (None,0):
                    if test_click:print('PASS: installer button opened PulseBench and saved a new snapshot.')
                    finish()
                    return
                if result.startswith('error:'):
                    message=result.removeprefix('error:')
                    if process.poll() is None and time.monotonic()<deadline:
                        status.setText(message+' Close PulseBench to let the installer restore the previous files.')
                        return
                    fail_open(message);return
            if process.poll() is not None:
                fail_open('PulseBench exited before startup was confirmed.')
            elif time.monotonic()>=deadline:
                fail_open('First recording not confirmed. Check the PulseBench window.')
        def fail_open(message):
            watch.stop();box.setWindowTitle('PulseBench startup problem')
            status.setText(message+' '+_failed_launch(batch,base,process))
            status.show();cancel.setText('Close');cancel.setEnabled(True)
            if test_click:print(status.text(),file=sys.stderr);box.reject()
        def do_install():
            nonlocal process,deadline
            yes.setEnabled(False);cancel.setEnabled(False);login.setEnabled(False)
            status.setText('Installing PulseBench for your account…');status.show();app.processEvents()
            try:
                with _installer_lock(base):
                    dest=install_per_user(login.isChecked() if editable else None,batch)
            except (OSError,RuntimeError) as e:
                status.setText('Could not install. '+str(e))
                cancel.setEnabled(True);yes.setEnabled(True);login.setEnabled(editable)
                if test_click:print(status.text(),file=sys.stderr);box.reject()
                return
            status.setText('Opening PulseBench and waiting for the first saved sample…')
            try:
                env=os.environ.copy()
                env.pop('LD_LIBRARY_PATH',None);env.pop('LD_LIBRARY_PATH_ORIG',None)
                env['PYINSTALLER_RESET_ENVIRONMENT']='1'
                process=subprocess.Popen([str(dest),'--installer-status',str(report)],env=env,
                                         stdin=subprocess.DEVNULL,start_new_session=True)
            except OSError as e:fail_open(str(e));return
            deadline=time.monotonic()+30
            watch.start()
        watch.timeout.connect(check);yes.clicked.connect(do_install)
        if test_click:
            from PySide6.QtTest import QTest
            # The smoke test invokes the production button handler and only stops
            # the real installed child after watching it save a fresh snapshot.
            QTimer.singleShot(100,lambda:QTest.mouseClick(yes,Qt.LeftButton))
        rc=0 if box.exec()==QDialog.Accepted else 1
        watch.stop()
        if batch.lock is not None:_failed_launch(batch,base,process)
        if test_click and process and process.poll() is None:
            process.terminate()
            try:process.wait(5)
            except subprocess.TimeoutExpired:process.kill();process.wait()
        return rc

def report_to_installer(path,message):
    if not path:return True
    try:
        out=Path(path);temp=out.with_name('incoming')
        temp.write_text(message,encoding='utf-8')
        temp.replace(out)
        return True
    except OSError:return False


class Window(QMainWindow):
    def __init__(self,db,collector=None,testing=False,control=None,data_base=None):
        super().__init__();self.db=db;self.collector=collector;self.testing=testing
        tu.load(db)
        self.control=control or state_dir();self.data_base=data_base or self.control
        self.setWindowTitle(f'{NAME} {VERSION}  |  Hardware history');self.setWindowIcon(icon())
        self.resize(1060,670);self.setMinimumSize(650,620)
        self.period=recording_period(db)
        self.prefs=preferences(db);self.span=self.prefs['default_minutes']*60;self.end=time.time();self.live=True;self.paused=False
        from long_view import OverviewReader
        self.reader=OverviewReader(self)
        self.custom_selection,self.points_only=load_view(db)
        self.auto_game=None
        self.game_overlay=[];self.game_stamps=[];self.game_keys=set()
        self.chart_available=set();self.group=0;self.signature=None;self.tray=None;self.intervals=[];self.focus_run_id=None;self.pending_background_pause=False
        body=QWidget(); stack=QVBoxLayout(body);stack.setContentsMargins(10,12,10,10);stack.setSpacing(6)
        shell=QWidget();frame=QVBoxLayout(shell);frame.setContentsMargins(16,12,16,9);frame.setSpacing(9)
        head=QHBoxLayout();head.setContentsMargins(8,0,8,0);mark=QLabel();mark.setPixmap(icon().pixmap(34,34));head.addWidget(mark)
        heading=QLabel('PulseBench');heading.setObjectName('brand');head.addWidget(heading)
        head.addStretch()
        self.health=QPushButton('Health')
        self.health.clicked.connect(self.hardware_setup)
        head.addWidget(self.health)
        self.capture_btn=QPushButton('Capture…')
        self.capture_btn.clicked.connect(self.open_capture)
        head.addWidget(self.capture_btn)
        self.ram=QLabel()
        self.ram.setObjectName('eyebrow')
        head.addWidget(self.ram)
        self.ram_timer=QTimer(self)
        self.ram_timer.timeout.connect(self.refresh_ram)
        self.ram_timer.start(self.period*1000)
        self.refresh_ram()
        self.badge=QLabel('●  STARTING RECORDER' if collector else '●  RECORDING');self.badge.setObjectName('badge');head.addWidget(self.badge)
        frame.addLayout(head)
        controls=QHBoxLayout(); self.pick=QComboBox();self.pick.addItems(GROUPS);self.pick.currentIndexChanged.connect(self.select_group)
        self.pick.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.pick.setMinimumWidth(115);self.pick.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed);controls.addWidget(self.pick,4)
        self.series_button=QPushButton('Sensors')
        self.series_button.setCheckable(True)
        self.series_button.setToolTip('Show or hide graph checkboxes')
        self.series_button.toggled.connect(self.toggle_lines);controls.addWidget(self.series_button)
        self.range=QComboBox()
        for label,sec in SPANS: self.range.addItem(label,sec)
        self.range.addItem('Set time span…','edit')
        self.range.addItem('Custom span',None)
        self.range.setCurrentIndex(self.range.findData(self.span));self.range.currentIndexChanged.connect(self.set_range)
        self.range.activated.connect(self.edit_span)
        self.range.setMinimumWidth(108);self.range.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed);controls.addWidget(self.range,3)
        import graph_axes
        axes_button=QPushButton('Axes…')
        axes_button.clicked.connect(lambda:graph_axes.timeline(self))
        axes_button.setToolTip('Set the time span and a separate Y range for each visible unit. Auto Y restores fitting.')
        controls.addWidget(axes_button)
        self.range.setToolTip('Time shown along the horizontal axis. Use Set time span for custom durations.')
        self.pick.setToolTip('Choose a sensor group. Open Sensors to pick individual readings.')
        self.live_btn=QPushButton('Freeze view'); self.live_btn.clicked.connect(self.toggle_view);controls.addWidget(self.live_btn)
        self.rec_btn=QPushButton('Pause recording'); self.rec_btn.clicked.connect(self.toggle_record);controls.addWidget(self.rec_btn)
        stack.addLayout(controls)
        area=QHBoxLayout()
        stack.addLayout(area,1)
        plots=QVBoxLayout()
        area.addLayout(plots,1)
        self.graph=Plot(self);plots.addWidget(self.graph,1)
        self.fan_caption=QLabel('FAN SPEEDS  /  SAME TIME AXIS')
        self.fan_caption.setObjectName('sub');plots.addWidget(self.fan_caption)
        self.fans=Plot(self);self.fans.setMinimumHeight(91);self.fans.setMaximumHeight(112)
        plots.addWidget(self.fans)
        self.traffic_choice=None
        self.traffic_plot=Plot(self);self.traffic_plot.setMinimumHeight(115);self.traffic_plot.setMaximumHeight(156)
        self.traffic_plot.intervals=[];self.traffic_plot.ends=[]
        plots.addWidget(self.traffic_plot);self.traffic_plot.hide()
        self.legend=QTextBrowser();self.legend.setAccessibleName('Visible sensors, peaks, and scales')
        self.legend.setOpenLinks(False);self.legend.setFixedHeight(80);self.legend.setStyleSheet('QTextBrowser{padding:2px;}')
        plots.addWidget(self.legend)
        self.details=QTextBrowser();self.details.setAccessibleName('Exact recorded readings');self.details.setFixedHeight(48)
        self.details.setPlainText('Waiting for the first snapshot…');self.details.setStyleSheet('QTextBrowser{padding:2px;}')
        plots.addWidget(self.details)
        self.panel=QWidget()
        self.panel.setFixedWidth(262)
        area.addWidget(self.panel)
        side=QVBoxLayout(self.panel)
        side.setContentsMargins(4,0,0,0)
        self.search=QLineEdit()
        self.search.setPlaceholderText('Filter sensors…')
        self.search.textChanged.connect(self.filter_lines)
        side.addWidget(self.search)
        self.lines=QListWidget()
        self.lines.setAccessibleName('Visible graph lines')
        self.lines.setAlternatingRowColors(True)
        self.lines.setSpacing(2)
        self.lines.itemChanged.connect(self.change_line)
        side.addWidget(self.lines,1)
        self.restore_lines=QPushButton('Reset preset')
        self.restore_lines.clicked.connect(self.reset_lines)
        side.addWidget(self.restore_lines)
        edit=QPushButton('Edit as Custom…')
        edit.clicked.connect(self.pick_series)
        side.addWidget(edit)
        self.edit_custom=edit
        self.panel.hide()
        self.line_signature=None
        self.overrides={}
        self.recent_keys=set()
        self.recent_stamp=None
        foot=QHBoxLayout()
        self.startup=QCheckBox('Start at login')
        enabled,editable=startup_state()
        self.startup.setChecked(enabled)
        self.startup.setEnabled(editable)
        self.startup.toggled.connect(self.toggle_startup)
        jump=QPushButton('Go to date…');jump.clicked.connect(self.go_to_date);foot.addWidget(jump)
        self.proc_btn=QPushButton('Processes…');self.proc_btn.clicked.connect(self.show_process_context);foot.addWidget(self.proc_btn)
        self.traffic_btn=QPushButton('Game traffic…');self.traffic_btn.clicked.connect(self.choose_traffic);foot.addWidget(self.traffic_btn)
        foot.addStretch();hint=QLabel('Local time · scroll to zoom · ←/→ to step');hint.setObjectName('sub');foot.addWidget(hint);stack.addLayout(foot)
        self.session_hint=QLabel();self.session_hint.setObjectName('sub');self.session_hint.setWordWrap(True);stack.addWidget(self.session_hint)
        self.tabs=QTabWidget()
        self.timeline=body
        self.bench=Benchmarks(self,self.data_base)
        self.capture=Capture(self)
        self.capture_dialog=QDialog(self)
        self.capture_dialog.setWindowTitle('PulseBench · Capture')
        self.capture_dialog.resize(830,560)
        QVBoxLayout(self.capture_dialog).addWidget(self.capture)
        from lighting import Lighting
        from dashboards import Dashboard
        from review_ui import Review
        self.cardwire={}
        self.lighting=Lighting(self)
        QApplication.instance().aboutToQuit.connect(self.lighting.stop)
        self.settings=Settings(self)
        self.cooling=Cooling(self)
        self.dashboard=Dashboard(self)
        self.insights=Review(self)
        self.gaming=Review(self,True)
        for widget,text in [(self.dashboard,'Overview'),(body,'Timeline'),(self.insights,'Insights'),
                            (self.gaming,'Gaming'),(self.bench,'Benchmarks'),(self.cooling,'Cooling'),(self.settings,'Settings')]:
            self.tabs.addTab(widget,text)
        import setup_actions
        self.readiness=setup_actions.check(self)
        self.features_timer=QTimer(self)
        self.features_timer.timeout.connect(lambda:setattr(self,'readiness',setup_actions.check(self)))
        self.features_timer.start(60000)
        graph_axes.add_help(self)
        self.tabs.setCurrentWidget(body)
        frame.addWidget(self.tabs,1);self.setCentralWidget(shell)
        if not testing and QSystemTrayIcon.isSystemTrayAvailable():
            self.tray=QSystemTrayIcon(icon(),self); menu=QMenu(); self.tray_menu=menu
            menu.addAction('Open timeline',lambda:(self.tabs.setCurrentWidget(self.timeline),self.show_main()))
            self.tray_record=menu.addAction('Pause background recording',self.toggle_record)
            menu.addAction('Open capture controls',lambda:(self.show_main(),self.open_capture()))
            menu.addAction('Settings',lambda:(self.show_main(),self.tabs.setCurrentWidget(self.settings)))
            menu.addSeparator();menu.addAction('Quit PulseBench',self.quit_cleanly)
            self.tray.setContextMenu(menu);self.tray.setToolTip('PulseBench · starting recorder')
            self.session_hint.setText('Closing this window keeps recording in the tray.')
            self.tray.activated.connect(lambda reason:self.show_main() if reason in (QSystemTrayIcon.Trigger,QSystemTrayIcon.DoubleClick) else None)
            self.tray.show()
        else:
            self.startup.setToolTip('Without a system tray, the window is kept open when run at login.')
            self.session_hint.setText('No tray available: keep this window open to record.')
        self.settings.commit_options()
        self.bind_choices()
        self.tabs.currentChanged.connect(lambda _ : self.refresh(True))
        self.sync_span_picker();self.refresh(True); self.timer=QTimer(self);self.timer.timeout.connect(self.refresh);self.timer.start(1000)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if self.centralWidget():
            side=6 if self.width()<740 else 16
            self.centralWidget().layout().setContentsMargins(side,12,side,9)
        if hasattr(self,"panel"):
            self.panel.setFixedWidth(max(188,min(340,self.width()//3)))
        if hasattr(self,"legend"):
            self.legend.setFixedHeight(max(48,min(96,self.height()-572)))
            self.size_fan_tracks()

    def size_fan_tracks(self):
        pwm=self.group==PWM_GROUP
        self.details.setFixedHeight((88 if self.width()<1080 else 72) if pwm else 48)
        self.fans.setMinimumHeight(112 if pwm and self.height()>=720 and not self.traffic_choice else 91)

    def refresh_ram(self):
        # This live display is independent of the historical graph and writes no samples.
        data=memory_usage()
        if 'RAM used %' not in data:
            self.ram.setText('RAM unavailable')
            self.ram.setToolTip('Linux did not report usable and available memory.')
            return
        self.ram.setText(f"RAM  {data['RAM used GiB']:.1f} / {data['RAM usable GiB']:.1f} GiB  ·  {data['RAM used %']:.0f}%")
        self.ram.setToolTip(f"Current RAM use · {data['RAM available GiB']:.2f} GiB available. Updated every {self.period} s even when recording is paused. See Settings → Detected hardware for installed memory.")

    def bind_choices(self):
        with self.db:
            self.db.execute("CREATE TABLE IF NOT EXISTS ui_choices(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        saved=dict(self.db.execute("SELECT key,value FROM ui_choices"))
        for name in PRESETS:
            try:
                values=json.loads(saved.get('lines/'+name,'{}'))
                if isinstance(values,dict):
                    self.overrides[name]={k:v for k,v in values.items() if type(v) is bool}
            except (ValueError,TypeError):
                pass
        self.series_button.setChecked(saved.get('panel','1')=='1')
        def bind(key,widget,read):
            for i in range(widget.count()):
                if str(read(i))==saved.get(key):
                    widget.setCurrentIndex(i)
                    break
            widget.currentIndexChanged.connect(
                lambda i: self.remember(key,read(i)) if i>=0 else None)
        bind("view",self.pick,self.pick.itemText)
        bind("duration",self.capture.duration,self.capture.duration.itemData)
        bind("profile",self.bench.profile,self.bench.profile.itemData)
        bind("passes",self.bench.reps,self.bench.reps.itemData)
        minutes=self.capture.custom
        try:
            value=int(saved.get("minutes",minutes.value()))
            if minutes.minimum()<=value<=minutes.maximum():
                minutes.setValue(value)
        except (TypeError,ValueError):
            pass
        minutes.valueChanged.connect(lambda n:self.remember("minutes",n))

    def remember(self,key,value):
        try:
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO ui_choices VALUES (?,?)",(key,str(value)))
        except sqlite3.Error as exc:
            self.statusBar().showMessage(f"Could not save {key} locally. {exc}",10000)

    def export_name(self,name):
        return str(self.data_base/name) if self.data_base!=self.control else name

    def open_capture(self):
        self.capture_dialog.show()
        self.capture_dialog.raise_()
        self.capture_dialog.activateWindow()

    def hardware_setup(self):
        from hardware_setup import Setup
        self.pending_setup=False
        wizard=Setup(self)
        try:wizard.exec()
        finally:wizard.deleteLater()

    def show_main(self):
        if getattr(self,'pending_setup',False):QTimer.singleShot(0,self.hardware_setup)
        self.showNormal();self.raise_();self.activateWindow();self.refresh(True)
    def quit_cleanly(self):
        if self.bench.busy():
            if QMessageBox.question(self,'Benchmark running','Stop the benchmark and quit PulseBench?')!=QMessageBox.Yes:return
            self.bench.stop()
            self.bench.finished.connect(lambda _:QApplication.instance().quit())
        else:
            if self.capture.active:self.capture.stop()
            QApplication.instance().quit()
    def closeEvent(self,event):
        self.capture_dialog.hide()
        if self.tray and not self.settings.keep_running:
            event.ignore()
            self.quit_cleanly()
        elif self.tray and self.tray.isVisible():
            self.hide();event.ignore()
        elif self.bench.busy():
            event.ignore();self.quit_cleanly()
        else:
            self.timer.stop();self.ram_timer.stop();self.reader.clear();self.capture_dialog.hide()
            event.accept()
    def show_process_context(self):
        from process_ui import ProcessContext
        ProcessContext(self).exec()
        self.refresh(True)

    def choose_traffic(self):
        import setup_actions
        if not traffic_view.choices(self.db,self.graph.t0,self.graph.t1):
            setup_actions.offer_missing(self,self,'network')
        if traffic_view.pick(self,self.graph.t0,self.graph.t1):self.refresh(True)

    def go_to_date(self):
        earliest,latest=self.db.execute('SELECT MIN(ts),MAX(ts) FROM samples').fetchone()
        if earliest is None:
            QMessageBox.information(self,NAME,'No recorded history yet.');return
        box=QDialog(self);box.setWindowTitle('Go to date and time')
        col=QVBoxLayout(box);col.addWidget(QLabel('Center the timeline on a local date and time.'))
        picker=QDateTimeEdit();picker.setCalendarPopup(True);picker.setDisplayFormat(QTIME_FORMAT)
        as_date=lambda t: QDateTime.fromMSecsSinceEpoch(round(t*1000))
        picker.setDateTimeRange(as_date(earliest),as_date(latest))
        picker.setDateTime(as_date(min(latest,max(earliest,self.end-self.span/2))))
        col.addWidget(picker)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        buttons.accepted.connect(box.accept);buttons.rejected.connect(box.reject);col.addWidget(buttons)
        if box.exec()==QDialog.Accepted:
            self.pan(picker.dateTime().toMSecsSinceEpoch()/1000+self.span/2)

    def focus_run(self,uid,start,end):
        self.focus_run_id=uid
        self.focus_window(start,end,prefer_cpu=True)
    def focus_window(self,start,end,prefer_cpu):
        self.capture_dialog.hide()
        self.freeze();self.span=min(RETENTION,max(100,end-start+4*PERIOD))
        self.mark_custom_range()
        self.end=end+PERIOD*2
        if prefer_cpu:self.pick.setCurrentIndex(1)
        self.tabs.setCurrentWidget(self.timeline)
        self.refresh(True)
    def toggle_startup(self,on):
        import setup_actions
        if not getattr(self,'login_confirmed',False) and not setup_actions.confirm(self,'Change login startup',
                'Start PulseBench and record automatically whenever you log in. Add a desktop startup entry for your account.' if on else
                'Remove the PulseBench startup entry. This does not stop current recording.'):
            self.startup.blockSignals(True);self.startup.setChecked(not on);self.startup.blockSignals(False)
            return
        try: set_autostart(on)
        except (OSError,RuntimeError) as e:
            self.startup.blockSignals(True);self.startup.setChecked(not on); self.startup.blockSignals(False)
            QMessageBox.warning(self,NAME,str(e))
    def toggle_record(self):
        if (self.bench.busy() or self.capture.active) and not self.paused:
            QMessageBox.information(self,'Recording active','Stop the benchmark or capture before pausing the recorder.');return
        self.paused=not self.paused
        recorder_state.note(self.db,"Paused by user" if self.paused else "Resumed after manual pause")
        if self.collector:self.collector.set_paused(self.paused)
        self.rec_btn.setText('Resume recording' if self.paused else 'Pause recording')
        self.update_recording_status()
        if self.tray:
            self.tray.setIcon(icon(self.paused))
            self.tray_record.setText(self.rec_btn.text())
    def apply_sensor_view(self,keys,points=False):
        save_view(self.db,list(keys),points)
        self.custom_selection,self.points_only=load_view(self.db)
        if self.pick.currentIndex()!=CUSTOM:self.pick.setCurrentIndex(CUSTOM)
        else:self.refresh(True)

    def toggle_lines(self,visible):
        self.panel.setVisible(visible)
        self.remember('panel',int(visible))
        if visible:self.refresh(True)

    def filter_lines(self,text):
        for i in range(self.lines.count()):
            item=self.lines.item(i)
            item.setHidden(text.casefold() not in item.data(Qt.UserRole).casefold())

    def change_line(self,item):
        key=item.data(Qt.UserRole)
        checked=item.checkState()==Qt.Checked
        if self.group==CUSTOM:
            keys=[k for k in self.custom_selection if k!=key]
            if checked:keys.append(key)
            self.apply_sensor_view(keys,self.points_only)
        else:
            name=GROUPS[self.group]
            settings=self.overrides.setdefault(name,{})
            settings[key]=checked
            self.remember('lines/'+name,json.dumps(settings))
            self.refresh(True)

    def reset_lines(self):
        if self.group==CUSTOM:
            self.apply_sensor_view([],self.points_only)
        else:
            name=GROUPS[self.group]
            self.overrides[name]={}
            self.remember('lines/'+name,'{}')
            self.refresh(True)

    def sync_lines(self,chosen,stamp):
        if not self.series_button.isChecked():return
        if self.recent_stamp!=stamp:
            self.recent_keys=latest_keys(self.db)
            self.recent_stamp=stamp
        available=self.chart_available|self.recent_keys|self.game_keys
        if self.group!=CUSTOM:
            available={k for k in available if belongs(self.group,k) or (self.group in (0,PWM_GROUP) and k.endswith(' RPM'))}
        available.update(chosen)
        signature=(self.group,available,chosen,self.chart_available)
        if self.line_signature==signature:return
        rebuild=self.line_signature is None or self.line_signature[:2]!=signature[:2]
        self.line_signature=signature
        self.lines.blockSignals(True)
        if rebuild:
            self.lines.clear()
            labels=display_names(available)
            for key in sorted(available,key=natural):
                item=QListWidgetItem(labels[key],self.lines)
                item.setData(Qt.UserRole,key)
                item.setFlags(item.flags()|Qt.ItemIsUserCheckable)
            self.filter_lines(self.search.text())
        for i in range(self.lines.count()):
            item=self.lines.item(i)
            key=item.data(Qt.UserRole)
            item.setCheckState(Qt.Checked if key in chosen else Qt.Unchecked)
            item.setToolTip(tu.label(key) if key in self.chart_available else tu.label(key)+' · No reading in this range')
        self.lines.blockSignals(False)
        self.restore_lines.setText('Clear selection' if self.group==CUSTOM else 'Reset preset')

    def pick_series(self):
        current=self.custom_selection if self.group==CUSTOM else self.graph.series+self.fans.series
        dlg=SeriesDialog(self,latest_keys(self.db)|self.chart_available|self.game_keys,current,self.points_only,self.chart_available)
        if dlg.exec()==QDialog.Accepted:self.apply_sensor_view(dlg.selection(),dlg.points.isChecked())

    def set_game_overlay(self,frames,start,duration):
        self.auto_game=None
        self.game_overlay=overlay_samples(frames,start)
        self.game_stamps=[t for t,_ in self.game_overlay]
        self.game_keys={k for _,row in self.game_overlay for k in row}
        index=self.pick.findText('Gameplay + Wi-Fi')
        if index>=0:self.pick.setCurrentIndex(index)
        self.focus_window(start,start+duration,False)

    def clear_game_overlay(self):
        self.auto_game=None
        self.game_overlay=[];self.game_stamps=[];self.game_keys=set()
        self.refresh(True)

    def select_group(self,i):
        self.search.clear()
        if i==CUSTOM and not self.custom_selection:self.series_button.setChecked(True)
        self.group=i
        self.size_fan_tracks()
        self.graph.selected=None; self.fans.selected=None; self.refresh(True)
    def set_range(self,i):
        span=self.range.itemData(i)
        if isinstance(span,int):self.set_span(span)
    def sync_span_picker(self):
        self.range.blockSignals(True)
        idx=self.range.findData(self.span)
        if idx<0:idx=self.range.count()-1
        self.range.setItemText(self.range.count()-1,span_label(self.span)+' (custom)')
        self.range.setCurrentIndex(idx)
        self.range.blockSignals(False)
        self.range.setToolTip('Visible span: '+span_label(self.span)+' · local AM/PM times · does not change recording')

    def set_span(self,seconds):
        old=self.span
        self.span=bound_span(seconds);self.sync_span_picker()
        if self.live:self.refresh(True)
        else:
            fraction=(self.graph.selected-(self.end-old))/old if self.graph.selected is not None else .5
            self.pan(zoom_end(self.end,old,self.span,fraction))

    def time_span_dialog(self):
        d=QDialog(self);d.setWindowTitle('Set Timeline time span');d.resize(450,220)
        c=QVBoxLayout(d);dialog_heading(c,'Set Timeline time span')
        note=QLabel('Choose how much history to show. The clock labels automatically adjust as you zoom. This does not change the recording interval.')
        note.setWordWrap(True);c.addWidget(note)
        row=QHBoxLayout();amount=QSpinBox();units=QComboBox()
        amount.setAccessibleName('Time span amount');units.setAccessibleName('Time span unit')
        for label,seconds in [('Seconds',1),('Minutes',60),('Hours',3600),('Days',DAY)]:units.addItem(label,seconds)
        def set_limits(*_):
            multiplier=units.currentData();amount.setRange((MIN_SPAN+multiplier-1)//multiplier,MAX_SPAN//multiplier)
        units.currentIndexChanged.connect(set_limits)
        idx=next((idx for idx in (3,2,1) if abs((self.span/units.itemData(idx))-round(self.span/units.itemData(idx)))<.0001),0)
        units.setCurrentIndex(idx);set_limits();amount.setValue(round(self.span/units.currentData()))
        row.addWidget(amount,1);row.addWidget(units,1);c.addLayout(row)
        from saved_times import SavedTimes
        def use_span(seconds):
            units.setCurrentIndex(0)
            amount.setValue(seconds)
        d.times=SavedTimes(d,self.db,'ranges',lambda:amount.value()*units.currentData(),use_span)
        c.addLayout(d.times)
        buttons=QDialogButtonBox(QDialogButtonBox.Cancel)
        apply=buttons.addButton('Show range',QDialogButtonBox.AcceptRole);role(apply)
        buttons.accepted.connect(d.accept);buttons.rejected.connect(d.reject);c.addWidget(buttons)
        return d,amount,units

    def edit_span(self,index):
        if self.range.itemData(index)!='edit':return
        d,amount,units=self.time_span_dialog()
        if d.exec()==QDialog.Accepted:self.set_span(amount.value()*units.currentData())
        else:self.sync_span_picker()

    def mark_custom_range(self):
        self.sync_span_picker()
    def freeze(self):
        if self.live: self.live=False; self.live_btn.setText('Go live')
    def toggle_view(self):
        if self.live:self.freeze()
        else:self.auto_game=None;self.live=True;self.live_btn.setText('Freeze view');self.graph.selected=None;self.fans.selected=None
        self.refresh(True)
    def pan(self,end):
        self.freeze(); now=time.time()
        earliest=self.db.execute('SELECT MIN(ts) FROM samples').fetchone()[0] or now-RETENTION
        self.end=min(now,max(end,earliest+self.span/2));self.refresh(True)
    def zoom(self,factor,fraction=None):
        old=self.span
        if fraction is None:
            fraction=(self.graph.selected-(self.end-old))/old if self.graph.selected is not None else (1 if self.live else .5)
        self.span=bound_span(old*factor)
        self.mark_custom_range()
        self.pan(zoom_end(self.end,old,self.span,fraction))
    def pin_sample(self,ts,values):
        self.graph.selected=ts;self.fans.selected=ts;self.traffic_plot.selected=ts;self.traffic_plot.update()
        self.show_sample(ts,values);self.graph.update();self.fans.update()
    def show_sample(self,ts,values):
        keys=list(dict.fromkeys(self.graph.series+self.fans.series))
        names=display_names(keys)
        rows = [html.escape(names[k])+' <b>'+('Up' if values[k]==1 else 'Down' if values[k]==0 else 'Unknown')+'</b>' if k.endswith(' link state')
                else html.escape(names[k])+' <b>'+f'{tu.value(k,values[k]):g}'+'</b>' for k in keys if k in values]
        if self.traffic_choice:rows.insert(0,traffic_view.detail(self.traffic_plot,ts))
        if self.group==PWM_GROUP:
            rows=[f'{html.escape(names[k].removesuffix(" %"))} <b>{values[k]:.1f}%</b>'
                  if k.endswith(' %') else f'{html.escape(names[k])} <b>{values[k]:g}</b>'
                  for k in keys if k in values]
            if self.traffic_choice:rows.append(traffic_view.detail(self.traffic_plot,ts))
            rows.insert(0,fan_pwm.detail(values))
        elif fan_pwm.CPU in keys and fan_pwm.unverified_cpu(values):
            rows.insert(0,fan_pwm.CPU_MODE_NOTE)
        self.details.setHtml('<b>'+html.escape(when(ts))+'</b> &nbsp;·&nbsp; '+(' &nbsp; | &nbsp; '.join(rows) or 'Unavailable in this sample'))
    def update_recording_status(self):
        rec=self.collector
        hint=''
        if rec and rec.error and not self.paused:
            state='RECORDING ERROR';hint=rec.error
        elif self.paused:state='PAUSED'
        elif rec and rec.last_saved is None:state='STARTING RECORDER'
        elif rec and time.monotonic()-rec.last_saved_mono>self.period*2.5:state='WAITING FOR NEW DATA'
        elif rec and not rec.seen_readings:state='NO READABLE SENSORS YET'
        elif rec and rec.storage_full:
            state='OVER STORAGE LIMIT'
            hint='Protected data fills the budget. Older background readings may be discarded. See Settings → Storage.'
        else:state='RECORDING'
        if rec and rec.last_saved is not None:
            hint+=(' · ' if hint else '')+'Last saved: '+when(rec.last_saved)
        badge='●  '+state
        self.capture_btn.setText('Capturing…' if self.capture.active else 'Capture…')
        from guided import health
        issues=health(self) if self.isVisible() else []
        if state!='RECORDING':issues.insert(0,state)
        self.health.setText(f'Setup · {len(issues)}' if issues else 'Setup ✓')
        self.health.setToolTip('Quick setup, hardware checks and optional game recording.\n'+'\n'.join(issues))
        if self.badge.text()!=badge:
            self.badge.setText(badge)
            self.badge.setProperty('pbState','error' if state=='RECORDING ERROR' else 'normal' if state=='RECORDING' else 'warning')
            self.badge.style().unpolish(self.badge);self.badge.style().polish(self.badge)
        if self.badge.toolTip()!=hint:self.badge.setToolTip(hint)
        if self.tray:
            tip='PulseBench · '+state.lower()+(' · '+hint if hint else '')
            if self.tray.toolTip()!=tip:self.tray.setToolTip(tip)
        return state

    def refresh(self,force=False):
        state=self.update_recording_status()
        if self.collector:self.settings.check_alerts(self.collector.last_saved)
        if not force and (not self.isVisible() or self.tabs.currentWidget()!=self.timeline):return
        now=time.time()
        if self.live: self.end=now
        if state=='RECORDING ERROR':self.details.setPlainText(self.collector.error)
        begin=self.end-self.span
        if not force and not self.live: return
        row=self.db.execute('SELECT MAX(ts) FROM samples').fetchone()
        revision=getattr(self.collector,'prune_generation',0)
        if revision!=getattr(self,'last_prune',0):
            force=True
            self.recent_stamp=None
        self.last_prune=revision
        key=(row[0],self.group)
        if not force and key==self.signature: return
        self.signature=key
        # Reuse immutable readings on short live views. Explicit refreshes always
        # reread storage, including after cleanup, zoom and overlay changes.
        previous=self.graph.rows
        showing_game=self.group==8 or self.group==CUSTOM and GAME_KEYS.intersection(self.custom_selection)
        summary=None
        extra=set()
        long_view=self.span>5400 and self.reader.path and self.db.execute(
            'SELECT ts FROM samples WHERE ts BETWEEN ? AND ? LIMIT 1 OFFSET 5000',(begin,self.end)).fetchone()
        if long_view:
            available=latest_keys(self.db,3)|self.chart_available
            keys=set(self.custom_selection if self.group==CUSTOM else default_series(self.group,available))
            if self.group in (0,PWM_GROUP):keys.update(k for k in available if k.endswith(' RPM'))
            keys.update(k for k,on in self.overrides.get(GROUPS[self.group],{}).items() if on)
            snapshot=self.reader.get(begin,self.end,sorted(keys),revision,row[0],showing_game)
            if snapshot is None:return
            rows,overlay,extra,summary,begin,self.end=snapshot
        elif (not force and self.live and not self.game_overlay and not showing_game and self.span<DAY
                and previous and self.graph.t0<=begin and self.graph.t1<=self.end
                and row[0] is not None and row[0]>previous[-1][0]):
            first=bisect.bisect_left(self.graph.timestamps,begin)
            rows=previous[first:]+history(self.db,max(begin,math.nextafter(previous[-1][0],math.inf)),self.end)
        else:
            rows=history(self.db,begin,self.end)
        if not long_view:self.reader.clear()
        self.intervals=[(s,e or now,'bench') for s,e in self.db.execute(
            'SELECT started,ended FROM benchmark_runs WHERE started <= ? AND COALESCE(ended,?) >= ?',(self.end,now,begin))]
        self.intervals.extend((s,e or now,'capture') for s,e in self.db.execute(
            'SELECT start,end FROM captures WHERE start <= ? AND COALESCE(end,?) >= ?',(self.end,now,begin)))
        if long_view:pass
        elif self.game_overlay:
            left=bisect.bisect_left(self.game_stamps,begin);right=bisect.bisect_right(self.game_stamps,self.end)
            overlay=self.game_overlay[left:right]
        elif showing_game:overlay=auto_frames.history(self.db,begin,self.end,self.auto_game)
        else:overlay=[]
        if overlay and showing_game:
            combined={t:d.copy() if type(d) is dict else d for t,d in rows}
            for t,metrics in overlay:
                if t in combined:
                    from copy import copy
                    combined[t]=copy(combined[t])
                combined.setdefault(t,{}).update(metrics)
            rows=sorted(combined.items())
        self.chart_available=extra|{k for _,r in rows for k in r}|{k for _,r in overlay for k in r}
        self.pick.setToolTip(self.pick.currentText())
        keys=list(self.custom_selection) if self.group==CUSTOM else default_series(self.group,self.chart_available,rows)
        separate_rpm=self.group in (0,PWM_GROUP)
        fan_keys=default_fans(self.chart_available,rows) if separate_rpm else []
        if self.group!=CUSTOM:
            for channel,show in self.overrides.get(GROUPS[self.group],{}).items():
                target=fan_keys if separate_rpm and channel.endswith(' RPM') else keys
                if show and channel not in target:target.append(channel)
                elif not show and channel in target:target.remove(channel)
        self.sync_lines(set(keys+fan_keys),row[0])
        show_fans=bool(fan_keys)
        self.fan_caption.setText('FAN SPEEDS  /  CPU duty unavailable on auto'
                                 if self.group==PWM_GROUP and fan_pwm.CPU_START in self.chart_available
                                 else 'FAN SPEEDS  /  SAME TIME AXIS')
        self.fan_caption.setVisible(show_fans);self.fans.setVisible(show_fans)
        self.graph.set_data(rows,keys,begin,self.end)
        self.fans.set_data(rows,fan_keys,begin,self.end)
        traffic_view.refresh(self,begin,self.end,force,summary)
        graphs=[self.graph,self.fans] if show_fans else [self.graph]
        maxes={}
        chosen=set(keys+fan_keys)
        for _,data in rows:
            for k in chosen & data.keys():
                maxes[k]=max(data[k],maxes.get(k,data[k]))
        names=display_names(chosen)
        self.legend.setToolTip(tu.label('\n'.join(sorted(chosen))))
        parts=[]
        if fan_pwm.CPU in chosen and any(fan_pwm.unverified_cpu(d) for _,d in rows):
            parts.append('<b>'+fan_pwm.CPU_MODE_NOTE+'</b><br>')
        for graph in graphs:
            for j,k in enumerate(graph.series):
                reading=f' · max {tu.value(k,maxes[k]):g}' if k in maxes else ' · no readings'
                label=names[k]
                if self.group==PWM_GROUP and k.endswith(' %'):
                    label=label.removesuffix(' %')
                    if k in maxes:reading=f' · max {maxes[k]:.1f}%'
                parts.append(f'<span style="color:{graph.series_color(j)}">● {html.escape(label)}{reading}</span>')
        if self.group==PWM_GROUP and self.graph.pwm_bands:
            used={label for _,__,label in self.graph.pwm_bands}
            labels=' &nbsp; '.join(f'<span style="color:{color}">■ {label}</span>' for label,color in fan_pwm.COLORS.items() if label in used)
            parts.append('<br>Likely case fan input &nbsp; '+labels)
            self.legend.setToolTip('The dashed line shows thermal demand. The band estimates the strongest input from the configured mix and fresh relay readings. Within 1 point is a tie. More than 2 points off is unclear. On firmware-controlled IT8696 fans the relay reads a fixed start setting. Check RPM below for actual speed. A forced 100% override can look like a matching request.')
        if overlay and showing_game and not self.game_overlay:
            label=f'Steam {self.auto_game}' if self.auto_game else 'Automatic gameplay'
            parts.append(f'<span style="color:#83b8ff">{label}</span>')
        if self.traffic_choice:
            for j,k in enumerate(self.traffic_plot.series):
                high=max((d[k] for _,d in self.traffic_plot.intervals if k in d),default=None)
                value=f'peak {high:.3f}' if high is not None else 'no readings'
                parts.append(f'<span style="color:{COLORS[j]}">● Traffic {k} · {value}</span>')
        if any(kind=='bench' for _,__,kind in self.intervals):parts.append('<span style="color:#83b8ff">■ Benchmark</span>')
        if any(kind=='capture' for _,__,kind in self.intervals):parts.append('<span style="color:#f4b777">■ Capture</span>')
        if len(self.graph.unit_scales)>1:
            fmt=lambda v:f'{v:.1f}'.rstrip('0').rstrip('.') if abs(v)<100 else f'{v:.0f}'
            spans=' &nbsp; · &nbsp; '.join(f'{fmt(lo)}–{fmt(hi)} {html.escape(u)}' for u,(lo,hi) in self.graph.unit_scales.items())
            parts.append(f'<br><span style="color:{MUTED}">Independent scales: {spans}</span>')
        eligible=sum(1 for k in self.chart_available if belongs(self.group,k) or separate_rpm and k.endswith(' RPM'))
        if self.group!=CUSTOM and eligible>len(chosen):parts.append(f'<br><span style="color:{MUTED}">{len(chosen)} of {eligible} sensors shown · open Sensors for more</span>')
        if long_view:parts.append('Peak view · zoom in for individual samples')
        if not parts:parts.append('Choose Sensors to show a custom set of lines.')
        self.legend.setHtml(' &nbsp; · &nbsp; '.join(parts))
        if rows and not (self.collector and self.collector.error):
            reading=rows[-1]
            if self.graph.selected is not None:
                idx=bisect.bisect_left(self.graph.timestamps,self.graph.selected)
                if idx<len(rows):reading=rows[idx]
            self.show_sample(*reading)
        elif not rows and not (self.collector and self.collector.error):
            self.details.setPlainText('No recorded samples in this time range.')

def create_app():
    app=QApplication([]);apply_theme(app);app.setApplicationName(NAME);app.setWindowIcon(icon());return app

def main():
    parser=argparse.ArgumentParser(description='PulseBench local hardware recorder')
    parser.add_argument('--startup',action='store_true', help='Start recording in the system tray')
    parser.add_argument('--install',action='store_true',help='Open the per-user installer')
    parser.add_argument('--install-test',action='store_true',help=argparse.SUPPRESS)
    parser.add_argument('--test-repetitions',type=int,choices=(1,3),default=1,help=argparse.SUPPRESS)
    parser.add_argument('--benchmark-test',choices=('smallpt','c-ray','cancel','catalog'),help=argparse.SUPPRESS)
    parser.add_argument('--probe',action='store_true',help='Read exposed sensors in a single snapshot')
    parser.add_argument('--self-test',action='store_true',help='Verify packaged GUI with a temporary sample database')
    parser.add_argument('--fan-probe',action='store_true',help='Print a read-only report of Linux fan channels')
    parser.add_argument('--hardware-probe',action='store_true',help='List hardware and sensor inputs reported by Linux')
    parser.add_argument('--install-ui-test',action='store_true',help=argparse.SUPPRESS)
    parser.add_argument('--installer-status',help=argparse.SUPPRESS)
    opts=parser.parse_args()
    if opts.hardware_probe:
        from telemetry import hardware_report
        print(hardware_report());return 0
    if opts.fan_probe:
        from faninspect import inventory,report
        print(report(inventory()));return 0
    if opts.probe:
        import json
        s=Sensors();print(json.dumps(s.sample(),indent=2));return 0
    if opts.install_test:
        dest=install_per_user(None)
        for item in ('net-accounting/traffic','benchmark/php','benchmark/quick-probe','source/pulsebench-game'):
            assert (dest.parent/item).is_file()==(Path(sys.executable).parent/item).is_file()
        assert (dest.parent/'benchmark/quick-probe').is_file()
        print(dest)
        return 0
    if opts.install or opts.install_ui_test:
        app=create_app(); return installer(app,opts.install_ui_test)
    if opts.benchmark_test:
        base=state_dir();base.mkdir(parents=True,exist_ok=True)
        data,warning=activate_storage(base)
        assert warning is None,warning
        p=data/DATA_DB;prepare(p)
        app=create_app();db=connect(p);rec=Collector(p);w=Window(db,rec,True,control=base,data_base=data)
        w.tabs.setCurrentWidget(w.bench)
        w.bench.profile.setCurrentIndex(0 if opts.benchmark_test=='smallpt' else 1)
        w.bench.reps.setCurrentIndex(opts.test_repetitions==3)
        w.show();rec.start()
        status=[]
        def confirmed(payload):
            status.append(payload[1])
            allowed={'Cancelled'} if opts.benchmark_test=='cancel' else {'Complete','Results saved'} if opts.benchmark_test=='catalog' else {'Complete'}
            if payload[1] not in allowed:
                print(payload,flush=True);app.quit();return
            w.bench.trace()
            assert w.tabs.currentWidget()==w.timeline and w.intervals
            assert w.bench.result.text().startswith(payload[1])
            if os.environ.get('PULSEBENCH_TEST_SCREENSHOT'):w.grab().save(os.environ['PULSEBENCH_TEST_SCREENSHOT'])
            if opts.benchmark_test=='cancel':app.quit()
            else:QTimer.singleShot(4000,app.quit)
        w.bench.finished.connect(confirmed)
        if opts.benchmark_test=='catalog':
            from preflight import check
            from benchmarks import bundle_dir
            ident='pts/sample-program-1.1.1'
            report=check(ident,'Test',bundle_dir(),data)
            assert report.allowed,report
            QTimer.singleShot(300,lambda:w.bench.launch(ident,None,True,report))
        else:QTimer.singleShot(300,w.bench.run_btn.click)
        if opts.benchmark_test=='cancel':QTimer.singleShot(1500,w.bench.stop_btn.click)
        QTimer.singleShot(400000,app.quit)
        app.exec();rec.close();rec.join(2)
        rows=db.execute('SELECT status,summary FROM benchmark_runs').fetchall()
        print(rows)
        allowed={'Cancelled'} if opts.benchmark_test=='cancel' else {'Complete','Results saved'} if opts.benchmark_test=='catalog' else {'Complete'}
        assert len(status)==1 and status[0] in allowed,status
        if opts.benchmark_test=='catalog':assert w.bench.compare_btn.isEnabled()
        if opts.benchmark_test!='cancel': assert db.execute('SELECT COUNT(*) FROM samples').fetchone()[0]>=2
        db.close()
        print('PASS: GUI launched bundled Phoronix, saved run locally and opened its timeline')
        return 0
    if opts.self_test:
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/'test.sqlite3'; prepare(p)
            with connect(p) as db:
                now=time.time()
                for idx in range(19):
                    record(db,now-(19-idx)*20,{'CPU °C':36+idx%8,'CPU usage %':8+idx*2,'RAM used %':21,'case RPM':950+idx})
                db.commit()
                app=create_app();w=Window(db,testing=True);w.show();app.processEvents()
                assert 'CPU °C' in w.graph.series
                w.set_span(37)
                assert w.span==37 and w.range.currentText()=='37 s (custom)'
                w.set_span(900)
                ticks=tick_list(now-900,now,650)
                assert len(ticks)>=2 and all('AM' in label or 'PM' in label for _,label in ticks)
                w.graph.choose(2);assert w.graph.selected is not None and '38' in w.details.toPlainText()
                w.freeze();assert not w.live and not w.paused
                w.zoom(.72);assert w.span<900
                w.toggle_record();assert w.paused
                w.pick.setCurrentIndex(3);assert 'case RPM' in w.graph.series
                w.pick.setCurrentIndex(0);assert 'case RPM' in w.fans.series
                pix=w.grab();assert pix.width()>=650
                if os.environ.get('PULSEBENCH_TEST_SCREENSHOT'): pix.save(os.environ['PULSEBENCH_TEST_SCREENSHOT'])
                def check_picker():
                    panel=app.activeModalWidget()
                    if isinstance(panel,SeriesDialog):
                        panel.points.setChecked(True)
                        panel.apply.click()
                QTimer.singleShot(150,check_picker)
                w.edit_custom.click()
                assert w.group==CUSTOM and w.points_only
                assert set(w.graph.series)=={'CPU °C','case RPM'} and set(w.graph.unit_scales)=={'°C','RPM'}
                w.pick.setCurrentIndex(0)
                assert w.graph.series==['CPU °C'] and w.fans.series==['case RPM']
                t=time.time()-100
                db.execute("INSERT INTO benchmark_runs(profile,started,ended,status,summary,log) VALUES('smallpt',?,?,'Complete','1.234 s','')",(t,t+30));db.commit()
                w.bench.refresh_runs();w.bench.trace()
                assert w.tabs.currentWidget()==w.timeline and w.intervals
                assert w.bench.result.text().splitlines()[0]=='Complete · 1.234 s'
                assert '30.0 s run' in w.bench.result.text() and 'longest gap' in w.bench.result.text()
                from process_context import ALL,at as process_at,policy as local_policy,set_mode as process_mode,store as store_process
                from process_ui import ProcessContext
                w.pick.setCurrentIndex(1);w.toggle_view()
                end_sample=w.graph.rows[-1][0]
                with db:
                    process_mode(db,ALL)
                    store_process(db,end_sample,{'apps':[('Microsoft Edge',8)],'top':[],
                          'since':end_sample-20,'partial':False,'accessible':True},local_policy(db))
                assert process_at(db,end_sample)['apps']==[['Microsoft Edge',8]]
                pc=ProcessContext(w)
                assert 'Microsoft Edge  ·  8 processes' in pc.body.toPlainText()
                pc.close()
                from tempstats_ui import TemperatureSummary
                d=TemperatureSummary(w,db,now-400,now);d.show()
                deadline=time.monotonic()+3
                while d.table.rowCount()==0 and time.monotonic()<deadline:
                    app.processEvents();time.sleep(.01)
                assert d.table.rowCount()==1 and d.table.item(0,2).text()=='43.00 °C'
                d.accept()
                from openbench import unpack
                from catalog_ui import Compare
                head=b'<PhoronixTestSuite><Result><Identifier>pts/sample-program-1.1.1</Identifier><Scale>Seconds</Scale><Proportion>LIB</Proportion><Data><Entry><Value>4.5</Value><RawString>4:5</RawString></Entry></Data></Result></PhoronixTestSuite>'
                ref=Path(temp)/'reference.xml'; ref.write_bytes(head)
                d=Compare(w,unpack(head),ref,[('previous run',ref,{'Image':'previous'})],{'Image':'current'})
                d.previous.setCurrentIndex(1)
                assert 'Environment differs: Image' in d.out.toPlainText() and '2 recorded passes:' in d.out.toPlainText()
                d.close()
                from gamelog_ui import GameLogs
                from fanplan import FanPlan
                fake=Path(temp)/'practice_2026-12-12_12-00-00.csv'
                fake.write_text('fps,frametime,elapsed\n60,16.7,0\n10,100,1000000000\n')
                g=GameLogs(w);g.load(fake);g.alignment.setChecked(True)
                assert g.duration==1 and '100.00 ms peak' in g.info.text()
                g.show();app.processEvents();assert g.grab().width()>600
                g.start.setDateTime(QDateTime.fromMSecsSinceEpoch(round((now-40)*1000)))
                g.alignment.setChecked(True);g.show_history()
                assert 'Gameplay min recorded FPS' in w.game_keys and 'Gameplay min recorded FPS' in w.graph.series
                w.clear_game_overlay()
                g.close()
                f=FanPlan(w)
                for (a,b),(t,v) in zip(f.inputs,[(45,40),(75,100)]):a.setText(str(t));b.setText(str(v))
                f.header.setText('FAN4_PUMP');f.sensor.setText('CPU')
                f.save.click();assert 'No fans' in f.status.text();f.close()
                from fanplan import get_draft
                assert get_draft(db)['points']==[(45,40),(75,100)]
                w.tabs.setCurrentWidget(w.cooling)
                app.processEvents()
                assert w.cooling.plot.points and 'FAN4_PUMP' in w.cooling.draft.text()
                from cooling_sync_ui import CoolingSettings
                cs=CoolingSettings(w);assert not cs.discover.isEnabled()
                def accept_fixture():
                    from PySide6.QtWidgets import QDialogButtonBox
                    target=app.activeModalWidget()
                    if not target or target.windowTitle()!='Confirm changes · PulseBench':return
                    target.findChild(QCheckBox).click()
                    next(b for b in target.findChild(QDialogButtonBox).buttons() if b.text()=='Apply changes').click()
                QTimer.singleShot(0,accept_fixture)
                cs.mode.setCurrentIndex(1);assert cs.discover.isEnabled()
                cs.mode.setCurrentIndex(0);assert not cs.discover.isEnabled();cs.accept()
                w.capture.start('Test capture',1)
                assert w.capture.active and not w.paused
                w.capture.close_at(time.time())
                assert w.paused
                assert w.capture.selected()[-1]=='No samples'
                from calibration_ui import TemperatureCalibration
                from fanadvice_ui import FanAdvice
                cal=TemperatureCalibration(w.capture,sample=lambda:{'CPU fixture °C':46},duration=.12,interval=.02)
                cal.start_button.click()
                deadline=time.monotonic()+3
                while cal.check.isActive() and time.monotonic()<deadline:
                    app.processEvents();time.sleep(.02)
                assert cal.table.rowCount()==1 and 'Finished' in cal.state.text()
                cal.close()
                advisory=FanAdvice(w.bench)
                assert not advisory.action.isEnabled() and 'No comparable pair yet' in advisory.status.toPlainText()
                advisory.close()
                w.tabs.setCurrentWidget(w.settings)
                from PySide6.QtWidgets import QPlainTextEdit
                inventory=w.settings.hardware_dialog()
                assert "reported by Linux" in inventory.findChild(QPlainTextEdit).toPlainText()
                inventory.close()
                w.settings.units.setCurrentIndex(1)
                assert tu.absolute(80)==176 and tu.delta(10)==18
                assert '°F' in w.settings.cpu.text()
                w.settings.units.setCurrentIndex(0)
                from hardware_setup import Setup
                wizard=Setup(w);wizard.show();app.processEvents()
                wizard.next();wizard.next();wizard.next()
                QTimer.singleShot(0,accept_fixture)
                wizard.accept()
                assert wizard.result() and db.execute("SELECT count(*) FROM machines").fetchone()[0]==1
                wizard.deleteLater()
                w.settings.auto.setChecked(False)
                saved=QMessageBox.question
                try:
                    QMessageBox.question=lambda *a,**k:QMessageBox.Yes
                    w.settings.cpu.setValue(48)
                    w.settings.spikes.setCurrentIndex(3)
                    w.settings.span.setCurrentIndex(2)
                    w.settings.save.click()
                    assert preferences(db)=={'retention_days':0,'cpu_reference':48,'spike_sensitivity':3,'default_minutes':60}
                    w.settings.clear.click()
                    remaining=db.execute('SELECT COUNT(*) FROM samples').fetchone()[0]
                    assert 0 < remaining < 19
                finally: QMessageBox.question=saved
                w.close()
            if getattr(sys,'frozen',False):
                os.environ['XDG_CONFIG_HOME']=str(Path(temp)/'config')
                os.environ['XDG_DATA_HOME']=str(Path(temp)/'data')
                set_autostart(True)
                entry=integration_folder()/'io.pulsebench.Recorder.desktop'
                assert entry.is_file() and '--startup' in entry.read_text()
                installed=Path(os.environ['XDG_DATA_HOME'])/'pulsebench/app'
                assert (installed/'PulseBench').is_file() and (installed/'_internal').is_dir()
                set_autostart(False);assert not entry.exists()
        print('PASS: GUI, hardware setup wizard, exact cursor, independent recording, zoom, aligned fan track, customizable sensor overlays, adaptive AM/PM time axis, opt-in process context, gameplay and Wi-Fi, settings, comparison, MangoHud import, fan draft and policy, temperature summaries, safe cleanup, fan advice and sensor calibration, and packaged autostart copy');return 0
    app=create_app()
    base=state_dir();base.mkdir(parents=True,exist_ok=True)
    lockfile=open(base/'instance.lock','a')
    server_name=str(base/'ui.sock')
    try: fcntl.flock(lockfile,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:
        if opts.startup:return 0
        client=QLocalSocket();client.connectToServer(server_name)
        if client.waitForConnected(1000):
            client.write(b'open');client.waitForBytesWritten(500)
        return 0
    QLocalServer.removeServer(server_name)
    srv=QLocalServer();srv.setSocketOptions(QLocalServer.UserAccessOption);srv.listen(server_name)
    try:
        recording_dir,storage_note=activate_storage(base)
        dbpath=recording_dir/DATA_DB
        prepare(dbpath)
    except Exception as e:
        report_to_installer(opts.installer_status,'error:Could not open local history. '+str(e))
        QMessageBox.critical(None,NAME,'Could not open local history: '+str(e));return 1
    from hardware_profiles import activate as select_machine,load as load_machine
    db=connect(dbpath); recorder=Collector(dbpath)
    recorder.machine=select_machine(db)
    window=Window(db,recorder,control=base,data_base=recording_dir)
    def activate():
        sock=srv.nextPendingConnection()
        if sock: sock.disconnectFromServer();sock.deleteLater()
        window.show_main()
    srv.newConnection.connect(activate)
    recorder_state.note(db,'Recorder started at login or by launcher' if opts.startup else 'Recorder opened')
    recorder.start()
    if storage_note:
        QTimer.singleShot(0,lambda: QMessageBox.warning(window,NAME,storage_note))
    window.tabs.setCurrentWidget(window.dashboard)
    if not (opts.startup and window.tray and window.settings.start_hidden): window.show()
    if not load_machine(db,recorder.machine):
        window.pending_setup=True
        if window.isVisible():QTimer.singleShot(0,window.hardware_setup)
    if window.tray: app.setQuitOnLastWindowClosed(False)
    if opts.installer_status:
        ready=QTimer(window)
        def check_first_sample():
            msg='saved' if recorder.last_saved is not None else ('error:'+recorder.error if recorder.error else '')
            if msg:
                report_to_installer(opts.installer_status,msg)
                ready.stop()
        ready.timeout.connect(check_first_sample);ready.start(100)
    rc=app.exec()
    if window.capture.active:window.capture.stop()
    window.reader.clear()
    recorder.close();recorder.join(timeout=3)
    recorder_state.note(db,'Recorder closed')
    db.close();srv.close()
    return rc

if __name__=='__main__': sys.exit(main())
