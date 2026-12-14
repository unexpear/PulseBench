# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from pulsebench import Window
from telemetry import prepare,connect,record
from tempstats import read_summary,summarize
from tempstats_ui import TemperatureSummary

class TempStats(unittest.TestCase):
    def test_correct_average_and_peak_only_inside_capture(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'data with spaces';prepare(p)
            with connect(p) as db:
                for when,values in [(99,{'CPU °C':99}),(100,{'CPU °C':40,'GPU junction °C':60,'RAM used %':90}),
                    (101,{'GPU junction °C':90}),(120,{'CPU °C':50,'GPU junction °C':90}),
                    (140,{'CPU °C':60}),(141,{'CPU °C':99})]:record(db,when,values)
                db.commit()
            r=read_summary(p,100,140)
            cpu=r['CPU °C'];gpu=r['GPU junction °C']
            self.assertEqual((cpu.average,cpu.peak,cpu.count,cpu.peak_at),(50,60,3,140))
            self.assertEqual((gpu.average,gpu.peak,gpu.count,gpu.peak_at),(80,90,3,101))
            self.assertEqual(read_summary(p,200,203),{})

    def test_invalid_samples_and_other_units_are_not_counted(self):
        r=summarize([(1,{'CPU °C':float('nan'),'GPU junction °C':'66','SSD °C':0}),
                     (2,{'CPU °C':True,'SSD °C':12,'Case RPM':1200}),
                     (3,{'CPU °C':float('inf'),'GPU °C':-80})])
        self.assertEqual(set(r),{'SSD °C','GPU °C'})
        self.assertEqual(r['SSD °C'].average,6)

    def test_capture_and_benchmark_pass_the_right_windows_and_dialog_loads(self):
        app=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'db';prepare(p)
            with connect(p) as db:
                now=time.time()
                record(db,now-1,{'CPU °C':91})
                record(db,now+1,{'CPU °C':40,'GPU junction °C':69})
                record(db,now+3,{'CPU °C':64})
                db.commit()
                w=Window(db,testing=True,control=Path(t))
                db.execute("INSERT INTO captures(label,start,end,status) VALUES('game',?,?,'Complete')",(now,now+3))
                db.execute("INSERT INTO benchmark_runs(profile,started,ended,status,summary,log) VALUES('smallpt',?,?,'Complete','score','')",(now,now+2))
                db.commit()
                w.capture.refresh();w.bench.refresh_runs()
                seen=[]
                def grab(dialog):
                    seen.append((dialog.begin,dialog.end));dialog.accept();return 0
                with patch.object(TemperatureSummary,'exec',new=grab):
                    w.capture.temps.click(); w.bench.temps.click()
                self.assertEqual(seen,[(now,now+3),(now,now+2)])
                d=TemperatureSummary(w,db,now,now+3);d.show()
                deadline=time.monotonic()+4
                while d.table.rowCount()<2 and time.monotonic()<deadline:
                    app.processEvents();time.sleep(.01)
                self.assertEqual(d.table.rowCount(),2,d.status.text())
                self.assertEqual(d.table.item(0,1).text(),'52.00 °C')
                self.assertEqual(d.table.item(0,2).text(),'64.00 °C')
                self.assertEqual(d.table.item(1,4).text(),'1')
                d.accept();w.close()
