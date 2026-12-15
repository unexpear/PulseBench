# SPDX-License-Identifier: GPL-3.0-or-later
"""Back up and patch only selected native Steam launch options with Steam stopped."""
import hashlib,json,os,re,sys,tempfile,time
from pathlib import Path

home=Path.home()
steam=home/'.local/share/Steam'
config=home/'.config/pulsebench'
launcher=home/'.local/bin/pulsebench-game'
# Only an exact copy of the previous published launcher can be upgraded.
PREVIOUS_LAUNCHER='c6fdfee1895cf6f486d395a1cc7ef429b16575a3475fa2fa3ea834eb7ff36b95'

def previous_launcher(data):
    return hashlib.sha256(data).hexdigest()==PREVIOUS_LAUNCHER

def installed():
    games={}
    for lib in re.findall(r'"path"\s+"([^"]+)"',(steam/'steamapps/libraryfolders.vdf').read_text()):
        for manifest in (Path(lib)/'steamapps').glob('appmanifest_*.acf'):
            values=dict(re.findall(r'^\s*"([^"]+)"\s+"([^"]+)"',manifest.read_text(),re.M))
            title=values['name']
            if title.startswith(('Proton ','Steam Linux Runtime','Steamworks Common Redistributables')):continue
            if int(values['StateFlags'])&4 and values['appid'].isdigit():games[values['appid']]=title
    return games

def _apps(text):
    if not re.fullmatch(r'[/a-zA-Z0-9_.-]+',str(launcher)):raise ValueError('Unsupported launcher path')
    lines=text.splitlines(keepends=True)
    if lines.count('\t'*4+'"apps"\n')!=1:raise ValueError('Unsupported Steam app list')
    start=lines.index('\t'*4+'"apps"\n')+2
    if start>len(lines) or lines[start-1]!='\t'*4+'{\n':raise ValueError('Unexpected Steam config')
    try:end=lines.index('\t'*4+'}\n',start)
    except ValueError:raise ValueError('Incomplete Steam app list') from None
    matches={}
    for i in range(start,end):
        item=lines[i].strip()
        if item.startswith('"') and item.endswith('"') and item[1:-1].isdecimal():
            matches.setdefault(item[1:-1],[]).append(i)
    return lines,end,matches

def _option(game):
    return '\t'*6+f'"LaunchOptions"\t\t"{launcher} {game} %command%"\n'

def _entry(apps,game):
    lines,end,matches=apps
    if not re.fullmatch(r'[0-9]+',game):raise ValueError('Invalid game ID')
    indexes=matches.get(game,[])
    if not indexes:return None
    if len(indexes)!=1 or lines[indexes[0]]!='\t'*5+'"'+game+'"\n':
        raise ValueError('Ambiguous Steam entry')
    a=indexes[0]+2
    if a>=end or lines[a-1]!='\t'*5+'{\n':raise ValueError('Unexpected app entry')
    try:b=lines.index('\t'*5+'}\n',a,end)
    except ValueError:raise ValueError('Incomplete Steam entry') from None
    if any(line.strip() and not line.startswith('\t'*6) for line in lines[a:b]):
        raise ValueError('Unsupported Steam entry format')
    options=[i for i in range(a,b) if lines[i].lstrip().lower().startswith('"launchoptions"')]
    if options and (len(options)!=1 or lines[options[0]]!=_option(game)):
        raise ValueError('Custom launch options preserved')
    return a,b,options

def review(text,games):
    """Classify each installed game against its own exact launch entry."""
    apps=_apps(text)
    changed={};skipped=[]
    for game,name in games.items():
        try:entry=_entry(apps,game)
        except ValueError as exc:
            skipped.append(f'{name} · {exc}')
            continue
        if not entry or not entry[2]:changed[game]=name
    return changed,skipped

def update(text,games,remove=False,*,created=None):
    if created is None:created=set()
    apps=_apps(text)
    lines,end,_=apps
    edits=[]
    added=[]
    for game in dict.fromkeys(games):
        entry=_entry(apps,game)
        if not entry:
            if not remove:
                created.add(game)
                added.extend(['\t'*5+'"'+game+'"\n','\t'*5+'{\n',_option(game),'\t'*5+'}\n'])
            continue
        a,b,options=entry
        if not options and not remove:edits.append((a,a,[_option(game)]))
        if options and remove:
            # Keep a generated block if Steam added any settings after setup.
            if game in created and b==a+1:edits.append((a-2,b+1,[]))
            else:edits.append((options[0],options[0]+1,[]))
    lines[end:end]=added
    for start,stop,replacement in sorted(edits,reverse=True):lines[start:stop]=replacement
    return ''.join(lines)

def main():
    mode=sys.argv[1]
    vdf,=list((steam/'userdata').glob('*/config/localconfig.vdf'))
    if vdf.is_symlink():raise ValueError('Linked Steam configuration is unsupported.')
    games=installed() if mode!='remove' else json.loads((config/'games.json').read_text())
    original=vdf.read_bytes()
    text=original.decode()
    new=update(text,games,mode=='remove')
    print(len(games),'games',new.count(str(launcher)+' '),'configured')
    if mode=='check':
        restored=update(new,games,True)
        print('byte-exact undo:',restored==text)
        return
    if mode not in ('apply','remove'):raise ValueError(mode)
    if mode=='apply':
        approved=set(sys.argv[2:])
        if set(games)!=approved or not launcher.is_file():raise ValueError('Recheck installed games and launcher')
        if update(new,games,True)!=text:raise ValueError('Unexpected difference after undo')
    if new==text:return
    def stopped():
        pid=home/'.steam/steam.pid'
        if pid.exists() and Path('/proc',str(int(pid.read_text().strip()))).exists():raise RuntimeError('Exit Steam first')
    stopped()
    config.mkdir(mode=0o700,parents=True,exist_ok=True)
    backup=config/('localconfig-'+str(time.time_ns())+'.vdf.bak')
    with backup.open('xb') as f:
        os.fchmod(f.fileno(),0o600);f.write(original);f.flush();os.fsync(f.fileno())
    if mode=='apply':(config/'games.json').write_text(json.dumps(games,indent=2))
    with tempfile.NamedTemporaryFile(dir=vdf.parent,delete=False) as f:
        f.write(new.encode());f.flush();os.fsync(f.fileno())
        os.fchmod(f.fileno(),vdf.stat().st_mode&0o777)
    stopped()
    if vdf.is_symlink() or vdf.read_bytes()!=original:raise RuntimeError('Steam config changed')
    os.replace(f.name,vdf)
    assert vdf.read_bytes()==new.encode()
    print('Backup',backup)

if __name__=='__main__':main()
