# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicit setup transactions. Discovery never invokes an installer."""
import hashlib,json,os,sys,shutil,time
from pathlib import Path
from dataclasses import dataclass
from PySide6.QtCore import Qt,QProcess,QProcessEnvironment
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QCheckBox,QDialogButtonBox,
    QLabel,QPlainTextEdit,QPushButton,QMessageBox)
from credits import root

PK='/usr/bin/pkexec'
HASHES={
 'traffic':'6c58dd9e488b1ae7bcd1e0ad8507479aaf492115c82a27d564196f4fc418bb14',
 'traffic.bpf.o':'9dec7c8b47fc08de67613fa36342b37e55e1e64f588a176bc20cc0cf8554a41e',
 'pulsebench-traffic@.service':'51a00d027465c8b91b80c998b825587272b5323be30afa0913b06bb3868e8dcc',
 'pulsebench-traffic@.socket':'ab76ce04a2df2e504e5807fafce9638147b0701de92dcfc48df6d6c0e0c9b7c8'}
# A fixed root program receives only data via stdin. No script or executable
# from a user-writable directory is loaded by the privileged interpreter.
INSTALL=r'''
import os,sys,stat,hashlib,subprocess,tempfile,base64,json
from pathlib import Path
uid=os.environ.get("PKEXEC_UID","")
if os.geteuid()!=0 or not uid.isdecimal() or int(uid)<1:sys.exit("Desktop authorization required")
os.environ.clear()
os.environ["PATH"]="/usr/sbin:/usr/bin"
inputs=json.loads(sys.stdin.buffer.read(262145))
units=Path("/etc/systemd/system")
folder=Path("/usr/local/libexec/pulsebench-traffic")
files={}
for name,digest in hashes.items():
    blob=base64.b64decode(inputs[name],validate=True)
    if hashlib.sha256(blob).hexdigest()!=digest:sys.exit("Helper verification failed")
    dest=(units if name.endswith((".service",".socket")) else folder)/name
    if dest.is_symlink():sys.exit("Refusing linked destination")
    if dest.exists():
        if not dest.is_file() or hashlib.sha256(dest.read_bytes()).hexdigest()!=digest:
            sys.exit("Existing helper files differ. Left them untouched.")
    else:files[dest]=blob
folder.mkdir(mode=0o755,parents=True,exist_ok=True)
for directory in (units,folder):
    for part in (directory,*directory.resolve().parents):
        info=part.stat()
        if info.st_uid!=0 or info.st_mode&0o022 or directory.is_symlink():
            sys.exit("Unsafe system directory")
for dest,blob in files.items():
    with tempfile.NamedTemporaryFile(dir=dest.parent) as f:
        f.write(blob)
        f.flush()
        os.fchmod(f.fileno(),0o755 if dest.name=="traffic" else 0o644)
        os.link(f.name,dest)
if files and Path("/usr/sbin/restorecon").exists():
    subprocess.run(["/usr/sbin/restorecon","-R",str(folder),*[str(p) for p in files if p.parent==units]],check=True)
unit="pulsebench-traffic@"+uid+".socket"
for args in (["daemon-reload"],["enable","--now",unit],["is-active",unit]):
    subprocess.run(["/usr/bin/systemctl",*args],check=True)
print("Network accounting socket enabled for your login.")
'''

@dataclass(frozen=True)
class Action:
    name:str
    detail:str
    command:tuple
    admin:bool=False
    payload:bytes=b''
    launch:bool=False

def confirm(parent,name,detail,admin=False):
    d=QDialog(parent)
    d.setWindowTitle('Confirm changes · PulseBench')
    d.resize(565,375)
    col=QVBoxLayout(d)
    label=QLabel(name)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    col.addWidget(label)
    text=QPlainTextEdit()
    text.setReadOnly(True)
    reason=getattr(parent,'requirement_reason','')
    text.setPlainText((reason+'\n\n' if reason else '')+detail)
    col.addWidget(text)
    note=QLabel('Administrator access required. Use only the system authorization prompt. PulseBench never receives your password.' if admin else 'This action runs as your desktop user.')
    note.setWordWrap(True)
    col.addWidget(note)
    check=QCheckBox('I understand and approve the changes listed above.')
    col.addWidget(check)
    buttons=QDialogButtonBox(QDialogButtonBox.Cancel)
    yes=buttons.addButton('Apply changes',QDialogButtonBox.AcceptRole)
    yes.setEnabled(False)
    yes.setAutoDefault(False)
    buttons.button(QDialogButtonBox.Cancel).setDefault(True)
    check.toggled.connect(yes.setEnabled)
    buttons.accepted.connect(d.accept)
    buttons.rejected.connect(d.reject)
    col.addWidget(buttons)
    return d.exec()==QDialog.Accepted and check.isChecked()

