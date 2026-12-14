# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile
import unittest
from pathlib import Path
from PySide6.QtWidgets import QApplication
from fanplan import FanPlan,check_curve
from gamelog import guess_start,percentile,pixel_extrema,read_log
from gamelog_ui import GameLogs
from pulsebench import Window
from telemetry import connect,prepare,record

LOG = ('v1\n0.8.1\n-----SYSTEM INFO-----\nos,cpu,gpu\nBazzite,Ryzen,Radeon\n'
       '-----FRAME METRICS-----\nfps,frametime,cpu_load,elapsed\n'
       '60,16.66,20,0\n45,23,30,100000000\n10,120,33,110000000\n'
       'bad,NaN,30,120000000\n70,14,27,1000000000\n')

class GameFan(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.p=Path(t.name)
    def file(self,text=LOG):
        f=self.p/'game_2026-12-12_08-09-10.csv';f.write_text(text);return f
    def test_real_header_shape_nanoseconds_and_hitch(self):
        p=self.file()
        rows,dropped=read_log(p)
        self.assertEqual((len(rows),dropped,rows[-1].sec),(4,1,1))
        self.assertEqual(guess_start(p).hour,8)
        self.assertEqual(percentile([x.ms for x in rows],.99),120)
        self.assertEqual(max(x[1] for x in pixel_extrema(rows,2,1,'ms').values()),120)
    def test_invalid_summary_reverse_and_duplicate_header(self):
        for s in ['value,name\n9,1\n',LOG+'60,16,20,200000000\n',LOG.replace('cpu_load','elapsed')]:
            with self.assertRaises(ValueError):read_log(self.file(s))
    def test_bad_fan_curve_cannot_be_saved(self):
        for points in [[('50','20'),('60','')],[('45','0'),('60','40')],[('70','55'),('75','54')],[('70','55'),('70','76')]]:
            with self.assertRaises(ValueError):check_curve(points)
        self.assertEqual(check_curve([('40','45'),('60','45'),('79','100')]),[(40,45),(60,45),(79,100)])
    def test_gui_log_alignment_and_fan_draft_persist_locally(self):
        app=QApplication.instance() or QApplication([])
        p=self.p/'db';prepare(p)
        with connect(p) as db:
            w=Window(db,testing=True,control=self.p)
            g=GameLogs(w);g.load(self.file())
            self.assertFalse(g.alignment.isChecked())
            self.assertFalse(g.detail.isEnabled())
            t=g.start.dateTime().toMSecsSinceEpoch()/1000
            with db:record(db,t+.25,{'GPU usage %':47})
            g.alignment.setChecked(True)
            self.assertTrue(g.detail.isEnabled())
            self.assertEqual(g.hardware,[(.25,{'GPU usage %':47})])
            self.assertIn('120.00 ms peak',g.info.text())
            g.show();app.processEvents();self.assertTrue(g.grab().width()>600);g.close()
            f=FanPlan(w);f.header.setText('FAN4_PUMP');f.sensor.setText('CPU')
            for (a,b),(t,d) in zip(f.inputs,[(40,50),(70,100)]):a.setText(str(t));b.setText(str(d))
            f.save.click();self.assertIn('No fans',f.status.text())
            f2=FanPlan(w);self.assertEqual(f2.header.text(),'FAN4_PUMP');self.assertEqual(f2.points(),[(40,50),(70,100)])
            f.close();f2.close();w.close()
