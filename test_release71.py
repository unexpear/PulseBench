# SPDX-License-Identifier: GPL-3.0-or-later
import json,tempfile,time,threading,unittest
from pathlib import Path
from unittest.mock import patch
from telemetry import Sample,connect,prepare,record,trim_size,prune,set_size_limit
from long_view import reduce_rows
from quick_tests import thermal,run_probe,describe
from findings import analyze,comparison,frame_summary
from pulsebench import Window,Collector
from PySide6.QtWidgets import QApplication
import auto_frames
import hardware_profiles as hp
import recorder_state


class Release71(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.path=self.root/'history'
        prepare(self.path)
        self.db=connect(self.path)
        self.addCleanup(self.db.close)

    def test_protected_capture_does_not_evict_live_row(self):
        db=self.db
        with db:
            db.execute('CREATE TABLE captures(start REAL,end REAL)')
            db.execute('INSERT INTO captures VALUES(0,4300)')
            for i in range(4300):record(db,i,{'key'*800:42},1)
            set_size_limit(db,16)
            record(db,5000,{'newest':1},1)
            self.assertEqual(trim_size(db,5000),0)
            self.assertEqual(prune(db),0)
        prepare(self.path)
        self.assertEqual(db.execute('SELECT max(ts) FROM samples').fetchone()[0],5000)

    def test_peaks_and_gaps(self):
        def readings():
            for i in range(30000):
                d=Sample({'cpu':120 if i==407 else 0,'fan':-10 if i==20038 else 42})
                d.period=1
                if i<10000 or i>=10050:yield i,d
        out=dict(reduce_rows(readings(),['cpu','fan'],100))
        self.assertEqual(out[407]['cpu'],120)
        self.assertEqual(out[20038]['fan'],-10)
        self.assertTrue(out[10050].break_before)
        self.assertLess(len(out),500)

    def test_insights(self):
        for i in list(range(60))+list(range(100,200)):
            record(self.db,i,{'CPU usage %':96,'CPU die °C':60 if i<60 else 81,
                'CPU policy mean MHz':4200 if i<60 else 3000,'RAM used %':94},1)
        result=' '.join(analyze(self.db,0,200))
        self.assertIn('thermal limiting',result)
        self.assertIn('Memory pressure',result)
        self.assertIn('Longest break',result)

    def test_compare_sessions_and_partial_traffic(self):
        for i in list(range(40))+list(range(200,240)):
            auto_frames.save(self.db,i,{(42,i):[10,100 if i<40 else 200,40,i+.1,45,i+.3]})
            raw=json.dumps({'since':i-.01,'network_seconds':1,'network_protocols':[['game','UDP',100,300]],'network_partial':i==4})
            self.db.execute('INSERT INTO process_context(stamp,data) VALUES(?,?)',(i+.7,raw))
        a=(42,0,40);b=(42,200,240)
        self.assertIn('39 paired',str(analyze(self.db,0,40,a,'game')))
        self.assertIn('-50.0%',comparison(self.db,b,a))
        self.assertEqual(frame_summary(self.db,a)[0],100)
        self.assertEqual(len(auto_frames.history(self.db,0,40,42)),80)

    def test_probe_guard_and_cancel(self):
        self.assertTrue(thermal({}))
        self.assertTrue(thermal({'CPU die °C':81}))
        self.assertTrue(thermal({'CPU die °C':40},True))
        self.assertFalse(thermal({'CPU die °C':40,'GPU chip °C':44},True))
        with patch('quick_tests.Sensors.hardware',lambda s,data:data.update({'CPU die °C':90})),patch('quick_tests.subprocess.Popen') as run:
            self.assertEqual(run_probe('memory',1,self.root,threading.Event())[0],'Stopped')
            run.assert_not_called()
        stop=threading.Event();stop.set()
        self.assertEqual(run_probe('disk',1,self.root,stop)[0],'Cancelled')

    def test_scores(self):
        db=self.db
        db.execute('create table benchmark_runs(id INTEGER PRIMARY KEY,profile TEXT,status TEXT,started REAL,ended REAL,summary TEXT)')
        for i in (1,2):
            raw=json.dumps(dict(scores=[100*i],passes=1,renderer='gpu',peak=60,power={'one':10,'two':5}))
            db.execute("insert into benchmark_runs values(?,'gpu','Complete',1,2,?)",(i,raw))
        result=describe(db,(2,'gpu',1,2,'Complete',raw,''))
        self.assertIn('+100.0%',result)
        self.assertIn('15 W',result)

    def test_long_ui_and_capture(self):
        with self.db:
            for i in range(6000):record(self.db,i,{'CPU die °C':91 if i==39 else 60},1)
        w=Window(self.db,testing=True,control=self.root)
        try:
            w.show();w.freeze();w.span=86400;w.end=6000;w.refresh(True)
            deadline=time.monotonic()+4
            while w.reader.pending and time.monotonic()<deadline:self.app.processEvents();time.sleep(.01)
            self.assertFalse(w.reader.pending)
            self.assertIn(39,w.graph.timestamps)
            self.assertLess(len(w.graph.rows),500)
            w.tabs.setCurrentWidget(w.gaming)
            w.capture_btn.click();self.app.processEvents()
            self.assertTrue(w.capture_dialog.isVisible())
            w.capture.start('test');w.capture_dialog.hide()
            self.assertTrue(w.capture.active)
            w.capture.stop()
        finally:w.close()

    def test_new_recorder_event(self):
        t=time.time()
        recorder_state.note(self.db,'Manual pause')
        self.assertEqual(recorder_state.reason(self.db,t-1,t+1),'Manual pause')

    def test_retry(self):
        rec=Collector(self.path)
        hits=[]
        def cycle():
            hits.append(1)
            if len(hits)==2:rec.close()
        with patch.object(rec,'collect',cycle),patch.object(rec.cv,'wait_for'):
            rec.run()
        self.assertEqual(len(hits),2)