def helper_action(folder):
    import base64
    blobs={}
    for name,expected in HASHES.items():
        path=folder/name
        if not path.is_file() or path.is_symlink() or path.stat().st_size>131072:
            raise ValueError('The packaged traffic helper is missing or incomplete. Reinstall the complete Linux package.')
        data=path.read_bytes()
        if hashlib.sha256(data).hexdigest()!=expected:
            raise ValueError('The helper failed its integrity check. Nothing was started.')
        blobs[name]=base64.b64encode(data).decode('ascii')
    return Action('Install and enable per-app network accounting',
        'Install a privileged Linux eBPF helper for UDP, TCP and short connections. It counts traffic, including local traffic. It does not capture packet contents.\n\n'
        '• Add traffic and traffic.bpf.o in /usr/local/libexec/pulsebench-traffic.\n'
        '• Add pulsebench-traffic@.service and .socket in /etc/systemd/system. Reload systemd.\n'
        f'• Enable pulsebench-traffic@{os.getuid()}.socket now and at boot. The privileged service starts on demand and reads socket ownership and byte counters for your user.\n'
        '• Existing different files will not be replaced. Network recording is a separate opt-in.\n'
        'Start the service once to verify a reply. No network snapshots are saved by this check. A failed install can leave files in place.',
        ('/usr/bin/python3','-I','-S','-c','hashes='+repr(HASHES)+'\n'+INSTALL),True,json.dumps(blobs).encode())

def package(name):
    if name not in ('coolercontrol','mangohud','openrgb'):raise ValueError('Unsupported component')
    if Path('/run/ostree-booted').exists() and Path('/usr/bin/rpm-ostree').exists():
        cmd=('/usr/bin/rpm-ostree','install',name)
        effect='This layers packages into the next system deployment. Restart later to use them. PulseBench will not reboot your PC.'
    elif Path('/usr/bin/apt-get').exists():
        cmd=('/usr/bin/apt-get','install','--no-remove','-y',name)
        effect='The system package manager may also upgrade dependencies and run package setup scripts.'
    elif Path('/usr/bin/dnf').exists():
        cmd=('/usr/bin/dnf','install','-y',name)
        effect='The system package manager may also upgrade dependencies and run package setup scripts.'
    else:raise ValueError('No supported system package manager was detected. Use the official package link in Optional features.')
    return Action('Install '+name,
        'Download and install '+name+' and required dependencies system-wide using configured repositories. No repository will be added. Package installation can fail if the repository lacks this package.\n\n'+effect+
        (' CoolerControl packages may install services and hardware access rules. Starting a controller may apply existing fan profiles.' if name=='coolercontrol' else
         ' OpenRGB may install device access rules.' if name=='openrgb' else ' Steam launch options are configured separately.')+
        '\n\nCommand to authorize\n'+' '.join(cmd),cmd,True)

def controller(user):
    name='coolercontrol-monitor.service' if user else 'coolercontrold.service'
    cmd=('/usr/bin/systemctl',)+(('--user',) if user else ())+('start',name)
    return Action('Start CoolerControl',
        'Start '+name+(' for your current login.' if user else ' for the system.')+
        ' The controller may immediately apply previously saved fan profiles and change fan speeds. Review those profiles first. PulseBench stays in its current permission mode. No new startup rule or curve is created.',cmd,not user)

