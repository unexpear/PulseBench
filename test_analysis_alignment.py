# SPDX-License-Identifier: GPL-3.0-or-later
"""Check historical and current process clocks without connecting to a live helper."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

import app_traffic
import auto_frames
import equations
import findings
import process_context
import process_ui
import session_report
import telemetry
import traffic_view
from benchmarks import REV


class AnalysisAlignment(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        path=self.root/'test.sqlite'
        telemetry.prepare(path)
        self.db=telemetry.connect(path)
        self.addCleanup(self.db.close)

    def put(self,t,rx=1,**timing):
        data=dict(since=t-.98,network_seconds=1,network_protocols=[['game','UDP',rx*1024,0]])
        data.update(timing)
        self.db.execute('INSERT INTO process_context VALUES(?,?)',(t,json.dumps(data)))

    def test_tracker_timestamps_both_modes_and_clock_jump(self):
        for network in (True,False):
            mono=iter([10,11,12,13,16])
            wall=iter([100.02,101.02,102.8,103.8,106.8])
            tracker=process_context.Tracker(lambda:({},True),mono=lambda:next(mono),wall=lambda:next(wall))
            tracker.resources=Mock()
            tracker.resources.traffic_sample.return_value={}
            tracker.resources.collect.return_value={}
            first,second,step,next_row,gap=(tracker.collect(1,network) for _ in range(5))
            self.assertEqual((second['since'],second['until']),(100.02,101.02))
            self.assertEqual((next_row['since'],next_row['until']),(102.8,103.8))
            for row in (first,step,gap):
                self.assertIsNone(row['since'])
                self.assertNotIn('until',row)

    def test_boundaries_and_crossing_a_viewport(self):
        self.put(101,since=100.02)
        self.put(102,2,since=101.0203,until=102.0203)
        self.put(104,3,since=103.02)
        self.put(105,4,since=104.02,network_partial=True)
        selected=('game','UDP',(traffic_view.RX,))
        rows=list(traffic_view.readings(self.db,100,106,selected))
        ends=[t for t,d in rows]
        self.assertEqual(ends,[101.0203,102.0203,104.02,105.02])
        for t,expected in [(100.02,None),(101.0203,1),(101.0204,2),(103,None),(103.02,None)]:
            pair=traffic_view.covering(rows,ends,t)
            self.assertEqual(pair[1][traffic_view.RX] if pair else None,expected)
            match=next(traffic_view.frame_matches(self.db,100,106,[t]))
            self.assertEqual(match[2]['game','UDP'][traffic_view.RX] if match else None,expected)
        self.assertEqual(rows[-1][1]['source'],'partial')
        # Both sensors are outside a small window that still has a measured value.
        clipped=list(traffic_view.readings(self.db,101.025,101.027,selected))
        self.assertEqual(clipped,[rows[1]])
        totals=app_traffic.range_lines(self.db,100.02,105.03)
        self.assertIn('3.0 seconds',totals[0])
        self.assertIn('RX 6,144 B',totals[-1])

    def test_bad_timestamps_cannot_cover_a_frame(self):
        for values in [dict(since=None),dict(since=100.8),dict(until=101.4),
                       dict(network_seconds=0),dict(network_seconds=45),
                       dict(network_seconds=True),dict(network_seconds=float('nan')),
                       dict(since=99),dict(since=102),dict(since='100')]:
            data=dict(since=100.02,network_seconds=1)
            data.update(values)
            self.assertIsNone(app_traffic.interval_bounds(101,data))
        future=time.time()+300
        self.assertIsNone(app_traffic.interval_bounds(future,dict(since=future-1,network_seconds=1)))

    def test_process_readout_and_live_refresh_follow_the_tracker(self):
        data=dict(since=100.02,network_seconds=1)
        self.assertEqual(process_ui.interval_text(101,data).count('.020 '),2)
        self.assertIn('.021 ',process_ui.interval_text(101,dict(data,until=101.021)))
        self.put(101,1)
        self.put(102,2)
        choice=('game','UDP',(traffic_view.RX,))
        old=list(traffic_view.readings(self.db,100,101,choice))
        track=Mock(intervals=old,ends=[t for t,d in old],rows=[(101,{})],t0=100,t1=101)
        window=Mock(db=self.db,traffic_choice=choice,traffic_plot=track)
        traffic_view.refresh(window,100,102,False)
        self.assertEqual(track.intervals,list(traffic_view.readings(self.db,100,102,choice)))
        self.assertEqual(len(track.intervals),2)

    def test_graphs_insights_and_memory_share_slow_peaks_and_complete_intervals(self):
        # A 37 ms spike beats the robust rule but falls below twice the median.
        session=(42,100,200)
        for t in range(100,200):
            ms=37 if t==140 else 22+t%3
            telemetry.record(self.db,t,{'RAM used %':95 if t<150 else 51},1)
            auto_frames.save(self.db,t,{(42,t):(40,1000,40,t+.01,ms,t+.01)})
            if t==151:continue
            self.put(t,2 if t==140 else 1,network_partial=t==160)
        changes=self.db.total_changes
        report=session_report.build(self.db,session)
        self.assertEqual(report['events'],[40])
        self.assertEqual(report['rows'][40][10],2)
        for i in (51,60):self.assertIsNone(report['rows'][i][10])
        engine=equations.Analysis()
        lines=findings.analyze(self.db,100,200,session,'game',analysis=engine)
        self.assertEqual(engine.threshold,report['threshold'])
        self.assertAlmostEqual(engine.threshold,33.3)
        self.assertEqual(engine.pressure['RAM',True,True],1)
        self.assertIn('98 paired seconds',str(lines))
        self.assertIn('1/1 slow seconds',str(lines))
        self.assertIn('1/100 seconds reached 33.3 ms',str(lines))
        self.assertEqual(self.db.total_changes,changes)

    def test_saved_suite_keeps_distinct_valid_scores_and_flags_skips(self):
        self.db.execute('CREATE TABLE benchmark_runs(id,profile,started,ended,status,summary)')
        for uid,status in enumerate(['Results saved','Cancelled','Failed','Complete','Results saved'],1):
            self.db.execute('INSERT INTO benchmark_runs VALUES(?,?,?,?,?,?)',
                            (uid,'pts/suite',100,124,status,''))
            if uid==5:continue
            folder=self.root/'phoronix'/REV/'test-results'/f'pulsebench-{uid}'
            folder.mkdir(parents=True)
            results=''.join(f'<Result><Identifier>pts/{name}</Identifier><Description>test</Description>'
                            f'<Scale>FPS</Scale><Data><Entry><Value>{value}</Value></Entry></Data></Result>'
                            for name,value in ([('a',100),('b',200),('bad','nan')] if uid!=4 else [('c',300)]))
            (folder/'composite.xml').write_text('<PhoronixTestSuite>'+results+'</PhoronixTestSuite>')
        engine=equations.Analysis()
        engine.benchmarks(self.db,99,125)
        scores=[v.avg for k,v in engine.series.items() if k.endswith('FPS')]
        self.assertEqual(sorted(scores),[100,200,300])
        self.assertIn('skipped tests',str(engine.notes))
        self.assertEqual(engine.skipped,1)
        self.assertEqual(engine.series['Benchmark · pts/suite · Duration s'].n,3)
