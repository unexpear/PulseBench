# SPDX-License-Identifier: GPL-3.0-or-later
import setup_actions
"""Read-only health checks and explicit, reversible Steam onboarding."""
from pathlib import Path
from dataclasses import dataclass
import json,os,shutil,sys,tempfile,time
from PySide6.QtWidgets import QLabel,QPushButton,QMessageBox,QPlainTextEdit
import auto_frames
import steam_frames as steam
from process_context import policy,OFF

def network_socket():
    try:return Path(f'/run/pulsebench-traffic-{os.geteuid()}.sock').is_socket()
    except OSError:return False

def mango():
    try:return bool(shutil.which('mangohud') or list(Path('/usr/share/vulkan/implicit_layer.d').glob('*MangoHud*.json')))
    except OSError:return False

def installed_app():
    if not getattr(sys,'frozen',False):return False
    from pulsebench import install_paths
    try:return Path(sys.executable).resolve()==install_paths()[1].resolve()
    except (OSError,RuntimeError):return False

def frame_status():
    """Probe optional files without allowing access errors to block the recorder."""
    on=False
    try:
        flag=auto_frames.switch()
        if flag.is_symlink():return False,False,'Linked frame setting is unsupported.'
        on=flag.is_file()
        if steam.launcher.is_symlink():return on,False,'Linked game launcher is unsupported.'
        recorder=steam.config/'recorder'
        linked=(not (steam.config/'disconnected').exists() and steam.launcher.is_file() and
                os.access(steam.launcher,os.X_OK) and recorder.is_file() and os.access(recorder,os.X_OK))
        if not installed_app():return on,linked,'Install PulseBench to set up automatic Steam recording. You can import MangoHud logs now.'
        if not steam.steam.is_dir():return on,linked,'Native Steam missing. Use log import for sandboxed games.'
        paths=list((steam.steam/'userdata').glob('*/config/localconfig.vdf'))
        if len(paths)!=1:return on,linked,'Automatic setup needs one signed-in native Steam user.'
        if paths[0].is_symlink():return on,linked,'Linked Steam configuration is unsupported.'
        return on,linked,''
    except (OSError,RuntimeError):
        return on,False,'Steam or PulseBench settings are inaccessible.'

def file_detected(path):
    try:return path.is_file()
    except OSError:return False

def health(w):
    """Report failures of requested features. Optional features stay in Setup."""
    issues=[]
    # The main window updates this badge every second. Reuse the last read-only
    # preflight instead of running systemctl and scanning Steam on every tick.
    state=getattr(w,'readiness',{})
    if policy(w.db)[0]!=OFF:
        helper=state.get('helper') or setup_actions.network_status(w)
        if helper.problem:issues.append(helper.problem)
    on,linked,problem=frame_status()
    if on:
        if problem:issues.append(problem)
        elif not linked:issues.append('Steam launcher incomplete')
        elif state.get('game_issue'):issues.append(state['game_issue'])
        if not mango():issues.append('MangoHud not detected')
    return issues

def _steam_config():
    paths=list((steam.steam/'userdata').glob('*/config/localconfig.vdf'))
    if len(paths)!=1:raise ValueError('Expected one native Steam user. Sign in once or configure individual games manually.')
    vdf=paths[0]
    if vdf.is_symlink():raise ValueError('Cannot safely replace a linked Steam configuration.')
    return vdf,vdf.read_bytes()

@dataclass(frozen=True)
class GameCoverage:
    summary:str=''
    pending:int=0
    skipped:tuple=()
    legacy:bool=False
    problem:str=''

def game_coverage():
    try:
        _,raw=_steam_config()
        games=steam.installed()
        pending,skipped=steam.review(raw.decode(),games)
        configured=len(games)-len(pending)-len(skipped)
        summary=f'{configured} of {len(games)} installed games configured'
        if pending:summary+=f' · {len(pending)} to review'
        if skipped:summary+=f' · {len(skipped)} skipped'
        legacy=(not steam.launcher.is_symlink() and steam.launcher.is_file() and
                steam.previous_launcher(steam.launcher.read_bytes()))
        if legacy:summary+=' · launcher update available'
        return GameCoverage(summary,len(pending),tuple(skipped),legacy)
    except (ValueError,KeyError,IndexError,OSError):
        problem='Unable to check Steam launch options. Review the installation and game list.'
        return GameCoverage(problem,problem=problem)