def rgb_action(flatpak):
    cmd=('/usr/bin/flatpak','run','org.openrgb.OpenRGB') if flatpak else ('/usr/bin/openrgb',)
    return Action('Open OpenRGB','Launch OpenRGB as your desktop user. It may scan hardware and apply its saved lighting options. PulseBench will not enable the SDK server or change lighting rules.',cmd,launch=True)

class Progress(QDialog):
    running=True
    def reject(self):
        if not self.running:super().reject()
    def closeEvent(self,e):
        if self.running:e.ignore()
        else:super().closeEvent(e)

def run_action(parent,action):
    if not confirm(parent,action.name,action.detail,action.admin):return False
    args=((PK,'--disable-internal-agent') if action.admin else ())+action.command
    if not os.access(args[0],os.X_OK) or not os.access(action.command[0],os.X_OK):
        QMessageBox.warning(parent,'Setup unavailable','Required system tool missing. No changes were attempted.')
        return False
    dialog=Progress(parent)
    dialog.setWindowTitle(action.name)
    layout=QVBoxLayout(dialog)
    note=QLabel('Waiting for Linux authorization or installation…' if action.admin else 'Starting…')
    note.setWordWrap(True)
    layout.addWidget(note)
    out=QPlainTextEdit()
    out.setReadOnly(True)
    out.setMaximumBlockCount(140)
    layout.addWidget(out)
    close=QPushButton('Close')
    close.setEnabled(False)
    close.clicked.connect(dialog.accept)
    layout.addWidget(close)
    dialog.resize(530,315)
    proc=QProcess(dialog)
    env=QProcessEnvironment.systemEnvironment()
    for key in env.keys():
        if key.startswith(('LD_','_PYI','PYTHON')):env.remove(key)
    env.insert('PATH','/usr/sbin:/usr/bin')
    proc.setProcessEnvironment(env)
    proc.setWorkingDirectory('/')
    proc.setProgram(args[0])
    proc.setArguments(list(args[1:]))
    if action.launch:
        ok,_=proc.startDetached()
        if not ok:QMessageBox.warning(parent,'Launch failed','Could not start '+action.name)
        return ok
    proc.setProcessChannelMode(QProcess.MergedChannels)
    def read():
        buf=bytes(proc.readAllStandardOutput()).decode(errors='replace')
        if buf:out.appendPlainText(buf.rstrip())
    proc.readyReadStandardOutput.connect(read)
    dialog.success=False
    def done(code,status):
        read()
        dialog.running=False
        dialog.success=code==0 and status==QProcess.NormalExit
        if dialog.success:msg='Completed. Check the updated status in Setup.'
        elif action.admin and code in (126,127):msg='Authorization cancelled or unavailable. PulseBench will not retry automatically.'
        else:msg='Setup did not finish. Check the system output before retrying. Some changes may have been applied.'
        note.setText(msg)
        close.setEnabled(True)
    def started():
        if action.payload:proc.write(action.payload)
        proc.closeWriteChannel()
    proc.started.connect(started)
    proc.finished.connect(done)
    proc.errorOccurred.connect(lambda e:done(-1,None) if e==QProcess.FailedToStart else None)
    proc.start()
    dialog.exec()
    return dialog.success

def local_network(parent,w):
    from process_context import policy,set_mode,NETWORK
    before=policy(w.db)
    if before[0]==NETWORK:return False
    if not confirm(parent,'Enable per-app traffic for future graphs',
        f'Current process recording mode: {before[0]}. Change it to Network only while PulseBench records. '
        'Save active app names and network totals locally. Existing history is preserved. '
        'Past traffic cannot be reconstructed. Without the optional helper only established TCP connections are visible. '
        'No privileged service or system setting changes. Turn off in Settings → Process context.'):return False
    with w.db:
        if policy(w.db)!=before:raise ValueError('The recording preference changed. Please review it again.')
        set_mode(w.db,NETWORK)
    return True

def local_period(parent,w):
    if w.period==1:return False
    if w.bench.busy() or w.capture.active:raise ValueError('Finish the current capture or benchmark before changing its interval.')
    if not confirm(parent,'Improve graph resolution',
        f'Change the recording interval from {w.period} seconds to 1 second for future measurements, captures and benchmarks. '
        'Faster sampling uses more CPU and disk space. Older samples may reach your configured storage limit sooner. '
        'Existing graphs cannot gain missing samples. Change this back in Settings → Recording.'):return False
    if not w.settings.apply_calibration(1):raise ValueError('The interval could not be saved.')
    return True

