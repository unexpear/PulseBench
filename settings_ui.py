# SPDX-License-Identifier: GPL-3.0-or-later
import temp_units as tu
"""Local preferences, recording tools and opt-in temperature alerts."""
import sample_codec
import sqlite3,json,shutil,time
import game_protection
from chart_time import stamp_text
from timeline_views import short_label

from theme import heading,role
from PySide6.QtCore import Qt,QUrl,QTimer
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QScrollArea,QStackedWidget,QListWidget,QFrame,QCheckBox,QComboBox,QDialog,QDialogButtonBox,QFileDialog,QFormLayout,QHBoxLayout,QLabel,
    QMessageBox,QPlainTextEdit,QPushButton,QSpinBox,QVBoxLayout,QWidget)
from telemetry import RECORDING_PERIODS, set_recording_period, PERIOD, PREFERENCES, preferences, prune, set_preferences
from telemetry import DEFAULT_LIMIT, MIN_LIMIT, MAX_LIMIT, MIB, size_limit, set_size_limit, database_usage
from storage import FOLDER, cancel, locations, queue

ALERT_GROUPS=('CPU','GPU','RAM','Drives')

def temperature_group(key):
    if not key.endswith(' °C'):return None
    if key.endswith(' drive °C'):return 'Drives'
    return next((name for name in ALERT_GROUPS[:3] if key.startswith(name+' ')),None)

SPANS = [('Last 5 min',300),('Last 15 min',900),('Last hour',3600),
         ('Last 6 hours',21600),('Last 24 hours',86400),('Last 7 days',604800)]
SPIKES = [('Off',0),('Sensitive',1),('Standard',2),('Large jumps only',3)]
SPIKE_MULTIPLIERS = {0:0,1:.5,2:1,3:2}

def section(text):
    label=QLabel(text);label.setObjectName('section')
    return label

