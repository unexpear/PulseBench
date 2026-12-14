# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
import csv,tempfile,time,unittest
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from telemetry import prepare,connect,record,prune,RETENTION
from pulsebench import Window
from capture_ui import jumps,csv_capture
from benchmarks import official_result

class CaptureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        p=self.root/'history.sqlite3';prepare(p)
        self.db=connect(p)
        self.win=Window(self.db,testing=True)
    def tearDown(self):
        self.win.close();self.db.close();self.temp.cleanup()
    def test_phoronix_multi_pass_uses_raw_score_count(self):
        f=self.root/'composite.xml'
        f.write_text("""<PhoronixTestSuite><Result><Identifier>pts/smallpt-1.2.1</Identifier>
          <Scale>Seconds</Scale><Data><Entry><Value>15.482</Value>
          <RawString>14.882:15.459:16.104</RawString></Entry></Data></Result></PhoronixTestSuite>""")
        self.assertEqual(official_result(self.root,'pts/smallpt-1.2.1'),(15.482,3))
        self.assertIsNone(official_result(self.root,'pts/c-ray-2.0.0'))
    def test_capture_buttons_use_the_entered_name_and_selected_duration(self):
        c=self.win.capture
        for idx,label,duration in [(1,'Chivalry 2 match',60),(0,'Indefinite',None)]:
            c.name.setText(label);c.duration.setCurrentIndex(idx)
            c.begin.click()
            row=c.selected()
            self.assertEqual(row[1],label)
            self.assertEqual(row[3],None if duration is None else row[2]+duration)
            c.finish.click()
            self.assertEqual(c.selected()[-1],'No samples')
    def test_timed_capture_restores_background_and_exports_actual_samples(self):
        w=self.win; w.toggle_record();self.assertTrue(w.paused)
        w.capture.start('Timed test',60)
        uid,t,deadline=w.capture.active
        self.assertFalse(w.paused)
        self.assertAlmostEqual(deadline-t,60)
        with self.db:
            for i in (-1,1,21,41,61):
                record(self.db,t+i,{'CPU °C':40+i/10})
        w.capture.close_at(deadline)
        self.assertTrue(w.paused)
        self.assertEqual(w.capture.selected()[-1],'Complete')
        out=self.root/'capture.csv'
        self.assertEqual(csv_capture(self.db,w.capture.selected(),out),3)
        with out.open() as f:
            rows=list(csv.DictReader(f))
        self.assertEqual([float(r['CPU °C']) for r in rows],[40.1,42.1,44.1])
        w.capture.show_trace();self.assertTrue(any(kind=='capture' for _,_,kind in w.intervals))
    def test_indefinite_capture_stop_leaves_background_on(self):
        self.win.capture.start('Manual test',0)
        self.assertIsNone(self.win.capture.active[2])
        self.win.capture.stop()
        self.assertFalse(self.win.paused)
        self.assertEqual(self.win.capture.selected()[1],'Manual test')
    def test_background_ages_out_but_capture_is_preserved(self):
        then=time.time()-RETENTION-100
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO preferences VALUES('retention_days',7)")
            self.db.execute("INSERT INTO captures(label,start,end,status) VALUES('protected',?,?,'Complete')",(then,then+45))
            record(self.db,then-20,{'CPU °C':32})
            record(self.db,then+20,{'CPU °C':49})
            prune(self.db)
            self.assertEqual(self.db.execute('SELECT ts FROM samples').fetchall(),[(then+20,)])
    def test_benchmark_keeps_trace_after_background_expiration(self):
        t=time.time()-RETENTION-300
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO preferences VALUES('retention_days',7)")
            self.db.execute("INSERT INTO benchmark_runs(profile,started,ended,status,summary,log) VALUES('smallpt',?,?,'Complete','','')",(t,t+60))
            for offset in (-60,-40,0,60,100,120): record(self.db,t+offset,{'CPU usage %':20})
            prune(self.db)
        self.assertEqual([i[0]-t for i in self.db.execute('SELECT ts FROM samples ORDER BY ts')],[-40,0,60,100])
    def test_deadline_uses_elapsed_time_even_if_wall_clock_jumps(self):
        w=self.win
        w.capture.start('Timed test',60)
        _,start,target=w.capture.active
        started,_=w.capture.clock
        with patch('capture_ui.time.monotonic',return_value=started+1), patch('capture_ui.time.time',return_value=target+3600):
            w.capture.tick()
            self.assertIsNotNone(w.capture.active)
        with patch('capture_ui.time.monotonic',return_value=started+61), patch('capture_ui.time.time',return_value=target):
            w.capture.tick()
        self.assertIsNone(w.capture.active)
        self.assertEqual(w.capture.selected()[4],target)
    def test_long_chart_and_mixed_units_render(self):
        w=self.win
        t=time.time()
        with self.db:
            for i in range(400):
                record(self.db,t-(399-i)*20,{'CPU usage %':72,'RAM used %':50,'RAM used GiB':16})
        w.show()
        w.range.setCurrentIndex(3)
        w.pick.setCurrentIndex(1)
        self.assertEqual(len(w.graph.rows),400)
        self.assertEqual(len(w.graph.series),3)
        self.assertFalse(w.grab().isNull())
    def test_jumps_are_not_detected_across_gap_or_missing_value(self):
        key='CPU °C'
        self.assertEqual(list(jumps([(20,{key:40}),(40,{key:46}),(60,{}),(80,{key:62}),(180,{key:80}),(200,{key:86})],key)),[(40,46),(200,86)])

if __name__=='__main__':unittest.main(verbosity=2)
