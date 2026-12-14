# SPDX-License-Identifier: GPL-3.0-or-later
"""Clock-aligned, adaptive major ticks and 12-hour local display formatting."""
import math
from datetime import datetime,timedelta

DAY=86400
MIN_SPAN=5
MAX_SPAN=7*DAY
STEPS=(1,2,5,10,15,20,30,60,120,180,300,600,900,1200,1800,3600,
       7200,10800,14400,21600,28800,43200,DAY,2*DAY,3*DAY,7*DAY)
QTIME_FORMAT='MMM d, yyyy  h:mm:ss AP'

def as_local(stamp):
    return datetime.fromtimestamp(stamp).astimezone()

def clock(dt,seconds=False):
    return dt.strftime('%I:%M:%S %p' if seconds else '%I:%M %p').lstrip('0')

def stamp_text(stamp,seconds=True,year=False):
    d=as_local(stamp)
    date=f'{d:%b} {d.day}'+(f', {d.year}' if year else '')
    return f'{date} · {clock(d,seconds)}'

def bound_span(value):return min(MAX_SPAN,max(MIN_SPAN,value))

def span_label(seconds):
    for size,label in ((DAY,'d'),(3600,'h'),(60,'min'),(1,'s')):
        whole=seconds/size
        if abs(round(whole)-whole)<.0001:return f'{round(whole)} {label}'
    return f'{seconds:.1f} s'

def zoom_end(end,old_span,new_span,fraction):
    # Cursor-anchored zoom: the time below the cursor stays there.
    return end+(1-min(1,max(0,fraction)))*(new_span-old_span)

def nice_step(span,slots):
    ideal=span/max(1,slots)
    return next((step for step in STEPS if step>=ideal),STEPS[-1])

def tick_list(begin,end,width,local=as_local):
    """Return (epoch, label). Time coordinates are elapsed seconds, even through DST."""
    if not math.isfinite(begin) or not math.isfinite(end) or end<=begin or width<=0:return []
    span=end-begin
    # Use local-clock offsets instead of rounding elapsed values and truncating seconds.
    # Include each offset independently, so repeated times in fall are distinct.
    offset=lambda t:int((local(t).utcoffset() or timedelta()).total_seconds())
    checks=max(1,math.ceil(span/(6*3600)))
    offsets={offset(begin+span*i/checks) for i in range(checks+1)}
    show_date=local(begin).date()!=local(end).date()
    label_px=135 if len(offsets)>1 else 111 if show_date else 94
    step=nice_step(span,max(1,width//label_px))
    stamps=set()
    for shift in offsets:
        t=math.ceil((begin+shift)/step)*step-shift
        while t<=end:
            if offset(t)==shift:stamps.add(t)
            t+=step
    ticks=[]
    for t in sorted(stamps):
        if ticks and (t-ticks[-1][0])*width/span<label_px*.86:continue
        dt=local(t)
        date=f'{dt:%b} {dt.day}'
        if step>=DAY:label=date
        else:
            label=clock(dt,step<60)
            if show_date:label=date+' '+label
            if len(offsets)>1:label+=f' {dt.tzname() or ""}'.rstrip()
        ticks.append((t,label))
    return ticks
