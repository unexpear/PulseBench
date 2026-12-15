# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded local sensor sampling; measures observed change, not hardware update rate."""
import math
import time
from dataclasses import dataclass
from statistics import median

DURATION=60.0
INTERVAL=.5

@dataclass
class SensorStats:
    samples: int=0
    changes: int=0
    fastest: float | None=None
    peak: float | None=None
    typical: float | None=None

@dataclass
class CalibrationResult:
    elapsed: float
    polls: int
    sensors: dict[str,SensorStats]
    stopped: bool
    mean_poll_gap: float | None=None

def run_calibration(sample, stop, *, duration=DURATION, interval=INTERVAL, clock=time.monotonic):
    if not (math.isfinite(duration) and math.isfinite(interval) and 0<interval and 0<duration):
        raise ValueError('Calibration duration and interval must be positive.')
    start=clock()
    due=start
    polls=0
    current={}
    previous={}
    changes_at={};change_gaps={}
    first_poll=last_poll=None
    while not stop.is_set():
        now=clock()
        if now>=start+duration:break
        if now<due:
            if stop.wait(min(due,start+duration)-now):break
            if clock()>=start+duration:break
        stamp=clock()
        new=sample()
        if first_poll is None:first_poll=stamp
        last_poll=stamp
        polls+=1
        valid={}
        for key,val in new.items():
            if not isinstance(key,str) or type(val) not in (int,float) or not math.isfinite(val):
                continue
            if key.endswith(' °C') and not -273.15<=val<=10000:
                continue
            valid[key]=val
            stats=current.setdefault(key,SensorStats())
            stats.samples+=1
            stats.peak=val if stats.peak is None else max(val,stats.peak)
            if key not in previous:changes_at.pop(key,None)
            elif previous[key]!=val:
                stats.changes+=1
                if key in changes_at:
                    difference=stamp-changes_at[key]
                    if difference>0:
                        stats.fastest=difference if stats.fastest is None else min(difference,stats.fastest)
                        change_gaps.setdefault(key,[]).append(difference)
                changes_at[key]=stamp
        previous=valid
        # Never burst extra reads to catch up after a busy or sleeping system.
        due=max(due+interval,stamp+interval)
    for key,gaps in change_gaps.items():
        if len(gaps)>=3:current[key].typical=median(gaps)
    spacing=(last_poll-first_poll)/(polls-1) if polls>1 else None
    return CalibrationResult(clock()-start,polls,current,stop.is_set(),spacing)

def recommendation(result):
    """Use the fastest repeatable median, never a single transient or an incomplete test."""
    from telemetry import RECORDING_PERIODS
    if (result.stopped or result.elapsed<30 or not result.mean_poll_gap
            or result.mean_poll_gap>INTERVAL*1.5 or result.polls<.8*result.elapsed/INTERVAL):
        return None
    candidates=[(s.typical,k) for k,s in result.sensors.items()
                if s.typical is not None and s.samples>=.9*result.polls and s.changes>=4]
    if not candidates:return None
    median_gap,key=min(candidates)
    period=max((n for n in RECORDING_PERIODS if n<=median_gap),default=RECORDING_PERIODS[0])
    return period,key,median_gap

SCOPES=('All sensors','Network','CPU, GPU and memory','Fans','Temperatures','Storage and power')

def category(key):
    if key.endswith(' °C'):return 'Temperatures'
    if key.endswith((' RPM',' PWM %',' auto start %','Thermal demand %')):return 'Fans'
    if key.startswith(('Wi-Fi [','Ethernet [','Session ')):return 'Network'
    if key.startswith(('CPU ','GPU ','RAM ','Swap ')) and not key.endswith(' W'):return 'CPU, GPU and memory'
    return 'Storage and power'

def probe(scope,session=False):
    """Use a separate baseline. Never consume or update the recorder's counters."""
    from telemetry import Sensors
    sensors=Sensors(period=1)
    if scope=='Temperatures':return sensors.temperatures
    before={}
    generation=None
    def sample():
        nonlocal before,generation
        values=sensors.wifi.sample(time.monotonic()) if scope=='Network' else sensors.sample()
        if session and scope in ('All sensors','Network'):
            from app_traffic import snapshot
            try:current,rows=snapshot()
            except (OSError,ValueError):current,rows=None,{}
            if current and current==generation:
                # Only count sockets with protocol information. Compare byte
                # increments directly so clock jitter cannot create changes.
                totals={(p,d):0 for p in (6,17) for d in ('RX','TX')}
                for cookie,(rx,tx,_,proto,__) in rows.items():
                    if proto not in (6,17):continue
                    a,b=before.get(cookie,(0,0))[:2]
                    if rx>=a and tx>=b:
                        totals[proto,'RX']+=rx-a
                        totals[proto,'TX']+=tx-b
                for (p,d),amount in totals.items():
                    values[f"Session {'UDP' if p==17 else 'TCP'} {d} B"]=amount
            before,generation=rows,current
        return {k:v for k,v in values.items() if scope=='All sensors' or category(k)==scope}
    return sample
