# SPDX-License-Identifier: GPL-3.0-or-later
"""Back up and patch only selected native Steam launch options with Steam stopped."""
import json,os,re,sys,tempfile,time
from pathlib import Path

home=Path.home()
steam=home/'.local/share/Steam'
config=home/'.config/pulsebench'
launcher=home/'.local/bin/pulsebench-game'

def installed():
    games={}
    for lib in re.findall(r'"path"\s+"([^"]+)"',(steam/'steamapps/libraryfolders.vdf').read_text()):
        for manifest in (Path(lib)/'steamapps').glob('appmanifest_*.acf'):
            values=dict(re.findall(r'^\s*"([^"]+)"\s+"([^"]+)"',manifest.read_text(),re.M))
            title=values['name']
            if title.startswith(('Proton ','Steam Linux Runtime','Steamworks Common Redistributables')):continue
            if int(values['StateFlags'])&4 and values['appid'].isdigit():games[values['appid']]=title
    return games

def update(text,games,remove=False,*,created=None):
    if not re.fullmatch(r'[/a-zA-Z0-9_.-]+',str(launcher)):raise ValueError('Unsupported launcher path')
    if created is None:created=set()
    lines=text.splitlines(keepends=True)
    if lines.count('\t'*4+'"apps"\n')!=1:raise ValueError('Unsupported Steam app list')
    start=lines.index('\t'*4+'"apps"\n')+2
    if lines[start-1]!='\t'*4+'{\n':raise ValueError('Unexpected Steam config')
    for game in games:
        if not re.fullmatch(r'[0-9]+',game):raise ValueError('Invalid game ID')
        end=lines.index('\t'*4+'}\n',start)
        key='\t'*5+'"'+game+'"\n'
        command=f'{launcher} {game} %command%'
        matching=[line for line in lines[start:end] if line.strip()=='"'+game+'"']
        if len(matching)>1 or (matching and matching[0]!=key):raise ValueError('Ambiguous Steam entry')
        if key not in lines[start:end]:
            if remove:continue
            created.add(game)
            lines[end:end]=[key,'\t'*5+'{\n','\t'*5+'}\n']
            end+=3
        a=lines.index(key,start)+2
        if lines[a-1]!='\t'*5+'{\n':raise ValueError('Unexpected app entry')
        b=lines.index('\t'*5+'}\n',a,end)
        options=[i for i in range(a,b) if lines[i].lstrip().lower().startswith('"launchoptions"')]
        value='\t'*6+'"LaunchOptions"\t\t"'+command+'"\n'
        if not options:
            if not remove:lines.insert(a,value)
        elif len(options)==1 and lines[options[0]]==value:
            if remove:
                # Only remove a whole app block if we created it and Steam
                # has not added any other settings since configuration.
                if game in created and b==a+1:del lines[a-2:b+1]
                else:lines.pop(options[0])
        else:raise ValueError(f'Custom options detected for {game}. No edits made.')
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
