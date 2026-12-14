# SPDX-License-Identifier: GPL-3.0-or-later
"""Unprivileged, read-only view of Linux hwmon fan channels."""
import re
from pathlib import Path

def text(path):
    try:
        with path.open(encoding='utf-8') as f:
            return f.read(256).strip()
    except (OSError,UnicodeError):return ''

def integer(path):
    value=text(path)
    return int(value) if len(value)<10 and value.isascii() and value.isdecimal() else None

# Gigabyte SIV A0060507, it87 Sensors configs/Gigabyte/configs/gigabyte-it87-amd.conf
# Display hints only. Never derive a control assignment from these labels.
def header_name(chip,channel):
    if chip!='it8696_a0060507':return ''
    return {'fan1':'CPU_FAN','fan2':'SYS_FAN1','fan3':'SYS_FAN2',
            'fan4':'SYS_FAN3','fan5':'CPU_OPT','fan6':'SYS_FAN4_PUMP'}.get(channel,'')

def inventory(root=Path('/')):
    root=Path(root)
    sys=root/'sys'
    board={key:text(sys/'class/dmi/id'/key) for key in ('board_vendor','board_name','board_version')}
    devices=[]
    for node in sorted((sys/'class/hwmon').glob('hwmon*')):
        try:
            target=node.resolve(strict=True)
            target.relative_to(sys.resolve())
        except (OSError,ValueError,RuntimeError):continue
        chip=text(target/'name')
        if not chip:continue
        channels=[]
        for p in sorted(target.glob('fan*_input')):
            m=re.fullmatch(r'(fan[0-9]+)_input',p.name)
            if not m:continue
            channel=m[1]
            fault=integer(target/(channel+'_fault'))==1
            channels.append({'channel':channel,'label':text(target/(channel+'_label')) or header_name(chip,channel),
                             'rpm':None if fault else integer(p),'fault':fault})
        # A PWM attribute is not a fan/header mapping or proof of working writes.
        pwm=[p.name for p in sorted(target.glob('pwm*')) if re.fullmatch(r'pwm[0-9]+',p.name) and p.is_file()]
        if not channels and not pwm:continue
        device=target/'device'
        if not device.is_symlink() and target.parent.name=='hwmon':
            device=target.parent.parent
        try:
            bound=device.resolve(strict=True)/'driver'
            driver=bound.resolve(strict=True).name if bound.is_symlink() else None
        except (OSError,RuntimeError):driver=None
        devices.append({'chip':chip,'driver':driver,'path':str(target.relative_to(root.resolve())),
                        'channels':channels,'pwm':pwm})
    return {'board':board,'devices':devices}

def report(data):
    board=' · '.join(v for v in data['board'].values() if v)
    lines=['Board: '+(board or 'Not reported by Linux')]
    if not data['devices']:lines.append('No fan monitoring or PWM channels exposed to this app.')
    for d in data['devices']:
        lines+=['',f"{d['chip']} · driver: {d['driver'] or 'not reported'}",
                '  '+d['path']]
        for c in d['channels']:
            name=c['channel']+(' ('+c['label']+')' if c['label'] else '')
            status='Fault reported (RPM ignored)' if c['fault'] else 'Unavailable' if c['rpm'] is None else str(c['rpm'])+' RPM'
            lines.append(f'  {name}: {status} · {classify(d["chip"],c["label"])}')
        lines.append('  PWM interfaces: '+(', '.join(d['pwm']) if d['pwm'] else 'none'))
        lines.append('  Control not verified; channel numbering is not a BIOS header map.')
    return '\n'.join(lines)

def classify(chip,label):
    """Only classify explicit device types and labels. Never infer from a fan number."""
    text=re.sub('[^a-z0-9]+',' ',label.lower())
    if text=='sys fan4 pump':return 'Fan / pump header'
    if 'pump' in text:return 'Pump'
    if chip.lower() in ('amdgpu','nouveau','nvidia','gpu') or 'gpu' in text:return 'GPU fan'
    if chip=='CPU' or re.search(r'\bcpu(?:\s*fan)?\d*\b',text):return 'CPU fan'
    if re.search(r'\b(case|chassis|cha|sys|system)(?:\s*fan)?\d*\b',text):return 'Case fan'
    return 'Unclassified'