class Settings(QWidget):
    def __init__(self,window):
        super().__init__()
        self.w=window
        main=QVBoxLayout(self)
        main.setContentsMargins(12,12,12,10)
        main.setSpacing(10)
        body=QHBoxLayout()
        main.addLayout(body,1)
        self.nav=QListWidget()
        self.nav.setAccessibleName('Settings sections')
        self.nav.setFixedWidth(166)
        self.nav.setStyleSheet('QListWidget::item {padding: 11px 8px;} QListWidget::item:selected {color:#72e4c4; background:#244b50;}')
        self.pages=QStackedWidget()
        body.addWidget(self.nav)
        body.addWidget(self.pages,1)
        self.nav.currentRowChanged.connect(self.pages.setCurrentIndex)

        def page(name):
            self.nav.addItem(name)
            area=QScrollArea()
            area.setWidgetResizable(True)
            area.setFrameShape(QFrame.NoFrame)
            panel=QWidget()
            area.setWidget(panel)
            self.pages.addWidget(area)
            layout=QVBoxLayout(panel)
            layout.setContentsMargins(16,5,15,10)
            layout.setSpacing(12)
            title=QLabel(name)
            title.setObjectName('dialogHeading')
            layout.addWidget(title)
            return layout

        def note(layout,text):
            label=QLabel(text)
            label.setObjectName('sub')
            label.setWordWrap(True)
            layout.addWidget(label)
            return label

        general=page('General')
        general.addWidget(section('TEMPERATURE'))
        self.units=QComboBox()
        self.units.addItems(['Celsius (°C)','Fahrenheit (°F)'])
        self.units.setCurrentIndex(int(tu.fahrenheit))
        general.addWidget(self.units)
        self.units.currentIndexChanged.connect(self.change_units)
        note(general,'Applies immediately. Raw history, CSV exports and controller values stay in Celsius.')
        general.addWidget(section('STARTUP'))
        import guided
        if not guided.installed_app():window.startup.setEnabled(False)
        general.addWidget(window.startup)
        note(general,'Start at login is saved immediately for your Linux user.' if window.startup.isEnabled() else
             'Login startup requires an installed app and access to the desktop startup folder.')
        self.tray_start=QCheckBox('Start in the tray at login')
        self.tray_start.setEnabled(window.startup.isChecked())
        window.startup.toggled.connect(lambda _: self.tray_start.setEnabled(window.startup.isChecked()))
        self.tray_close=QCheckBox('Keep PulseBench in the tray when I close the window')
        general.addWidget(self.tray_start)
        general.addWidget(section('WINDOW BEHAVIOR'))
        general.addWidget(self.tray_close)
        note(general,'Without a system tray, PulseBench opens a window and quits when you close it. Use Quit PulseBench in the tray menu to stop the app completely.')
        from credits import notices
        credits=QPushButton('Credits and licenses…')
        credits.clicked.connect(lambda:notices(self))
        general.addWidget(credits,0,Qt.AlignLeft)
        general.addStretch()

        recording=page('Recording')
        recording.addWidget(section('SAMPLE INTERVAL'))
        self.interval=QComboBox()
        self.interval.setAccessibleName('Recording interval')
        for n in RECORDING_PERIODS:
            label=f'Every {n} s  ·  {86400//n:,} samples per day'
            self.interval.addItem(label+(' (default)' if n==PERIOD else ''),n)
        self.interval.setCurrentIndex(self.interval.findData(window.period))
        recording.addWidget(self.interval)
        self.current_interval=note(recording,f'Active interval · {window.period} s')
        note(recording,'Background history, captures and benchmarks use this interval. Faster recording uses more disk space and CPU. Click Apply settings to save a manual choice.')
        recording.addWidget(section('SENSOR CALIBRATION'))
        note(recording,'Run a one-minute test to set the interval automatically. Choose 30 seconds for a quick check or five minutes for slow sensors. The test leaves cooling settings alone.')
        self.calibrate=QPushButton('Sensor calibration…')
        self.calibrate.clicked.connect(window.capture.calibrate)
        recording.addWidget(self.calibrate,0,Qt.AlignLeft)
        note(recording,'You can also run calibration from Capture. Process logging is managed in Hardware & Privacy.')
        recording.addStretch()

        graphs=page('Graphs')
        graphs.addWidget(section('TIMELINE DISPLAY'))
        form=QFormLayout()
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.cpu=tu.spin()
        self.cpu.setRange(0,110)
        self.cpu.setSpecialValueText('Off')
        form.addRow('CPU reference line',self.cpu)
        self.spikes=QComboBox()
        for label,code in SPIKES:self.spikes.addItem(label,code)
        form.addRow('Spike markers',self.spikes)
        self.span=QComboBox()
        for label,sec in SPANS:self.span.addItem(label,sec//60)
        form.addRow('Timeline range at launch',self.span)
        graphs.addLayout(form)
        note(graphs,'The CPU line is a visual reference. Set it to Off to hide it. Alerts have their own thresholds.')
        note(graphs,'Sensitive flags half the standard jump size. Large jumps only doubles it. Markers are hidden above 1,000 samples.')
        graphs.addWidget(section('VISIBLE SENSORS'))
        note(graphs,'Use the Timeline checkboxes to adjust each preset or combine readings in Custom sensors. Edit as Custom lets you save multiple named selections.')
        timeline=QPushButton('Choose timeline sensors')
        timeline.clicked.connect(self.open_sensors)
        graphs.addWidget(timeline,0,Qt.AlignLeft)
        graphs.addStretch()

        alerts=page('Alerts')
        alerts.addWidget(section('TEMPERATURE NOTIFICATIONS'))
        note(alerts,'Choose a threshold to enable an alert. PulseBench checks new recorded samples, including hidden graph lines. A brief spike between samples can be missed.')
        self.thresholds={}
        form=QFormLayout()
        for group in ALERT_GROUPS:
            box=tu.spin()
            box.setRange(0,150)
            box.setSpecialValueText('Off')
            self.thresholds[group]=box
            form.addRow(group,box)
        alerts.addLayout(form)
        note(alerts,'Each group uses its hottest available sensor. A new alert can fire after it drops below the threshold. Alerts appear in the app and via the tray when supported. They never change cooling.')
        self.last_notice=note(alerts,'No alerts this session.')
        self.last_notice.setTextFormat(Qt.PlainText)
        self.last_stamp=None
        self.triggered=set()
        alerts.addStretch()

        storage=page('Storage')
        storage.addWidget(section('AUTOMATIC CLEANUP'))
        self.usage=note(storage,'')
        limits=QFormLayout()
        limits.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.auto=QCheckBox('Delete history older than')
        self.days=QSpinBox()
        self.days.setRange(1,365)
        self.days.setSuffix(' days')
        self.auto.toggled.connect(self.days.setEnabled)
        limits.addRow(self.auto,self.days)
        self.cap=QCheckBox('Limit database size (3 GiB default)')
        self.mib=QSpinBox()
        self.mib.setRange(MIN_LIMIT,MAX_LIMIT)
        self.mib.setSuffix(' MiB')
        self.mib.setAccessibleName('Database limit in MiB')
        self.mib.setSingleStep(256)
        self.cap.toggled.connect(self.mib.setEnabled)
        limits.addRow(self.cap,self.mib)
        storage.addLayout(limits)
        self.budget_note=note(storage,'')
        self.cap.toggled.connect(self.show_budget)
        self.mib.valueChanged.connect(self.show_budget)
        note(storage,'Sensor readings use automatic lossless delta encoding and bit packing. Turn off both rules for unlimited history.')
        self.protect_games=QCheckBox('Protect new game sessions automatically')
        self.protect_games.setChecked(game_protection.automatic(window.db))
        storage.addWidget(self.protect_games)
        note(storage,'Change existing protection in Gaming. Protected games, saved captures and benchmark traces can exceed the target. Cleanup can delete unprotected games and app history. Temporary files, exports and downloads are separate.')
        self.reclaim=QPushButton('Reclaim unused space…')
        self.reclaim.clicked.connect(self.compact)
        storage.addWidget(self.reclaim,0,Qt.AlignLeft)
        self.clear=role(QPushButton('Clear background history…'),'danger')
        self.clear.clicked.connect(self.clear_history)
        storage.addWidget(self.clear,0,Qt.AlignLeft)
        storage.addWidget(section('SAVE FOLDER'))
        self.path=QLabel()
        self.path.setTextFormat(Qt.PlainText)
        self.path.setWordWrap(True)
        self.path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.path.setMinimumWidth(1)
        storage.addWidget(self.path)
        folders=QHBoxLayout()
        self.change=QPushButton('Choose save folder…')
        self.change.clicked.connect(self.choose_folder)
        self.open=QPushButton('Open current folder')
        self.open.clicked.connect(lambda:QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.w.data_base))))
        self.undo=QPushButton('Cancel folder change')
        self.undo.clicked.connect(self.cancel_folder)
        folders.addWidget(self.change)
        folders.addWidget(self.open)
        folders.addStretch()
        storage.addLayout(folders)
        storage.addWidget(self.undo,0,Qt.AlignLeft)
        storage.addStretch()
        self.storage_timer=QTimer(self)
        self.update_folder()
        self.storage_timer.setInterval(5000)
        self.storage_timer.timeout.connect(self.refresh_usage)
        self.storage_timer.start()

        hardware=page('Hardware & Privacy')
        hardware.addWidget(section('HARDWARE INTEGRATIONS'))
        self.integrations=QPushButton('Hardware integrations…')
        self.integrations.clicked.connect(self.show_integrations)
        hardware.addWidget(self.integrations,0,Qt.AlignLeft)
        note(hardware,'Check Cardwire GPU routing, CoolerControl, OpenRGB and System Monitor. Lighting is off by default.')
        hardware.addWidget(section('LOCAL HARDWARE'))
        self.setup_pc=QPushButton('Quick setup and compatibility…')
        self.setup_pc.clicked.connect(window.hardware_setup)
        hardware.addWidget(self.setup_pc,0,Qt.AlignLeft)
        self.hardware=QPushButton('Detected hardware…')
        self.hardware.clicked.connect(self.hardware_details)
        hardware.addWidget(self.hardware,0,Qt.AlignLeft)
        note(hardware,'Inspect CPU, RAM modules, graphics, storage and sensors reported by Linux. Use Rescan to refresh the inventory.')
        fan=QPushButton('Fan curve worksheet…')
        fan.clicked.connect(self.fan_plan)
        hardware.addWidget(fan,0,Qt.AlignLeft)
        note(hardware,'Cooling → Fan profiles offers presets, target-based comparisons and optional graph upload. Manage permissions in CoolerControl settings.')
        hardware.addWidget(section('PROCESS PRIVACY'))
        self.proc=QPushButton('Process context…')
        self.proc.clicked.connect(self.process_settings)
        hardware.addWidget(self.proc,0,Qt.AlignLeft)
        note(hardware,'Process logging starts off. Choose Network only to record traffic by app (UDP and TCP with the local helper, established TCP otherwise). Change its scope or clear stored process details separately. These preferences have their own Save button.')
        hardware.addWidget(section('AUTOMATIC GAMEPLAY'))
        on,linked,problem=guided.frame_status()
        self.frame_toggle=QCheckBox('Record Steam FPS and frame times')
        self.frame_toggle.setChecked(on)
        self.frame_toggle.setEnabled(on or (linked and not problem))
        self.frame_toggle.toggled.connect(self.frame_recording)
        hardware.addWidget(self.frame_toggle)
        import setup_actions
        game_action=QPushButton('Configure Steam recording…')
        game_action.clicked.connect(lambda:setup_actions.attempt(self,window,setup_actions.local_frames))
        game_action.setEnabled(not problem)
        hardware.addWidget(game_action,0,Qt.AlignLeft)
        if problem:note(hardware,problem)
        note(hardware,'Changes save immediately. Restart the game to start or stop MangoHud logging. PulseBench stores Steam game IDs and frame summaries with local history. View them on Gameplay + Wi-Fi.')
        hardware.addStretch()
        deps=page('Dependencies')
        note(deps,'Optional features work independently. Review each change before it runs. Admin actions use Linux authorization. PulseBench stores no admin password or ongoing admin permission.')
        refresh=QPushButton('Refresh status')
        deps.addWidget(refresh,0,Qt.AlignLeft)
        self.dependencies={}
        def item(key,title):
            line=QHBoxLayout()
            desc=QVBoxLayout()
            heading=section(title)
            heading.setWordWrap(True)
            desc.addWidget(heading)
            status=note(desc,'')
            line.addLayout(desc,1)
            buttons=QVBoxLayout()
            line.addLayout(buttons)
            deps.addLayout(line)
            self.dependencies[key]=(status,buttons)
        item('helper','UDP AND SHORT CONNECTIONS')
        item('traffic','PROCESS AND NETWORK PRIVACY')
        item('controller','FAN AND LIGHTING ACCESS')
        item('cooler','COOLERCONTROL')
        item('rgb','OPENRGB')
        item('games','STEAM AND MANGOHUD')
        item('login','START AT LOGIN')
        item('interval','SAMPLING')
        item('sensors','READ-ONLY TOOLS')
        note(deps,'Revoking access leaves earlier recordings and shared software installed. Use your system package manager to remove shared packages. Changes on this page save separately.')
        deps.addStretch()
        self.dependencies_index=self.pages.count()-1
        refresh.clicked.connect(self.refresh_dependencies)
        self.nav.currentRowChanged.connect(lambda i:self.refresh_dependencies() if i==self.dependencies_index else None)


        self.nav.currentRowChanged.connect(lambda index:self.update_folder() if index==4 else None)
        self.nav.setCurrentRow(0)
        self.status=QLabel('Apply settings saves changes across sections. Login, folder and dialog controls save separately.')
        self.status.setWordWrap(True)
        self.status.setObjectName('details')
        main.addWidget(self.status)
        actions=QHBoxLayout()
        self.save=role(QPushButton('Apply settings'))
        self.save.clicked.connect(self.apply)
        self.reset=QPushButton('Restore defaults')
        self.reset.clicked.connect(self.restore_defaults)
        actions.addStretch()
        actions.addWidget(self.reset)
        actions.addWidget(self.save)
        main.addLayout(actions)
        self.load(window.prefs)
        cap=size_limit(window.db)
        self.cap.setChecked(bool(cap))
        self.mib.setValue(cap or DEFAULT_LIMIT)
        self.mib.setEnabled(bool(cap))
        self.show_budget()
        with window.db:
            window.db.execute("CREATE TABLE IF NOT EXISTS ui_choices(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        saved=dict(window.db.execute('SELECT key,value FROM ui_choices'))
        self.tray_start.setChecked(saved.get('tray_start','1')=='1')
        self.tray_close.setChecked(saved.get('tray_close','1')=='1')
        for group,box in self.thresholds.items():
            value=saved.get('alert/'+group,'0')
            if value.isascii() and value.isdigit() and len(value)<=3 and int(value)<=box.maximum():
                box.setValue(int(value))
        self.commit_options()

    def refresh_dependencies(self):
        import setup_actions as sa, guided
        from resources import host
        from pathlib import Path
        from process_context import policy,OFF
        from cooling_sync_ui import CoolingSettings
        w=self.w
        state=w.readiness=sa.check(w)
        def apply(fn):
            sa.attempt(self,w,fn)
            self.refresh_dependencies()
        def show(key,text,*actions):
            label,buttons=self.dependencies[key]
            label.setText(text)
            while buttons.count():
                old=buttons.takeAt(0).widget()
                old.hide()
                old.deleteLater()
            for name,fn in actions:
                btn=QPushButton(name)
                btn.clicked.connect(lambda checked=False,fn=fn:apply(fn))
                buttons.addWidget(btn)
                btn.setMinimumHeight(btn.sizeHint().height())
                btn.show()
        status,enabled=state['helper'].text,state['helper'].enabled
        helper_actions=[]
        if enabled:helper_actions.append(('Revoke helper…',sa.revoke_helper))
        if state['udp']:helper_actions.append(('Verify helper…',sa.install_helper))
        else:
            try:problem=sa.helper_problem()
            except OSError as exc:problem=str(exc)
            if problem:status+=' · '+problem
            else:helper_actions.append(('Enable helper…',sa.install_helper))
        show('helper',status+'. Admin required to enable or revoke.',*helper_actions)
        mode=policy(w.db)[0]
        retained=w.db.execute('SELECT 1 FROM process_context LIMIT 1').fetchone()
        scope={OFF:'Recording off · '+('previous history retained' if retained else 'no previous app history'),
               'network':'Network only','captures':'Captures and benchmarks only','all':'All recordings'}
        show('traffic',scope.get(mode,mode),('Choose scope…',lambda p,w:self.process_settings()),
             ('Enable traffic…',sa.local_network) if mode==OFF else ('Stop recording apps…',sa.stop_logging))
        access=[('Permissions…',lambda p,w:CoolingSettings(w).exec())]
        if not state['monitor']:access.insert(0,('Revoke access…',sa.revoke_access))
        show('controller',('Monitor only' if state['monitor'] else 'Local access enabled')+
             (' · lighting active' if w.lighting.active else ' · lighting off'),*access)
        local=Path.home()/'.local/lib/coolercontrol-monitor/coolercontrold'
        installed=guided.file_detected(local) or guided.file_detected(Path('/usr/bin/coolercontrold'))
        running=(host('/usr/bin/systemctl','--user','is-active','coolercontrol-monitor.service')=='active' or
                 host('/usr/bin/systemctl','is-active','coolercontrold.service')=='active' or
                 bool(host('/usr/bin/pgrep','-x','coolercontrold')))
        show('cooler',('Running' if running else 'Detected' if installed else 'Not detected')+
             ' · system service start or installation needs admin.',
             ('Check or start…' if installed or running else 'Set up…',sa.controller_action))
        rgb=Path('/usr/bin/openrgb').is_file() or bool(host('/usr/bin/flatpak','info','--show-ref','org.openrgb.OpenRGB'))
        show('rgb','Detected · SDK needed for profiles' if rgb else 'Missing · installation needs admin',
             ('Open…' if rgb else 'Install…',sa.rgb),('Integrations…',lambda p,w:self.show_integrations()))
        on,linked,problem=guided.frame_status()
        self.frame_toggle.blockSignals(True)
        self.frame_toggle.setChecked(on)
        self.frame_toggle.setEnabled(on or (linked and not problem))
        self.frame_toggle.blockSignals(False)
        actions=[]
        if on:actions.append(('Stop FPS logging…',lambda p,w:self.frame_toggle.setChecked(False)))
        if not problem:
            if not guided.mango():actions.append(('Install MangoHud…',sa.local_frames))
            else:
                if not on and linked:actions.append(('Enable logging…',sa.local_frames))
                actions.append(('Configure games…',guided.configure))
        if linked or on:actions.append(('Disconnect games…',guided.remove_launchers))
        show('games',(problem or 'Native Steam detected')+
            (' · '+state['game_summary'] if state['game_summary'] else '')+
            (' · MangoHud detected' if guided.mango() else ' · MangoHud missing (admin)')+
            (' · logging on' if on else ' · logging off')+(' · launcher missing or disconnected' if not linked else ''),*actions)
        login=w.startup.isChecked()
        if w.startup.isEnabled():
            show('login','Enabled for this account' if login else 'Off · start manually',
                 ('Disable startup…' if login else 'Enable startup…',lambda p,w:w.startup.toggle()))
        else:show('login','Requires installed PulseBench and an accessible startup folder.')
        show('interval',f'{w.period} s'+(' · short spikes may be missed' if state['sampling'] else ''),
             ('Use 1 second…',sa.local_period) if state['sampling'] else ('Recording settings',lambda p,w:self.nav.setCurrentRow(1)))
        show('sensors',' · '.join(name+(' detected' if Path('/usr/bin',binary).is_file() else ' missing')
             for name,binary in [('Cardwire','cardwire'),('System Monitor','plasma-systemmonitor')]),
             ('Hardware details',lambda p,w:self.hardware_dialog()))

    def showEvent(self,event):
        super().showEvent(event)
        if self.nav.currentRow()==self.dependencies_index:self.refresh_dependencies()
        if self.nav.currentRow()==4:self.update_folder()

    def change_units(self,index):
        try:tu.save(self.w.db,index==1)
        except sqlite3.Error as exc:
            self.units.blockSignals(True)
            self.units.setCurrentIndex(int(tu.fahrenheit))
            self.units.blockSignals(False)
            self.status.setText(str(exc))
            return
        for box in (self.cpu,*self.thresholds.values()):box.update_units()
        w=self.w
        w.line_signature=None
        w.dashboard.render()
        w.bench.refresh_units()
        w.bench.show_result()
        w.refresh(True)
        self.status.setText('Temperature display saved · '+tu.symbol())

    def open_sensors(self):
        self.w.series_button.setChecked(True)
        self.w.tabs.setCurrentWidget(self.w.timeline)

    def restore_defaults(self):
        self.load(PREFERENCES)
        self.cap.setChecked(True)
        self.mib.setValue(DEFAULT_LIMIT)
        self.protect_games.setChecked(True)
        self.interval.setCurrentIndex(self.interval.findData(PERIOD))
        self.tray_start.setChecked(True)
        self.tray_close.setChecked(True)
        for box in self.thresholds.values():box.setValue(0)
        self.status.setText('Apply to reset recording interval, tray behavior, graphs, alerts and retention. Login, storage location, sensor views and process privacy stay unchanged.')

    def activate_interval(self,period):
        self.interval.setCurrentIndex(self.interval.findData(period))
        self.w.period=period
        self.current_interval.setText(f'Active interval · {period} s')
        if self.w.collector:self.w.collector.set_period(period)
        self.w.ram_timer.setInterval(period*1000)
        self.w.refresh_ram()

    def interval_allowed(self,period):
        if period!=self.w.period and (self.w.bench.busy() or self.w.capture.active):
            self.status.setText('Finish the current capture or benchmark before changing the recording interval. No settings changed.')
            return False
        return True

    def apply_calibration(self,period):
        # Do not apply other pending edits or run retention cleanup here.
        if not self.interval_allowed(period):return False
        try:
            with self.w.db:set_recording_period(self.w.db,period)
        except sqlite3.Error as exc:
            self.status.setText(f'Calibration could not save the interval. {exc}')
            return False
        self.activate_interval(period)
        self.status.setText(f'Calibration saved a {period} s interval. Other pending edits are unchanged.')
        return True

    def commit_options(self):
        self.start_hidden=self.tray_start.isChecked()
        self.keep_running=self.tray_close.isChecked()
        limits={name:box.value() for name,box in self.thresholds.items() if box.value()}
        old=getattr(self,'limits',{})
        if old!=limits:
            self.triggered={name for name in self.triggered if name in limits and old.get(name)==limits[name]}
            if self.w.collector:
                self.last_stamp=self.w.collector.last_saved
                if self.last_stamp is None:
                    self.last_stamp=self.w.db.execute('SELECT MAX(ts) FROM samples').fetchone()[0]
        self.limits=limits
        if self.w.tray:
            self.w.session_hint.setText('Closing this window keeps recording in the tray.' if self.keep_running else 'Closing this window quits PulseBench.')

    def check_alerts(self,stamp):
        if stamp is None or stamp==self.last_stamp or not self.limits:return
        # A delayed GUI refresh can cover multiple samples. Preserve both
        # crossings and rearming in timestamp order, with bounded work per tick.
        previous=self.last_stamp
        if previous is None:previous=float('-inf')
        if stamp<previous:previous=stamp-0.000001
        rows=self.w.db.execute('SELECT ts,payload FROM samples WHERE ts>? AND ts<=? ORDER BY ts LIMIT 128',
                               (previous,stamp)).fetchall()
        for ts,raw in rows:
            self.alert_sample(ts,sample_codec.decode(self.w.db,raw))
        if len(rows)<128:self.last_stamp=stamp

    def alert_sample(self,stamp,values):
        self.last_stamp=stamp
        notices=[]
        for group,limit in self.limits.items():
            readings=[(v,k) for k,v in values.items() if temperature_group(k)==group]
            if not readings:continue
            peak,key=max(readings)
            if peak<limit:
                self.triggered.discard(group)
            elif group not in self.triggered:
                self.triggered.add(group)
                notices.append(f'{group} {tu.absolute(peak):g} {tu.symbol()} ({short_label(key)})')
        if notices:
            message=' · '.join(notices)
            self.last_notice.setText('Last alert at '+stamp_text(stamp)+' — '+message)
            self.w.statusBar().showMessage(message,12000)
            if self.w.tray:self.w.tray.showMessage('PulseBench temperature alert',message)

    def frame_recording(self,on):
        from auto_frames import switch
        import setup_actions
        if not setup_actions.confirm(self,'Change game recording',
                'Starting with the next launch, configured Steam games will save FPS, frame times and game IDs locally.' if on else
                'Stop future automatic frame logging after the game restarts. Existing history and launch options remain.'):
            self.frame_toggle.blockSignals(True);self.frame_toggle.setChecked(not on);self.frame_toggle.blockSignals(False)
            return
        try:
            if switch().is_symlink():raise OSError('Linked frame settings are unsupported.')
            if on:switch().touch(mode=0o600)
            else:switch().unlink(missing_ok=True)
        except OSError as exc:
            self.frame_toggle.blockSignals(True);self.frame_toggle.setChecked(not on);self.frame_toggle.blockSignals(False)
            QMessageBox.warning(self,'Gameplay recording',str(exc))

    def process_settings(self):
        from process_ui import ProcessPolicy
        ProcessPolicy(self.w).exec()
        self.w.refresh(True)

    def show_integrations(self):
        from integrations import Integrations
        d=Integrations(self.w)
        d.exec()
        d.deleteLater()

    def hardware_dialog(self):
        from telemetry import hardware_report
        dialog=QDialog(self);dialog.setWindowTitle('Detected hardware')
        dialog.resize(770,530)
        layout=QVBoxLayout(dialog);heading(layout,'Detected hardware')
        details=QPlainTextEdit();details.setReadOnly(True)
        details.setPlainText(hardware_report());layout.addWidget(details)
        actions=QDialogButtonBox(QDialogButtonBox.Close)
        reload=actions.addButton('Rescan',QDialogButtonBox.ActionRole)
        reload.clicked.connect(lambda:details.setPlainText(hardware_report()))
        actions.rejected.connect(dialog.reject);layout.addWidget(actions)
        return dialog

    def hardware_details(self):
        self.hardware_dialog().exec()

    def fan_plan(self):
        from fanplan import FanPlan
        FanPlan(self.w).exec()

    def show_budget(self,*_):
        text=f'Target {self.mib.value()/1024:g} GiB of database space in use.' if self.cap.isChecked() else 'No size limit. History can grow until the drive fills.'
        self.budget_note.setText(text)

    def refresh_usage(self):
        if self.sender() is self.storage_timer and (not self.isVisible() or self.nav.currentRow()!=4):return
        try:
            used,size=database_usage(self.w.db)
            free=shutil.disk_usage(self.w.data_base).free
            cap=size_limit(self.w.db)
            info=f'In use {used/MIB:.1f} MiB   ·   Allocated {size/MIB:.1f} MiB   ·   {free/2**30:.1f} GiB free on drive'
            protected=self.w.db.execute('SELECT count(*) FROM game_pins').fetchone()[0]
            info+=f'\nProtected game sessions · {protected:,}'
            if cap and used>cap*MIB:
                info+='\nAbove the saved limit. Protected data stays and can continue to grow.'
            self.usage.setText(info)
            self.reclaim.setVisible(size>used and self.w.db.execute('PRAGMA auto_vacuum').fetchone()[0]!=1)
        except (OSError,sqlite3.Error):
            self.usage.setText('Storage information unavailable.')

    def compact(self):
        if not self.w.paused or self.w.capture.active or self.w.bench.busy():
            QMessageBox.information(self,'Pause recording first','Finish any capture or benchmark and pause Timeline recording before reclaiming space.')
            return
        if QMessageBox.question(self,'Reclaim unused space?',
            'Rebuild the local database and return unused pages to the drive? This can take time and temporarily needs extra disk space. Saved readings are kept.',
            QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)!=QMessageBox.Yes:return
        try:
            if shutil.disk_usage(self.w.data_base).free<database_usage(self.w.db)[1]*2:
                self.status.setText('Insufficient free space to rebuild safely. Unused pages will be reused for new data.')
                return
            self.w.db.execute('PRAGMA auto_vacuum=FULL')
            self.w.db.execute('VACUUM')
            self.w.db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
        except (OSError,sqlite3.Error) as exc:
            self.status.setText(f'Could not reclaim space. {exc}')
            return
        self.refresh_usage()
        self.status.setText('Unused pages reclaimed. Resume recording on the Timeline when ready.')

    def update_folder(self):
        try:
            active,pending=locations(self.w.control)
        except (OSError,ValueError) as exc:
            self.path.setText(str(exc));self.change.setEnabled(False);self.undo.hide();return
        self.refresh_usage()
        info=str(active)
        if pending:info+=f'\nAfter quitting and reopening: {pending}'
        self.path.setText(info);self.undo.setVisible(bool(pending))

    def choose_folder(self):
        parent=QFileDialog.getExistingDirectory(self,'Choose a folder on a local drive',str(self.w.data_base))
        if not parent:return
        confirm=QMessageBox.question(self,'Change save folder?',
            f'PulseBench will make a "{FOLDER}" subfolder under:\n{parent}\n\nQuit and reopen PulseBench to copy existing recordings, settings and benchmark results there. The original copy will remain.',
            QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)
        if confirm!=QMessageBox.Yes:return
        try:queue(self.w.control,parent)
        except (OSError,ValueError) as exc:
            QMessageBox.warning(self,'Could not select save folder',str(exc));return
        self.update_folder()
        self.status.setText('Folder change queued. Quit PulseBench (not just close the window), then reopen it.')

    def cancel_folder(self):
        try:cancel(self.w.control)
        except (OSError,ValueError) as exc:
            QMessageBox.warning(self,'Could not cancel folder change',str(exc));return
        self.update_folder();self.status.setText('The current save folder will stay in use.')

    def load(self,prefs):
        days=prefs['retention_days'];self.auto.setChecked(bool(days))
        self.days.setValue(days or 7);self.days.setEnabled(bool(days))
        self.cpu.setValue(prefs['cpu_reference'])
        self.spikes.setCurrentIndex(self.spikes.findData(prefs['spike_sensitivity']))
        self.span.setCurrentIndex(self.span.findData(prefs['default_minutes']))

    def apply(self):
        if not self.interval_allowed(self.interval.currentData()):return
        old=self.w.prefs['retention_days']
        days=self.days.value() if self.auto.isChecked() else 0
        old_cap=size_limit(self.w.db)
        cap=self.mib.value() if self.cap.isChecked() else 0
        shorten=bool(days and (not old or days<old)) or bool(cap and (not old_cap or cap<old_cap))
        rules=[]
        if days:rules.append(f'older than {days} days')
        if cap:rules.append(f'above {cap:,} MiB')
        if shorten:
            cutoff=None if cap and (not old_cap or cap<old_cap) else time.time()-days*86400
            if not self.confirm_cleanup('Apply cleanup limits?',
                    f'Permanently remove the oldest background samples as needed ({" or ".join(rules)})? '
                    'Cleanup can start immediately. Counts show eligible records, some of which may fit the limit.',cutoff):return
            if not self.interval_allowed(self.interval.currentData()):return
        prefs={'retention_days':days,'cpu_reference':self.cpu.value(),
               'spike_sensitivity':self.spikes.currentData(),'default_minutes':self.span.currentData()}
        try:
            with self.w.db:
                set_preferences(self.w.db,prefs)
                set_size_limit(self.w.db,cap)
                self.w.db.execute("INSERT OR REPLACE INTO preferences VALUES('protect_games',?)",
                                  (int(self.protect_games.isChecked()),))
                set_recording_period(self.w.db,self.interval.currentData())
                options={'tray_start':int(self.tray_start.isChecked()),'tray_close':int(self.tray_close.isChecked())}
                options.update({'alert/'+name:box.value() for name,box in self.thresholds.items()})
                self.w.db.executemany('INSERT OR REPLACE INTO ui_choices VALUES(?,?)',options.items())
                removed=prune(self.w.db) if shorten else 0
        except sqlite3.Error as err:
            QMessageBox.warning(self,'Settings not saved',str(err));return
        self.activate_interval(self.interval.currentData())
        self.commit_options()
        self.w.prefs=preferences(self.w.db)
        self.update_folder()
        self.w.refresh(True)
        note=f' Removed {removed:,} expired background snapshots.' if removed else ''
        summary=' or '.join(rules) if rules else 'off'
        self.status.setText(f'Settings saved. Automatic cleanup: {summary}.{note}')

    def confirm_cleanup(self,title,text,cutoff=None):
        try:preview=game_protection.warning(self.w.db,cutoff)
        except sqlite3.Error as exc:
            self.status.setText(f'Cleanup preview failed. No changes made. {exc}')
            return False
        return QMessageBox.question(self,title,text+'\n\n'+preview,
            QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)==QMessageBox.Yes

    def clear_history(self):
        if not self.confirm_cleanup('Clear background history?',
            'Permanently remove ordinary background snapshots? Recording will continue if it is on.'):return
        try:
            with self.w.db: removed=prune(self.w.db,clear=True)
        except sqlite3.Error as err:
            QMessageBox.warning(self,'History not cleared',str(err));return
        self.update_folder()
        self.w.refresh(True);self.status.setText(f'Removed {removed:,} background snapshots and their linked records. Protected history kept.')
