# SPDX-License-Identifier: GPL-3.0-or-later
import os,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from process_context import (ALL,CAPTURES,OFF,Process,Tracker,app_label,at,parse_stat,policy,
    scan,set_mode,store)
from process_ui import ProcessContext,ProcessPolicy
from pulsebench import Collector,Window
from telemetry import connect,prepare,prune,record

def write_stat(path,pid,name,start,cpu):
    fields=['R']+['0']*28
    fields[19]=str(start);fields[11]=str(cpu)
    path.mkdir(parents=True,exist_ok=True)
    (path/'stat').write_text(f'{pid} ({name}) '+' '.join(fields))

FIXTURE={'apps':[('Microsoft Edge',8),('Chivalry 2',3)],'top':[('Chivalry 2',156.0)],
         'since':100,'partial':False,'accessible':True}

class ProcessTests(unittest.TestCase):
    def test_process_stat_and_known_titles_no_tab_or_window_guess(self):
        with tempfile.TemporaryDirectory() as root:
            p=Path(root)
            write_stat(p/'123',123,'name ) bytes',245,75)
            write_stat(p/'124',124,'msedge',300,84)
            (p/'124'/'cmdline').write_text('SECRET browser URL ignored')
            uid=os.geteuid()
            if uid==0:
                self.assertEqual(scan(p,uid=0),({},False))
            else:
                procs,complete=scan(p,uid=uid);self.assertTrue(complete)
                self.assertEqual(procs[123],Process('name ) bytes',245,75))
                self.assertEqual(procs[124].name,'msedge')
                self.assertNotIn('SECRET',str(procs))
            self.assertIsNone(parse_stat('124 broken'))
            self.assertEqual(app_label('msedge.exe'),'Microsoft Edge')
            self.assertEqual(app_label('Chivalry2-Win64'),'Chivalry 2')
            self.assertIsNone(app_label('msedgewebview2'))
            self.assertIsNone(app_label('unrecognized game'))

    def test_busy_process_deltas_pid_reuse_and_counts(self):
        p=lambda n,s,c:Process(n,s,c)
        frames=iter((
            ({1:p('msedge',20,100),2:p('msedge',21,20),3:p('Chivalry2-Win64',24,150),4:p('msedge',50,99)},True),
            ({1:p('msedge',20,400),2:p('msedge',21,120),3:p('Chivalry2-Win64',24,3150),4:p('msedge',999,999),5:p('msedge',31,500)},True),
            ({1:p('msedge',20,500)},True)))
        clocks=iter((100,120,200)); walls=iter((1000,1020,1100))
        tr=Tracker(lambda:next(frames),100,lambda:next(clocks),lambda:next(walls))
        first=tr.collect(20);self.assertIsNone(first['top'])
        second=tr.collect(20)
        self.assertEqual(second['apps'],[('Chivalry 2',1),('Microsoft Edge',4)])
        self.assertEqual(second['top'],[('Chivalry 2',150.0),('Microsoft Edge',20.0)])
        self.assertEqual(second['since'],1000)
        self.assertIsNone(tr.collect(20)['top'])

    def test_scope_and_retention_delete_context_with_its_sample(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Path(folder)/'test.sqlite';prepare(f)
            with connect(f) as db:
                self.assertEqual(policy(db),(OFF,0))
                set_mode(db,ALL);before=policy(db)
                record(db,10,{'CPU °C':41});store(db,10,FIXTURE,before)
                self.assertEqual(at(db,10)['apps'][0],['Microsoft Edge',8])
                self.assertIsNone(at(db,11))
                self.assertNotIn('Microsoft Edge',db.execute('SELECT payload FROM samples').fetchone()[0])
                set_mode(db,OFF);record(db,20,{});store(db,20,FIXTURE,before)
                self.assertIsNone(at(db,20),'racing sample after an opt-out must be dropped')
                self.assertEqual(prune(db,clear=True),2)
                self.assertIsNone(at(db,10))

    def test_default_never_scans_when_collector_writes(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Path(folder)/'test.sqlite';prepare(f)
            with patch('pulsebench.Tracker') as reader:
                worker=Collector(f);worker.start()
                try:
                    until=time.monotonic()+2
                    while not worker.last_saved and time.monotonic()<until:time.sleep(.02)
                    self.assertIsNotNone(worker.last_saved)
                    reader.assert_not_called()
                finally:worker.close();worker.join(2)

    def test_capture_policy_only_temporarily_probes(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Path(folder)/'test.sqlite';prepare(f)
            with connect(f) as db, patch('pulsebench.Tracker') as mock:
                from capture_ui import init_db
                from bench_ui import create_run_schema
                init_db(db);create_run_schema(db)
                with db:set_mode(db,CAPTURES)
                mock.return_value.collect.return_value=FIXTURE
                worker=Collector(f);worker.start()
                def fresh(previous):
                    deadline=time.monotonic()+2
                    while worker.last_saved==previous and time.monotonic()<deadline:time.sleep(.02)
                    self.assertNotEqual(worker.last_saved,previous)
                    return worker.last_saved
                try:
                    first=fresh(None);mock.assert_not_called()
                    with db:db.execute("INSERT INTO captures(label,start,status) VALUES('case',?,'Recording')",(time.time()-.01,))
                    worker.sample_now();second=fresh(first)
                    self.assertEqual(at(db,second)['apps'][0],['Microsoft Edge',8])
                    with db:db.execute('UPDATE captures SET end=? WHERE end IS NULL',(time.time(),))
                    worker.sample_now();self.assertIsNone(at(db,fresh(second)))
                finally:worker.close();worker.join(2)

    def test_actual_timeline_peak_behavior_privacy_copy_and_settings(self):
        app=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            f=Path(folder)/'test.sqlite';prepare(f)
            with connect(f) as db:
                w=Window(db,testing=True,control=Path(folder))
                old=time.time()-50
                with db:
                    set_mode(db,CAPTURES)
                    for i,value in enumerate((20,95,25)):
                        stamp=old+i*20;record(db,stamp,{'CPU usage %':value})
                        if i==1:store(db,stamp,FIXTURE,policy(db))
                w.refresh(True)
                d=ProcessContext(w);self.assertIn('No process context was saved',d.body.toPlainText())
                d.high.click()
                result=d.body.toPlainText()
                self.assertIn('Microsoft Edge  ·  8 processes',result)
                self.assertIn('Chivalry 2  ·  3 processes',result)
                self.assertIn('156% of one core',result)
                self.assertEqual(w.graph.selected,old+20)
                d.close()
                settings=ProcessPolicy(w);settings.mode.setCurrentIndex(settings.mode.findData(OFF))
                settings.save.click();self.assertEqual(policy(db)[0],OFF)
                self.assertIsNotNone(at(db,old+20))
                w.close()
