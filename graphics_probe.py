# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only graphics metrics keyed by PCI address. Never query a suspended adapter."""
import math
from pathlib import Path
import re
import subprocess

FIELDS=('pci.bus_id','utilization.gpu','temperature.gpu','memory.used','memory.total',
        'clocks.current.graphics','clocks.current.memory','power.draw','fan.speed')


def nvidia(rows, devices, out):
    from telemetry import put
    for line in rows.splitlines():
        fields=[s.strip() for s in line.split(',')]
        if len(fields)!=len(FIELDS):continue
        addr=re.sub(r'^0000(?=[a-f0-9]{4}:)','',fields[0].lower())
        if addr not in devices:continue
        prefix=devices[addr]+' '
        for name,value in zip(('usage %','core °C','VRAM used GiB','VRAM total GiB',
                               'core MHz','memory MHz','power W','fan speed %'),fields[1:]):
            try:v=float(value)
            except ValueError:continue
            if not math.isfinite(v) or v<0 or (name.endswith('%') and v>100):continue
            if name.endswith('GiB'):v/=1024
            if prefix+name not in out:put(out,prefix+name,v)
        total=out.get(prefix+'VRAM total GiB')
        used=out.get(prefix+'VRAM used GiB')
        if total and used is not None and used<=total:put(out,prefix+'VRAM used %',100*used/total)


def additional(root,graphics,sleeping,out):
    from telemetry import pci_identity,gpu_display,num,put
    sys=root/'sys'
    nv={}
    for dev in graphics:
        vendor,_,driver=pci_identity(sys,dev)
        if dev in sleeping:
            if vendor=='0x10de':nv=None
            continue
        label=gpu_display(sys,dev)
        if vendor=='0x10de' and driver=='nvidia' and nv is not None:
            nv[dev.name]=label
        if vendor=='0x8086':
            paths=list(dev.glob('drm/card*/gt_cur_freq_mhz'))
            paths+=list(dev.glob('drm/card*/gt/gt*/rps_cur_freq_mhz'))
            paths+=list(dev.glob('tile*/gt*/freq*/cur_freq'))
            for path in sorted(paths):
                value=num(path)
                if value is not None and value>=0:
                    put(out,label+' '+str(path.relative_to(dev))+' MHz',value)
    exe=Path('/usr/bin/nvidia-smi')
    if nv and root==Path('/') and exe.is_file():
        try:
            proc=subprocess.run([str(exe),'--query-gpu='+','.join(FIELDS),'--format=csv,noheader,nounits'],
                capture_output=True,timeout=.65,check=True)
            nvidia(proc.stdout.decode(errors='replace'),nv,out)
        except (OSError,subprocess.SubprocessError):pass
