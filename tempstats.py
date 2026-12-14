# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-sensor statistics from recorded snapshots, without gap filling."""
import sample_codec
import json
import math
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

@dataclass
class Temperature:
    count:int
    average:float
    peak:float
    peak_at:float

def summarize(rows, stopped=lambda: False):
    out={}
    for stamp,payload in rows:
        if stopped():break
        if not isinstance(payload,dict):continue
        for sensor,value in payload.items():
            if not isinstance(sensor,str) or not sensor.endswith(' °C'):continue
            if type(value) not in (int,float) or not -273.15<=value<=10000:continue
            a=out.get(sensor)
            if a is None:out[sensor]=Temperature(1,float(value),float(value),stamp)
            else:
                a.count+=1
                a.average+=(value-a.average)/a.count
                if value>a.peak:a.peak=float(value);a.peak_at=stamp
    return out

def read_summary(path,begin,end,stopped=lambda: False):
    if not math.isfinite(begin) or not math.isfinite(end) or end<begin:
        raise ValueError('Invalid recording window.')
    def readings(db):
        for stamp,raw in db.execute('SELECT ts,payload FROM samples WHERE ts BETWEEN ? AND ? ORDER BY ts',(begin,end)):
            try:data=sample_codec.decode(db,raw)
            except (ValueError,TypeError,UnicodeError):continue
            yield stamp,data
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True,timeout=4)) as db:
        return summarize(readings(db),stopped)
