# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep app controls on the login drive and let the user relocate local data."""
from contextlib import closing
from pathlib import Path
import json,os,shutil,sqlite3,tempfile

DB = 'telemetry.sqlite3'
FOLDER = 'PulseBench Data'
CONFIG = 'save-folder.json'

def locations(control):
    file=control/CONFIG
    if not file.exists():return control,None
    data=json.loads(file.read_text(encoding='utf-8'))
    if not isinstance(data,dict):raise ValueError('Invalid save folder settings.')
    def path(key):
        value=data.get(key)
        if value is None:return None
        if not isinstance(value,str) or not Path(value).is_absolute():
            raise ValueError('Invalid save folder path.')
        return Path(value)
    return path('active') or control,path('pending')

def save(control,active,pending):
    control.mkdir(parents=True,exist_ok=True)
    fd,path=tempfile.mkstemp(prefix='.save-folder-',dir=control,text=True)
    temp=Path(path)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:
            json.dump({'active':str(active),'pending':str(pending) if pending else None},f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp,control/CONFIG)
    finally:temp.unlink(missing_ok=True)

def queue(control,parent):
    active,_=locations(control)
    root=Path(parent).resolve(strict=True)
    if not root.is_dir():raise NotADirectoryError(root)
    target=root/FOLDER
    if target==active:raise ValueError('That is already the current save folder.')
    if target.exists() or target.is_symlink():
        raise FileExistsError(f'{target} already exists. Choose another folder to avoid overwriting it.')
    # Probe actual write access, including read-only mounts and ACLs.
    with tempfile.TemporaryDirectory(dir=root,prefix='.pulsebench-check-'):pass
    save(control,active,target)
    return target

def cancel(control):
    active,_=locations(control)
    save(control,active,None)

def check_active(control,active):
    if active!=control and not (active/DB).is_file():
        raise FileNotFoundError(f'The current PulseBench data folder is unavailable:\n{active}\n\nReconnect the drive or restore the folder, then open PulseBench again.')

def copy_database(source,staged,final):
    old=source/DB
    dest=staged/DB
    if old.exists():
        with closing(sqlite3.connect(old.as_uri()+'?mode=ro',uri=True,timeout=4)) as src:
            with closing(sqlite3.connect(dest)) as dst:
                src.backup(dst)
                if dst.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='benchmark_runs'").fetchone():
                    for uid,log in dst.execute('SELECT id,log FROM benchmark_runs WHERE log != ?',('',)).fetchall():
                        try:rel=Path(log).relative_to(source/'phoronix')
                        except ValueError:continue
                        if '..' not in rel.parts:
                            dst.execute('UPDATE benchmark_runs SET log=? WHERE id=?',(str(final/'phoronix'/rel),uid))
                dst.commit()
                if dst.execute('PRAGMA quick_check').fetchone()!=('ok',):
                    raise sqlite3.DatabaseError('The copied database did not pass its integrity check.')
    else:
        with closing(sqlite3.connect(dest)) as dst: dst.execute('PRAGMA user_version=0')

def activate(control):
    """Called at launch under the single-instance lock, before opening connections."""
    active,pending=locations(control)
    check_active(control,active)
    if pending is None:return active,None
    try:
        if pending.exists() or pending.is_symlink():
            raise FileExistsError(f'{pending} already exists. No files were overwritten.')
        if active/'phoronix' in pending.parents:
            raise ValueError('Choose a folder outside the current benchmark data.')
        with tempfile.TemporaryDirectory(prefix='.pulsebench-copy-',dir=pending.parent) as temp:
            stage=Path(temp)/FOLDER
            stage.mkdir(mode=0o700)
            copy_database(active,stage,pending)
            if (active/'phoronix').is_dir():
                shutil.copytree(active/'phoronix',stage/'phoronix',symlinks=True)
            if pending.exists() or pending.is_symlink():
                raise FileExistsError(f'{pending} already exists. No files were overwritten.')
            os.rename(stage,pending)
        save(control,pending,None)
        return pending,None
    except (OSError,ValueError,sqlite3.Error) as exc:
        cancel(control)
        return active,f'Could not switch save folders. PulseBench kept your original data.\n\n{exc}'