def local_frames(parent,w):
    import guided
    on,linked,problem=guided.frame_status()
    if problem:raise ValueError(problem)
    if not guided.mango():return run_action(parent,package('mangohud'))
    if linked and not on:
        coverage=guided.game_coverage()
        if not (coverage.pending or coverage.legacy or coverage.problem):
            w.settings.frame_toggle.setChecked(True)
            return guided.frame_status()[0]
    return bool(guided.configure(parent,w))

def network_needs(w,helper=None):
    from process_context import policy,OFF
    helper=helper or network_status(w)
    result=[]
    if policy(w.db)[0]==OFF:
        result.append(('Turn on app traffic…','Traffic recording is off. Enable it for future graphs.',local_network))
    if not helper.socket:
        result.append(('Enable UDP helper…','UDP and short-lived connections need the optional privileged helper.',install_helper))
    elif helper.problem:
        result.append(('Verify helper…',helper.problem,install_helper))
    return result

def game_needs(w,coverage=None):
    import guided
    on,linked,problem=guided.frame_status()
    if problem:return [('Recording requirements…',problem,local_frames)]
    if not guided.mango():
        return [('Install MangoHud…','Automatic Steam FPS recording needs MangoHud.',local_frames)]
    if on and linked:
        coverage=coverage or guided.game_coverage()
        if coverage.pending or coverage.legacy or coverage.problem:
            return [('Review Steam games…',coverage.summary+'. Exit Steam before applying changes.',local_frames)]
        return []
    return [('Enable game recording…','Enable frame logging for future sessions. Steam launch edits require Steam to be closed.',local_frames)]

def helper_problem():
    """Read-only prerequisite checks. No connection to the activation socket."""
    from resources import host
    uid=os.getuid()
    if not uid:return 'Network accounting requires a regular desktop user.'
    if not Path('/run/systemd/system').is_dir() or not os.access('/usr/bin/systemctl',os.X_OK):
        return 'The helper requires systemd as the system service manager.'
    group=Path(f'/sys/fs/cgroup/user.slice/user-{uid}.slice/user@{uid}.service')
    if not Path('/sys/fs/cgroup/cgroup.controllers').is_file() or not group.is_dir():
        return 'The helper needs the systemd user session on cgroup v2.'
    if not os.access(PK,os.X_OK) or not os.access('/usr/bin/python3',os.X_OK):
        return 'Helper setup needs pkexec and system Python 3.'
    if not (any(Path(d,'libbpf.so.1').is_file() for d in ('/usr/lib64','/usr/lib','/usr/lib/x86_64-linux-gnu'))
            or 'libbpf.so.1 ' in host('/usr/sbin/ldconfig','-p')):
        return 'The system library libbpf.so.1 is required for UDP accounting.'
    try:enable_action()
    except (OSError,ValueError) as exc:return str(exc)
    return ''

def enable_action():
    # Reuse an existing system-managed installation without replacing shared files.
    units=Path('/etc/systemd/system')
    folder=Path('/usr/local/libexec/pulsebench-traffic')
    for name,digest in HASHES.items():
        unit=name.endswith(('.socket','.service'))
        path=(units if unit else folder)/name
        if not path.is_file():return helper_action(root()/'net-accounting')
        for part in (path,*path.resolve().parents):
            info=part.stat()
            if part.is_symlink() or info.st_uid or info.st_mode&0o022:
                raise ValueError('Untrusted helper installation. No changes made.')
        if unit and hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
            raise ValueError('Existing service definitions differ. No changes made.')
    unit=f'pulsebench-traffic@{os.getuid()}.socket'
    return Action('Enable installed network helper',
        f'Enable {unit} now and at boot. Reuse the existing system installation, which may differ from this release. '
        'The privileged service starts on demand to count per-app TCP and UDP traffic, including local connections. '
        'Start the service once to verify a reply without saving a snapshot. No helper files will be replaced. Recording preferences stay unchanged. Revoke in Settings → Dependencies.',
        ('/usr/bin/systemctl','enable','--now',unit),True)