def steam_plan(created=None,installed=None):
    vdf,raw=_steam_config()
    original=raw.decode()
    changed,skipped=steam.review(original,steam.installed() if installed is None else installed)
    new_blocks=set()
    text=steam.update(original,changed,created=new_blocks)
    if steam.update(text,changed,True,created=new_blocks)!=original:
        raise ValueError('Could not verify that these Steam changes are reversible.')
    if created is not None:created.update(new_blocks)
    return vdf,raw,text.encode(),changed,skipped

def created_blocks(vdf):
    path=steam.config/'created-apps.json'
    if path.is_symlink():raise ValueError('Linked Steam undo file is unsupported.')
    if not path.is_file():return set()
    info=json.loads(path.read_text())
    if not isinstance(info,dict) or info.get('user')!=vdf.parents[1].name:return set()
    ids=info.get('ids')
    if not isinstance(ids,list):raise ValueError('Unreadable Steam undo information')
    return {i for i in ids if isinstance(i,str) and i.isdecimal()}

def commit_steam(vdf,old,new,files):
    """Stage each file on its own filesystem. Restore replaced files on failure."""
    from contextlib import ExitStack
    def check():
        pid=steam.home/'.steam/steam.pid'
        if pid.is_file() and Path('/proc',str(int(pid.read_text().strip()))).exists():raise ValueError('Exit Steam completely, then retry.')
        if vdf.is_symlink() or vdf.read_bytes()!=old:raise ValueError('Steam configuration changed. Review again.')
    def state(path):
        if path.is_symlink():
            if path!=steam.config/'recorder':raise ValueError('Cannot replace a linked file at '+str(path))
            return ('link',os.readlink(path))
        if not path.exists():return None
        if not path.is_file() or path==steam.config/'recorder':raise ValueError('Unexpected file at '+str(path))
        info=path.stat()
        return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns)
    check()
    steam.config.mkdir(mode=0o700,parents=True,exist_ok=True)
    if old!=new:files.append((vdf,new,vdf.stat().st_mode&0o777))
    with ExitStack() as stack:
        staged=[]
        for path,content,mode in files:
            path.parent.mkdir(parents=True,exist_ok=True)
            before=state(path)
            if before is None and content is None:continue
            work=Path(stack.enter_context(tempfile.TemporaryDirectory(dir=path.parent)))
            temp,undo=work/'next',work/'old'
            if before is not None:
                if before[0]=='link':undo.symlink_to(before[1])
                else:shutil.copy2(path,undo)
            if isinstance(content,Path):temp.symlink_to(content)
            elif content is not None:
                with temp.open('xb') as f:
                    os.fchmod(f.fileno(),mode)
                    f.write(content);f.flush();os.fsync(f.fileno())
            staged.append((path,before,temp,undo,content is None))
        if new!=old:
            backup=steam.config/f'localconfig-{time.time_ns()}.vdf.bak'
            with backup.open('xb') as f:
                os.fchmod(f.fileno(),0o600);f.write(old);f.flush();os.fsync(f.fileno())
        done=[]
        try:
            for path,before,temp,undo,remove in staged:
                check()
                if state(path)!=before:raise ValueError('Setup files changed. Review again.')
                if remove:path.unlink()
                else:os.replace(temp,path)
                done.append((path,before,undo))
        except (OSError,ValueError):
            errors=[]
            for path,before,undo in reversed(done):
                try:
                    if before is None:path.unlink(missing_ok=True)
                    else:os.replace(undo,path)
                except OSError:errors.append(str(path))
            if errors:raise ValueError('Could not restore these files after an error. Check '+', '.join(errors))
            raise

