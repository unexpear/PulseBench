# SPDX-License-Identifier: GPL-3.0-or-later
import graph_axes
import temp_units as tu
"""Numeric drill-down for both review pages."""
from datetime import datetime
from PySide6.QtCore import Qt,Signal
from PySide6.QtWidgets import (QWidget,QHBoxLayout,QVBoxLayout,QLineEdit,QComboBox,QLabel,
    QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView)
from timeline_views import short_label

METHODS="""<h3>How PulseBench calculates the results</h3>
<p>One row per numeric channel for the selected time and matching hardware profile. Measurements use raw records before graph downsampling. Names, identifiers, settings and other metadata label the measurements. Missing readings stay missing. A dash means a calculation is unavailable. For Fahrenheit, absolute values use °F = 1.8 × °C + 32. Trends and standard deviations use only the 1.8 multiplier.</p>
<p><b>Samples and spread</b> · N counts finite observations. Mean = Σx / N. Population standard deviation σ = √(Σ(x − mean)² / N). Peak time is the first recorded maximum, in local time.</p>
<p><b>Trend per minute</b> · Least-squares slope = 60 × Σ((t − mean t)(x − mean x)) / Σ(t − mean t)². Time is in seconds. Requires three readings. A single slope can hide changes between workloads.</p>
<p><b>Observed time and energy</b> · Add trapezoids (x₁ + x₂) × Δt / 2 only between neighboring readings at the same cadence, up to 1.65 intervals apart. Divide the sum by observed seconds for a time-weighted mean, or by 3,600 for watt-hours on a power channel. Gaps, isolated readings and process samples without a regular cadence contribute no duration. Power channels can overlap. Do not add them as whole-PC power.</p>
<p><b>Pearson r</b> · Σ((x − mean x)(y − mean y)) / √(Σ(x − mean x)² × Σ(y − mean y)²). Compare a sensor against the selected reference in the same snapshot or the game's worst frame in that same clock second. Requires 30 pairs and variation on both sides. Values range from −1 to +1. A shared workload, a single spike or a delayed response can distort correlation. It does not establish cause.</p>
<p><b>Gaming</b> · Overall FPS = 1,000 × total frames / total frame milliseconds. The Measurements mean of one-second FPS weights each second equally. A second counts as slow when its worst frame reaches max(33.3 ms, median + 3 × 1.4826 × MAD). Both the median and median absolute deviation (MAD) use one-second peaks. The session graph, memory pressure analysis and traffic comparison share this rule. Memory pressure compares the share of slow seconds at or above 90% usage vs below it using the first sensor reading per second. Each side needs ten paired seconds.</p>
<p><b>Bursts</b> · With at least 90 recorded seconds, slow seconds up to 30 seconds apart form a cluster. A burst needs at least two slow seconds, touches the opening or closing 15 recorded seconds and stays within its third of the run. Loading screens can produce this pattern, as can other activity.</p>
<p><b>Traffic</b> · KiB/s = bytes / (1,024 × interval seconds). The Gaming comparison uses the chosen app or all apps. Each peak must fall after the start and at or before the end of a complete traffic interval. Older recordings use the stored start and duration to reconstruct the end. Missing rates stay missing. High traffic starts at the 90th percentile. Traffic volume cannot measure ping.</p>
<p><b>Other records</b> · Process history is opt-in and may contain only top processes. Benchmark results include individual scores from expanded suites when the whole run fits the selected range and hardware profile. Check the run log for skipped tests. Captures reuse the original sensor samples. Fan input attribution compares measured case PWM with the strongest verified demand within two percentage points.</p>"""

class Number(QTableWidgetItem):
    def __lt__(self,other):
        return self.data(Qt.UserRole)<other.data(Qt.UserRole)

class Measurements(QWidget):
    changed=Signal()
    def __init__(self,gaming):
        super().__init__()
        layout=QVBoxLayout(self)
        tools=QHBoxLayout()
        self.search=QLineEdit()
        self.search.setPlaceholderText('Filter measurements…')
        tools.addWidget(self.search,1)
        tools.addWidget(QLabel('Correlate sensors with'))
        self.ref=QComboBox()
        self.ref.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.ref.setMinimumContentsLength(16)
        default='Peak frame ms' if gaming else 'CPU usage %'
        self.ref.addItem(default,default)
        tools.addWidget(self.ref,1)
        layout.addLayout(tools)
        names=['Channel','N','Min','Mean','Max','σ','Trend/min','Time mean','Observed s','Wh','Pairs','Pearson r','Peak time']
        table=self.table=QTableWidget(0,len(names))
        table.setHorizontalHeaderLabels(names)
        table.verticalHeader().hide()
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setAlternatingRowColors(True)
        table.setColumnWidth(0,290)
        table.setColumnWidth(12,178)
        table.horizontalHeader().setSectionsMovable(True)
        table.horizontalHeader().setSortIndicator(0,Qt.AscendingOrder)
        layout.addWidget(table)
        self.search.textChanged.connect(self.filter)
        self.ref.activated.connect(lambda *_:self.changed.emit())

    def filter(self,*_):
        word=self.search.text().casefold()
        for i in range(self.table.rowCount()):
            item=self.table.item(i,0)
            self.table.setRowHidden(i,word not in (item.text()+' '+item.toolTip()).casefold())

    def fill(self,analysis):
        table=self.table
        table.setSortingEnabled(False)
        table.setRowCount(len(analysis.series))
        self.ref.clear()
        if analysis.frames:self.ref.addItem('Peak frame ms','Peak frame ms')
        for k in sorted(analysis.keys):
            self.ref.addItem(short_label(k),k)
            self.ref.setItemData(self.ref.count()-1,tu.label(k),Qt.ToolTipRole)
        if self.ref.findData(analysis.reference)<0:self.ref.addItem(analysis.reference,analysis.reference)
        self.ref.setCurrentIndex(self.ref.findData(analysis.reference))
        for i,(key,series) in enumerate(analysis.series.items()):
            name=QTableWidgetItem(short_label(key) if key in analysis.keys else tu.label(key))
            name.setToolTip(tu.label(key)+" · "+graph_axes.explain(key))
            table.setItem(i,0,name)
            for j,v in enumerate(series.values(key),1):
                if v is not None and key.endswith('°C'):
                    if j in (2,3,4,7):v=tu.absolute(v)
                    if j in (5,6):v=tu.delta(v)
                if v is None:label='—'
                elif j==12:label=datetime.fromtimestamp(v).strftime('%Y-%m-%d %H:%M:%S')
                elif j in (1,11):label=f'{v:,}'
                else:label=f'{v:.5g}'
                cell=Number(label)
                cell.setData(Qt.UserRole,float('-inf') if v is None else v)
                cell.setToolTip(tu.label(key)+' · '+(str(v) if v is not None else 'Unavailable'))
                table.setItem(i,j,cell)
        table.setSortingEnabled(True)
        self.filter()