def verify_helper():
    from app_traffic import snapshot
    try:snapshot()
    except (OSError,ValueError) as exc:
        raise ValueError('The helper did not provide a valid reply. UDP is unverified. Check the service or revoke it in Settings → Dependencies. '+str(exc)) from exc

def install_helper(parent,w):
    from guided import network_socket
    if network_socket():
        if not confirm(parent,'Verify UDP accounting',
            'Request one snapshot from the installed helper. This can start its privileged service on demand. '
            'The check saves no network records and changes no startup settings.'):return False
    else:
        problem=helper_problem()
        if problem:raise ValueError(problem)
        if not run_action(parent,enable_action()):return False
        if not network_socket():raise ValueError('Setup finished but no network socket was found. Check systemd in Settings → Dependencies.')
    verify_helper()
    QMessageBox.information(parent,'Network helper','Valid helper reply received. Traffic logging still follows your process privacy setting.')
    return True

def controller_action(parent,w):
    from resources import host
    for user in (True,False):
        base=['/usr/bin/systemctl']+(['--user'] if user else [])
        service='coolercontrol-monitor.service' if user else 'coolercontrold.service'
        state=host(*base,'show',service,'-p','LoadState','--value')
        if state=='loaded':
            if host(*base,'is-active',service)=='active':
                QMessageBox.information(parent,'CoolerControl','The controller is running. Check local read access and the controller token if discovery fails.')
                return False
            return run_action(parent,controller(user))
        if state and state!='not-found':raise ValueError('Controller service is '+state+'. PulseBench will not change this service.')
    if Path('/usr/bin/coolercontrold').exists():raise ValueError('Controller installed without a recognized service. No changes made.')
    return run_action(parent,package('coolercontrol'))

def rgb(parent,w):
    from resources import host
    if Path('/usr/bin/openrgb').is_file():return run_action(parent,rgb_action(False))
    if host('/usr/bin/flatpak','info','--show-ref','org.openrgb.OpenRGB'):return run_action(parent,rgb_action(True))
    return run_action(parent,package('openrgb'))

def attempt(parent,w,callback):
    import sqlite3
    try:return callback(parent,w)
    except (OSError,sqlite3.Error,ValueError) as exc:
        QMessageBox.warning(parent,'Setup unavailable',str(exc))
        return False

def offer_button(parent,w,needs):
    button=QPushButton(parent)
    def refresh():
        options=needs(w)
        button.setVisible(bool(options))
        if options:
            label,hint,fn=options[0]
            button.setText(label)
            button.setToolTip(hint)
            button.setAccessibleDescription(hint)
            button.next_action=fn
        else:button.next_action=None
    def apply():
        if button.next_action:attempt(parent,w,button.next_action)
        refresh()
    button.clicked.connect(apply)
    button.recheck=refresh
    refresh()
    return button

def check(w):
    """Read-only preflight. Never run a repair or wake the network helper."""
    from process_context import policy,CAPTURES
    from cooling_sync import load_policy,MONITOR
    import guided
    coverage=guided.GameCoverage() if guided.frame_status()[2] else guided.game_coverage()
    games=game_needs(w,coverage)
    helper=network_status(w)
    traffic=network_needs(w,helper)
    if policy(w.db)[0]==CAPTURES:
        traffic.insert(0,('Switch to network only…','Traffic is currently restricted to captures and benchmarks.',local_network))
    return {'games':games,'network':traffic,'sampling':w.period>5,
            'game_summary':coverage.summary,'game_issue':coverage.summary if coverage.pending else coverage.problem,
            'udp':helper.socket,'helper':helper,'monitor':load_policy(w.db)==MONITOR}

def offer_missing(parent,w,feature):
    """Called only by an explicit feature request. Recheck even after a decline."""
    w.readiness=check(w)
    options=w.readiness[feature]
    if not options:return False
    _,reason,action=options[0]
    previous=getattr(parent,'requirement_reason','')
    parent.requirement_reason=reason
    try:result=attempt(parent,w,action)
    finally:parent.requirement_reason=previous
    w.readiness=check(w)
    return result