def configure(parent,w):
    try:
        if not getattr(sys,'frozen',False):raise ValueError('Use the installed PulseBench application.')
        from pulsebench import install_paths
        dest=install_paths()[1]
        if dest.resolve()!=Path(sys.executable).resolve():raise ValueError('Install PulseBench first for a permanent launcher path.')
        if not mango():raise ValueError('Install MangoHud for native Steam before enabling game logging.')
        created=set()
        installed=steam.installed()
        vdf,old,new,games,skipped=steam_plan(created,installed)
        created.update(created_blocks(vdf))
        for path in [steam.launcher,auto_frames.switch(),steam.config/'games.json',steam.config/'created-apps.json',steam.config/'disconnected']:
            if path.is_symlink() or (path.exists() and not path.is_file()):
                raise ValueError('Unsupported file or link at '+str(path))
        if steam.launcher.exists() and not os.access(steam.launcher,os.X_OK):
            raise ValueError('Existing game launcher is not executable.')
        script=(dest.parent/'source/pulsebench-game').read_bytes()
        before=steam.launcher.read_bytes() if steam.launcher.exists() else None
        upgrade=before is not None and before!=script
        if upgrade and not steam.previous_launcher(before):
            raise ValueError('Existing launcher differs. Left it untouched.')
        if not games and len(skipped)==len(installed):
            raise ValueError('No eligible launch options. Existing entries were left untouched.\n'+'\n'.join(skipped))
        wrapper=('Replace the previous PulseBench launcher to support a custom XDG state folder.' if upgrade else
                 'Create the local game launcher.' if before is None else 'Keep the existing PulseBench launcher.')
        edits=(f'Back up and edit native Steam launch options for {len(games)} games.' if games else
               'Keep all Steam launch options unchanged.')
        if not setup_actions.confirm(parent,'Enable automatic Steam recording',
                f'{edits} Steam must be closed. Existing custom options are skipped. {wrapper} '
                'Update the recorder shortcut, game list and undo information, and enable MangoHud logging on future launches. '
                'Game IDs, FPS and frame times are saved locally. No administrator access.\n\nGames to change\n'+
                ('\n'.join(games.values()) or 'None')+'\n\nSkipped\n'+('\n'.join(skipped) or 'None')):return False
        files=[]
        if (steam.launcher.is_symlink() or
                (steam.launcher.read_bytes() if steam.launcher.exists() else None)!=before or
                steam.installed()!=installed):
            raise ValueError('Game launcher or installed games changed. Review setup again.')
        if before!=script:files.append((steam.launcher,script,0o755))
        files.extend([(steam.config/'recorder',dest,0),
                      (steam.config/'games.json',json.dumps(installed).encode(),0o600),
                      (steam.config/'created-apps.json',json.dumps({'user':vdf.parents[1].name,'ids':sorted(created)}).encode(),0o600),
                      (auto_frames.switch(),b'',0o600),(steam.config/'disconnected',None,0)])
        commit_steam(vdf,old,new,files)
        w.settings.frame_toggle.setEnabled(True)
        w.settings.frame_toggle.blockSignals(True);w.settings.frame_toggle.setChecked(True);w.settings.frame_toggle.blockSignals(False)
        w.readiness=setup_actions.check(w)
        QMessageBox.information(parent,'Steam ready','Launch a game to verify frame collection in Gaming.')
        return True
    except (ValueError,OSError,KeyError) as exc:QMessageBox.warning(parent,'Steam setup',str(exc))

def integration_page(parent,w,page):
    layout=page('Recorder and integrations','Optional actions here apply immediately. No game or controller settings change during discovery.')
    from fan_pwm import config_paths
    from cooling_sync import load_policy,MONITOR
    from process_ui import ProcessPolicy
    report=QPlainTextEdit()
    report.setReadOnly(True)
    layout.addWidget(report)
    def refresh():
        on,_,problem=frame_status()
        state=w.readiness=setup_actions.check(w)
        rows=['Login startup · '+('enabled' if w.startup.isChecked() else 'disabled'),
              'Steam · '+(problem or state['game_summary'] or 'native install detected'),
              'MangoHud · '+('detected' if mango() else 'install for native Steam'),
              'Frame logging · '+('enabled' if on else 'off'),
              'App traffic · '+policy(w.db)[0],
              'UDP/TCP helper · '+state['helper'].text,
              'CoolerControl · '+('config detected' if any(file_detected(p) for p in config_paths()) else 'no readable configuration'),
              'Cooling access · '+('monitor only' if load_policy(w.db)==MONITOR else 'manual integration')]
        if not state['udp']:rows.append('Check UDP prerequisites on the first page. Installation needs administrator approval.')
        rows.extend(health(w))
        report.setPlainText('\n'.join(rows))
    def login():
        w.startup.setChecked(True)
        refresh()
    def network():
        ProcessPolicy(w).exec()
        refresh()
    for title,fn in [('Enable start at login',login),('Configure native Steam games…',lambda:(setup_actions.attempt(parent,w,setup_actions.local_frames),refresh())),
                     ('Choose network recording…',network),('Check CoolerControl and integrations…',w.settings.show_integrations)]:
        btn=QPushButton(title);btn.clicked.connect(fn);layout.addWidget(btn)
        if fn==login:btn.setEnabled(w.startup.isEnabled() and not w.startup.isChecked())
        if title.startswith('Configure native'):btn.setEnabled(not frame_status()[2])
    refresh()

