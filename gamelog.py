# SPDX-License-Identifier: GPL-3.0-or-later
"""Local reading of official MangoHud frame-metrics CSVs. No Steam or driver changes."""
import csv
import math
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

MAX_BYTES = 32 * 1024 * 1024
MAX_SAMPLES = 400_000

@dataclass(frozen=True)
class Sample:
    sec: float
    fps: float | None
    ms: float | None

def number(value):
    try: x = float(value)
    except ValueError: return None
    return x if math.isfinite(x) and 0 < x < 1e6 else None

def read_log(path):
    path = Path(path)
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError('Choose a regular MangoHud CSV under 32 MiB.')
    out=[]; columns=None; skipped=0
    with path.open(encoding='utf-8-sig',newline='') as f:
        for row in csv.reader(f):
            if columns is None:
                names=[x.strip().lower() for x in row]
                if {'fps','frametime','elapsed'} <= set(names):
                    if any(names.count(k)!=1 for k in ('elapsed','fps','frametime')):
                        raise ValueError('Ambiguous MangoHud columns.')
                    columns=tuple(names.index(k) for k in ('elapsed','fps','frametime'))
                continue
            if not row:continue
            try:
                elapsed, fps, ms = (row[i] for i in columns)
                ns=int(elapsed)
                if not 0 <= ns <= 86400*10**9:raise ValueError()
            except (IndexError,ValueError):
                skipped+=1;continue
            t=ns/1e9
            if out and t<out[-1].sec:
                raise ValueError('Elapsed times restart or go backwards. Import one log per session.')
            a,b=number(fps),number(ms)
            if a is None and b is None:skipped+=1;continue
            out.append(Sample(t,a,b))
            if len(out)>MAX_SAMPLES:raise ValueError('Too many samples for one import. Choose a shorter log.')
    if not out:raise ValueError('No frame samples found. Open the MangoHud run CSV, not its summary CSV.')
    return out,skipped

def percentile(values,p):
    """Nearest rank across logged observations, not rendering frames."""
    if not values:return None
    values=sorted(values)
    return values[max(0,math.ceil(p*len(values))-1)]

def guess_start(path):
    match=re.search(r'(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})\.csv$',Path(path).name,re.I)
    if not match:return None
    try:return datetime.strptime(match[1],'%Y-%m-%d_%H-%M-%S')
    except ValueError:return None

def pixel_extrema(rows,width,duration,attr):
    """Do not replace a one-sample hitch with a bucket mean."""
    bins={}
    for item in rows:
        n=getattr(item,attr)
        if n is None:continue
        x=min(width-1,max(0,int(item.sec/duration*(width-1))))
        lo,hi=bins.get(x,(n,n))
        bins[x]=min(n,lo),max(n,hi)
    return bins