# Authorization is per operation. Only this user's socket and service persist.
REVOKE=r'''
import os,sys,subprocess
uid=os.environ.get("PKEXEC_UID","")
if os.geteuid()!=0 or not uid.isdecimal() or int(uid)<1:sys.exit("Desktop authorization required")
base="pulsebench-traffic@"+str(int(uid))
def run(*args):
    return subprocess.run(["/usr/bin/systemctl",*args],env={"PATH":"/usr/sbin:/usr/bin"}).returncode
disabled=run("disable","--now",base+".socket")
stopped=run("stop",base+".service")
sys.exit(disabled or stopped)
'''

@dataclass(frozen=True)
class HelperStatus:
    text:str
    enabled:bool
    revoked:bool
    socket:bool
    problem:str
    recent:bool

def network_status(w=None):
    from resources import host
    from guided import network_socket,last_interval
    unit=f'pulsebench-traffic@{os.getuid()}'
    def states(suffix):
        return dict(line.split('=',1) for line in host('/usr/bin/systemctl','show',
            unit+suffix,'-p','ActiveState','-p','UnitFileState').splitlines() if '=' in line)
    sock=states('.socket')
    service=states('.service')
    available=network_socket()
    online=available or sock.get('ActiveState') in ('active','activating')
    boot=sock.get('UnitFileState','unknown')
    running=service.get('ActiveState') in ('active','activating','reloading')
    failed='failed' in (service.get('ActiveState'),sock.get('ActiveState'))
    enabled=online or running or boot.startswith('enabled')
    revoked=boot=='disabled' and service.get('ActiveState') in ('inactive','failed') and sock.get('ActiveState') in ('inactive','failed')
    status=('Socket available' if available else 'Socket unavailable')+' · startup '+boot
    problem=''
    if failed:
        status+=' · service failed'
        problem='UDP helper failed. Check Dependencies before relying on traffic graphs.'
    elif not available:
        problem='Network helper missing · TCP fallback'
    elif running:status+=' · service running'
    elif service.get('ActiveState')=='inactive':status+=' · service idle'
    else:status+=' · service state unknown'
    last=last_interval(w.db) if w is not None and available else None
    recent=bool(last and not failed and 0<=time.time()-last<=max(60,w.period*3))
    if available:
        status+=' · recent complete UDP/TCP measurement' if recent else ' · UDP unverified'
        if last:
            try:status+=' · Last complete interval '+time.strftime('%b %d, %H:%M:%S',time.localtime(last))
            except (ValueError,OverflowError,OSError):pass
    else:status+=' · TCP fallback'
    return HelperStatus(status,enabled,revoked,available,problem,recent)

def helper_status():
    state=network_status()
    return state.text,state.enabled,state.revoked

def revoke_helper(parent,w):
    unit=f'pulsebench-traffic@{os.getuid()}'
    action=Action('Revoke privileged network accounting',
        f'Stop and disable {unit}.socket at boot and stop {unit}.service now. '
        'UDP and short connection counters will stop for your Linux account. Other users and shared helper files stay in place. '
        'If app traffic recording is on, established TCP may still be recorded. Past history stays on disk.',
        ('/usr/bin/python3','-I','-S','-c',REVOKE),True)
    if not run_action(parent,action):return False
    status,enabled,verified=helper_status()
    if enabled or not verified:
        raise ValueError('Could not verify helper shutdown. '+status)
    return True

def revoke_access(parent,w):
    from cooling_sync import save_policy,MONITOR
    if not confirm(parent,'Return to monitor only',
        'Block future PulseBench controller requests and transfers and stop automatic lighting. '
        'Previously applied curves and lighting stay in effect. External services and their credentials are unchanged.'):return False
    save_policy(w.db,MONITOR)
    w.lighting.stop()
    return True

def stop_logging(parent,w):
    from process_context import set_mode,OFF
    if not confirm(parent,'Turn off process and traffic recording',
        'Stop saving app names, process statistics and per-app traffic in future samples. '
        'Keep existing history and system-wide network graphs. Revoke the privileged helper separately.'):return False
    with w.db:set_mode(w.db,OFF)
    return True