def quick_page(parent,w,layout,values,report):
    from PySide6.QtWidgets import QCheckBox,QGridLayout,QHBoxLayout
    from process_context import NETWORK,set_mode
    from telemetry import set_recording_period
    import sqlite3
    from credits import root
    from PySide6.QtCore import Qt
    intro=QLabel('Recording works without an account. Choose what to add below. Teal boxes are on. Use Next for integrations and fan labels. Fan control stays unchanged.')
    intro.setWordWrap(True)
    layout.addWidget(intro)
    state=QLabel()
    state.setWordWrap(True)
    layout.addWidget(state)
    grid=QGridLayout()
    layout.addLayout(grid)
    quick=QCheckBox('Record every second for games and cooling analysis')
    quick.setChecked(w.period==1)
    login=QCheckBox('Start recording at login' if w.startup.isEnabled() else 'Login startup requires installed PulseBench')
    login.setChecked(w.startup.isChecked())
    network=QCheckBox('Add network-only recording · stores active app names and traffic totals locally')
    mode=policy(w.db)[0]
    network.setChecked(mode==NETWORK)
    hints=['Faster recording uses more space. Leave unchecked to keep the current interval.',
           'Starts the recorder in your Linux session. Existing startup settings stay on unless changed in Settings.',
           'No packet contents. Without the helper, coverage is limited to established TCP connections.']
    for i,box in enumerate((quick,login,network)):
        box.setToolTip(hints[i])
        grid.addWidget(box,i,0,1,2)
    def refresh():
        current=policy(w.db)[0]
        for box,active in ((quick,w.period==1),(login,w.startup.isChecked()),(network,current!=OFF)):
            if active:box.setChecked(True)
            box.setEnabled(not active and (box!=login or w.startup.isEnabled()))
        network.setText('Add network-only recording · stores active app names and traffic totals locally' if current==OFF else 'Existing process recording mode · '+current+' (kept)')
        on,linked,problem=frame_status()
        preflight=w.readiness=setup_actions.check(w)
        helper=preflight['helper']
        status=problem or (preflight['game_summary'] if on and linked and mango() else
                'install MangoHud for Steam' if not mango() else 'exit Steam and select Set up games')
        games_btn.setEnabled(not problem)
        games_btn.setText('Review games…' if on and linked else 'Set up games…')
        games_btn.setToolTip(problem or 'Review eligible native Steam games.')
        try:udp_problem='' if helper.socket else setup_actions.helper_problem()
        except OSError as exc:udp_problem=str(exc)
        udp_btn.setEnabled(not udp_problem)
        udp_btn.setText('Verify UDP…' if helper.socket else 'UDP setup…')
        udp_btn.setToolTip(udp_problem or 'Review the local helper or verify an existing installation.')
        state.setText(f'{len(values)} sensor readings · current interval {w.period} s · '+('login enabled' if w.startup.isChecked() else 'login off')+
                      '\nGame frames · '+status+'\nPer-app traffic · '+helper.text+(' · '+udp_problem if udp_problem else ''))
    def helper():
        setup_actions.attempt(parent,w,setup_actions.install_helper)
        refresh()
    def games():
        setup_actions.attempt(parent,w,setup_actions.local_frames)
        refresh()
    parent.quick_interval=quick
    parent.quick_network=network
    parent.quick_login=login
    def finish(close=True,extra=None,profile=None):
        from hardware_profiles import save
        try:
            if w.period!=1 and quick.isChecked() and (w.bench.busy() or w.capture.active):
                raise ValueError('Finish the current run before changing its sampling interval.')
            enable=quick.isChecked() and w.period!=1
            changes=list(extra or [])
            if enable:changes.append(f'Change recording from {w.period} seconds to 1 second. Uses more disk and CPU. Older readings may expire sooner.')
            if network.isEnabled() and network.isChecked() and policy(w.db)[0]==OFF:
                changes.append('Record active application names and traffic totals locally while recording. No packet contents.')
            add_login=login.isChecked() and not w.startup.isChecked()
            if add_login and not (w.startup.isEnabled() and installed_app()):
                raise ValueError('Install PulseBench before enabling login startup.')
            if add_login:changes.append('Add a login entry to start PulseBench and recording automatically.')
            if not parent.old and close:changes.append('Save this hardware profile locally with no fan assignments.')
            if changes and not setup_actions.confirm(parent,'Apply selected setup changes','\n\n'.join(changes)+'\n\nNo system service or fan speeds will be changed.'):return False
            # Apply startup before local options. An unsuccessful request leaves
            # SQLite untouched. The profile save is last because it commits.
            if add_login:
                w.login_confirmed=True
                try:w.startup.setChecked(True)
                finally:w.login_confirmed=False
                if not w.startup.isChecked():
                    refresh()
                    return False
            try:
                with w.db:
                    if enable:set_recording_period(w.db,1)
                    if network.isEnabled() and network.isChecked() and policy(w.db)[0]==OFF:set_mode(w.db,NETWORK)
                    if profile is not None:save(w.db,parent.key,profile)
                    elif close and not parent.old:save(w.db,parent.key,{'roles':{}})
            except (ValueError,sqlite3.Error):
                if add_login:
                    w.login_confirmed=True
                    try:w.startup.setChecked(False)
                    finally:w.login_confirmed=False
                    refresh()
                raise
            if enable:w.settings.activate_interval(1)
            if close:parent.done(1)
            return True
        except (ValueError,sqlite3.Error) as exc:QMessageBox.warning(parent,'Setup',str(exc))
    actions=QHBoxLayout()
    layout.addLayout(actions)
    for text,callback,hint in [
        ('Set up games…',games,'Reviews eligible Steam games. Requires confirmation before changing launch options.'),
        ('UDP setup…',helper,'Review the optional privileged helper and authorize installation through Linux.'),
        ('Recheck',refresh,'Check the launcher, login and network helper again.'),
        ('Technical details',lambda:report.setVisible(not report.isVisible()),'Show hardware discovery and compatibility details.')]:
        button=QPushButton(text)
        button.setToolTip(hint);button.clicked.connect(callback);actions.addWidget(button)
        if callback==games:games_btn=button
        if callback==helper:udp_btn=button
    refresh()
    hint=QLabel('Both save buttons keep your checked options. Steam setup has its own confirmation and applies immediately. Advanced fan mapping is optional.')
    hint.setWordWrap(True)
    layout.addWidget(hint)
    help_button=QPushButton('Optional features · Install guides and recording checks…')
    help_button.clicked.connect(lambda:help_setup(parent,w))
    layout.addWidget(help_button)
    parent.quick=QPushButton('Save quick setup and close')
    parent.quick.clicked.connect(lambda:finish())
    parent.apply_quick=lambda changes,profile:finish(False,changes,profile)
    parent.quick.setToolTip('Keep existing fan mappings. Use Settings to turn off an active option.')
    layout.addWidget(parent.quick)
    report.hide()
    layout.addWidget(report,1)

