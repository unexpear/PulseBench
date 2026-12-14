# SPDX-License-Identifier: GPL-3.0-or-later
import temp_units as tu
"""Offline thermal response analysis. No device or controller I/O."""
from statistics import median
from math import isfinite

def valid(v):
    return type(v) in (int,float) and isfinite(v)

def temperature(data,sensor):
    if isinstance(sensor,tuple):
        a,b=(data.get(k) for k in sensor)
        if valid(a) and valid(b) and 0<=min(a,b)<=max(a,b)<=150:return max(a,b)
        return None
    return data.get(sensor)

def response(rows,temp,fan,width=3,delay=5,window=5):
    """Smooth only past samples. Count sustained moves outside a temperature deadband."""
    groups=[];block=[];lost=0
    for ts,data in rows:
        t=temperature(data,temp);rpm=data.get(fan)
        if not valid(t) or not valid(rpm) or not 0<=t<=150 or not 0<=rpm<=100000:
            lost+=1;block=[];continue
        step=getattr(data,'period',1)
        if block and (ts<=block[-1][0] or ts-block[-1][0]>1.6*step):block=[]
        if not block:groups.append(block)
        block.append((ts,t,rpm))
    changes=turns=moves=0
    lags=[];steps=[];samples=0;stalls=0
    for group in groups:
        if len(group)<2:continue
        anchor=group[0][1];rpm_base=group[0][2]
        prior=0;pending=None;heating=None;recent=[]
        for ts,t,rpm in group:
            samples+=1
            stalls+=rpm==0
            if recent:steps.append(ts-recent[-1][0])
            recent=[p for p in recent if ts-p[0]<=window]
            recent.append((ts,t))
            smooth=sum(x[1] for x in recent)/len(recent)
            diff=smooth-anchor
            sign=1 if diff>=width else -1 if diff<=-width else 0
            if not sign:pending=None
            else:
                if not pending or pending[1]!=sign:pending=(ts,sign)
                if ts-pending[0]>=delay:
                    moves+=1;anchor=smooth;pending=None
            if heating and ts-heating[0]>60:heating=None
            if heating and rpm-heating[1]>=max(100,.1*heating[1]):
                lags.append(ts-heating[0]);heating=None
            if len(recent)>1 and t-recent[0][1]>=3 and not heating:heating=(ts,rpm)
            if abs(rpm-rpm_base)>=max(100,.1*rpm_base):
                direction=1 if rpm>rpm_base else -1
                changes+=1
                if prior and direction!=prior:turns+=1
                prior=direction;rpm_base=rpm
    if samples<12:return 'Need 12 or more paired readings in continuous segments across this window. Missing readings break each segment.'
    step=median(steps)
    text=[f'{samples} paired readings · median interval {step:g} s · {lost} missing · {stalls} at zero RPM',
          f'{changes} speed changes of at least 100 RPM and 10% · {turns} reversals',
          f'Preview · {moves} sustained temperature moves with {window} s smoothing, {tu.delta(width):g} {tu.symbol()} hysteresis and {delay} s delay.']
    if step>5 or step>window or (delay and step>delay):
        text.append('Record at 1–5 seconds to resolve short responses. Shorter settings cannot be evaluated reliably.')
    elif len(lags)>=3:
        text.append(f'Median time to a speed rise after a {tu.delta(3):g} {tu.symbol()} increase was {median(lags):g} s across {len(lags)} events. Other inputs can affect RPM.')
    else:text.append('Too few paired warming and speed rises for a response-time estimate.')
    if turns>=4 and turns>=samples*.08:
        text.append('Repeated reversals detected. Compare a wider deadband or longer falling-temperature delay in CoolerControl. Keep rapid heating response available.')
    text.append('This preview estimates changes in the temperature signal. It does not simulate RPM or change controller functions.')
    return '\n'.join(text)

def show_response(parent):
    from PySide6.QtWidgets import QDialog,QFormLayout,QSpinBox,QPlainTextEdit,QPushButton,QVBoxLayout
    d=QDialog(parent);d.resize(660,450);d.setWindowTitle('Fan stability and response')
    col=QVBoxLayout(d);form=QFormLayout();col.addLayout(form)
    out=QPlainTextEdit();out.setReadOnly(True);col.addWidget(out)
    knobs=[]
    def render():
        out.setPlainText(response(parent.rows,parent.temp.currentData(),parent.fan.currentData(),*(k.value() for k in knobs)))
    for label,low,high,value in [('Hysteresis (°C)',1,12,3),('Response delay (s)',0,60,5),('Trailing average (s)',1,60,5)]:
        n=tu.spin(True) if label.startswith('Hysteresis') else QSpinBox();n.setRange(low,high);n.setValue(value);form.addRow(label.split(' (°')[0],n);knobs.append(n)
    for n in knobs:n.valueChanged.connect(render)
    done=QPushButton('Close');done.clicked.connect(d.accept);col.addWidget(done)
    render();d.exec()