def readiness(w):
    """Distinguish configured integrations from observed data, using local evidence."""
    problem=frame_status()[2]
    coverage=GameCoverage(problem) if problem else game_coverage()
    lines=['Steam · '+coverage.summary]
    lines.extend(coverage.skipped)
    def stamp(t):
        return time.strftime('%b %d %H:%M:%S',time.localtime(t)) if t else 'no stored evidence yet'
    lines.append('Last recorded game frame · '+stamp(w.db.execute('SELECT max(bucket) FROM game_frames').fetchone()[0]))
    lines.append('UDP/TCP helper · '+setup_actions.network_status(w).text)
    return '\n'.join(lines)

def last_interval(db):
    # Use stored evidence only. Reading a Unix socket could activate the helper.
    recent=None
    for t,raw in db.execute('SELECT stamp,data FROM process_context ORDER BY stamp DESC LIMIT 120'):
        try:
            d=json.loads(raw)
            duration=d.get('network_seconds')
            if (type(t) in (int,float) and type(duration) in (int,float) and 0<duration<65
                    and not d.get('network_partial') and isinstance(d.get('network_protocols'),list)):
                recent=t
                break
        except (AttributeError,ValueError,TypeError):continue
    return recent

def help_setup(parent,w):
    from PySide6.QtWidgets import QDialog,QVBoxLayout,QTextBrowser
    d=QDialog(parent)
    d.setWindowTitle('Optional features · Setup and verification')
    d.resize(685,560)
    box=QVBoxLayout(d)
    status=QLabel()
    from PySide6.QtCore import Qt
    status.setTextFormat(Qt.PlainText)
    status.setWordWrap(True)
    box.addWidget(status)
    body=QTextBrowser()
    body.setOpenExternalLinks(True)
    body.setHtml("""<h3>Game FPS and frame times</h3>
    Install <a href="https://github.com/flightlessmango/MangoHud">MangoHud</a> for native Steam.
    Sign in once and fully exit Steam. Choose <b>Set up games</b> to review proposed changes.
    PulseBench backs up the configuration and skips unsupported launch options.
    Play a game, exit, wait about two minutes and open <b>Gaming → Load graphs</b>.
    If you use sandboxed Steam, use the MangoHud log import in Gaming.
    <h3>Per-game traffic</h3>
    Select network-only recording and save. For UDP or short connections, open <b>UDP setup</b>
    and review the system changes before authorizing them. Reopen this guide and recheck after some traffic.
    A detected socket alone cannot confirm that data is arriving. Shared Wine traffic can include other apps.
    <h3>Fans and cooling</h3>
    Use <b>Next</b> to match Linux sensor channels to physical headers.
    For optional fan profiles, see the <a href="https://docs.coolercontrol.org/installation/repositories">CoolerControl packages</a>
    and check Cooling → CoolerControl. RPM access depends on your motherboard driver.
    Leave unknown headers unassigned. Never guess a pump channel. Monitoring does not require fan control.
    <h3>Lighting</h3>
    If desired, install <a href="https://openrgb.org/releases.html">OpenRGB</a> and check
    <b>Settings → Hardware &amp; Privacy → Hardware integrations</b>. Lighting starts off.
    <p>External links open in your browser only when clicked.</p>""")
    box.addWidget(body)
    btn=QPushButton('Recheck saved data')
    def check():status.setText(readiness(w))
    btn.clicked.connect(check)
    box.addWidget(btn)
    check()
    d.exec()

def remove_launchers(parent,w):
    """Only remove exact PulseBench commands, including for uninstalled games."""
    import re
    paths=list((steam.steam/'userdata').glob('*/config/localconfig.vdf'))
    if len(paths)!=1:raise ValueError('Expected one native Steam user. No changes made.')
    vdf=paths[0]
    if vdf.is_symlink():raise ValueError('Cannot safely replace a linked Steam configuration.')
    old=vdf.read_bytes()
    text=old.decode()
    ids=set(re.findall(re.escape(str(steam.launcher))+r' ([0-9]+) %command%',text))
    changed=[]
    created=created_blocks(vdf)
    for game in sorted(ids):
        try:trial=steam.update(text,[game],True,created=created)
        except ValueError:continue
        if trial!=text:
            text=trial
            changed.append(game)
    if not changed:raise ValueError('No exact PulseBench launch entries found. Custom entries stay unchanged.')
    if not setup_actions.confirm(parent,'Disconnect Steam games',
        'Back up localconfig.vdf and remove only unchanged PulseBench launch commands. '
        'Turn off automatic FPS logging after the next game restart. Save a disconnected flag in PulseBench settings. Leave custom commands, launcher files, MangoHud and existing history in place. '
        'Exit Steam first.\n\nSteam game IDs\n'+', '.join(changed)):return False
    commit_steam(vdf,old,text.encode(),[(auto_frames.switch(),None,0),(steam.config/'disconnected',b'',0o600),
        (steam.config/'created-apps.json',None,0)])
    return True
