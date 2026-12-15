# SPDX-License-Identifier: GPL-3.0-or-later
import math,tempfile,time,unittest
from pathlib import Path
from statistics import mean,pstdev
from PySide6.QtWidgets import QApplication
import equations as eq
import temp_units as tu
import telemetry as tm
import findings
from fanplan import FanPlan
from pulsebench import Window
from measure_ui import Measurements


class Equations(unittest.TestCase):
    def test_stable_moments_and_pairs(self):
        s=eq.Series()
        data=[10**7+3*i for i in range(40)]
        for i,v in enumerate(data):s.push(1700000000+2*i,v,2,-i)
        self.assertAlmostEqual(s.avg,mean(data))
        self.assertAlmostEqual(s.sigma,pstdev(data))
        self.assertAlmostEqual(s.correlation,-1)
        self.assertAlmostEqual(s.trend,90)
        self.assertEqual(s.elapsed,78)
        self.assertEqual(s.area/s.elapsed,s.avg)

    def test_variable_cadence_and_missing(self):
        s=eq.Series()
        for t,x,p in [(0,1,1),(1,3,1),(5,100,1),(8,4,3),(11,6,3)]:
            s.push(t,x,p,x)
        self.assertEqual(s.elapsed,4)
        self.assertEqual(s.area,17)
        self.assertAlmostEqual(s.values('GPU W')[8],17/3600)
        self.assertIsNone(s.values('RAM %')[8])
        self.assertIsNone(s.correlation)
        self.assertEqual(s.peak_time,5)

    def test_sparse_and_flat(self):
        s=eq.Series()
        for i in range(50):s.push(i,0,1,3)
        self.assertIsNone(s.correlation)
        self.assertEqual(s.trend,0)
        self.assertEqual(s.sigma,0)

    def test_burst_boundaries(self):
        raw=[(i,90 if i in (0,16,42,196,198) else 14,50,1000) for i in range(200)]
        lines=eq.phases(raw)
        self.assertIn('43 recorded seconds',lines[1])
        self.assertIn('153 recorded seconds',lines[2])
        self.assertIn('4 recorded seconds',lines[3])
        self.assertFalse(eq.phases(raw[:20]))

    def test_old_fan_mapping(self):
        engine=eq.Analysis()
        engine.cfg={'binding':'confirmed','cpu':'x','gpu':'y'}
        engine.next_context=None
        from fan_pwm import CPU,GPU,HEAT,CASE
        sample=tm.Sample({CPU:10,GPU:20,HEAT:55,CASE:55,'x':65,'y':53})
        sample.period=1
        engine.observe(1,sample)
        self.assertEqual(engine.fans['CPU heat'],1)
        self.assertNotIn('CPU demand °C',sample)

    def test_process_data(self):
        engine=eq.Analysis()
        data={'since':8.02,'network_seconds':2,'network_protocols':[['demo','UDP',2048,1024]],'top':[['demo',34]]}
        engine.process(10,data)
        engine.process(11,dict(data,network_partial=True))
        self.assertEqual(engine.series['Traffic · demo · UDP RX KiB/s'].avg,1)
        self.assertAlmostEqual(engine.series['Traffic · demo · UDP RX KiB/s'].peak_time,10.02)
        self.assertEqual(engine.series['Traffic · demo · UDP RX KiB/s'].n,1)
        self.assertEqual(engine.series['Process · demo · CPU %'].n,2)


class DisplayUnits(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.addCleanup(setattr,tu,'fahrenheit',False)
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'local.db'
        tm.prepare(self.path)
        self.db=tm.connect(self.path)
        self.addCleanup(self.db.close)
        self.window=Window(self.db,testing=True,control=self.path.parent)
        self.addCleanup(self.window.close)

    def test_toggle_and_restart(self):
        w=self.window
        w.settings.cpu.setValue(80)
        w.settings.thresholds['GPU'].setValue(70)
        w.settings.units.setCurrentIndex(1)
        self.assertEqual(w.settings.cpu.text(),'176 °F')
        self.assertEqual(w.settings.thresholds['GPU'].text(),'158 °F')
        self.assertEqual(w.settings.thresholds['CPU'].value(),0)
        self.assertEqual(w.settings.cpu.valueFromText('176 °F'),80)
        self.assertEqual(tu.delta(5),9)
        with tm.connect(self.path) as db:
            tu.fahrenheit=False;tu.load(db)
            self.assertTrue(tu.fahrenheit)
        w.settings.units.setCurrentIndex(0)
        self.assertEqual(w.settings.cpu.text(),'80 °C')
        self.assertEqual(w.settings.thresholds['GPU'].value(),70)

    def test_worksheet(self):
        self.window.settings.units.setCurrentIndex(1)
        f=FanPlan(self.window)
        points=[(31,42),(63.125,60),(80,100)]
        f.fill(points)
        self.assertEqual(f.inputs[2][0].text(),'176')
        self.assertEqual(f.points(),points)
        f.inputs[1][0].setText('140')
        self.assertEqual(f.points()[1],(60,60))
        f.close()

    def test_table_converts_only_absolute_columns(self):
        self.window.settings.units.setCurrentIndex(1)
        with self.db:
            for i in range(45):tm.record(self.db,i,{'CPU die °C':i},1)
        a=eq.Analysis()
        findings.analyze(self.db,0,44,analysis=a)
        m=Measurements(False);m.fill(a)
        self.assertEqual(float(m.table.item(0,2).text()),32)
        self.assertEqual(float(m.table.item(0,6).text()),108)
        self.assertEqual(float(m.table.item(0,8).text()),44)
        self.assertEqual(tm.history(self.db,0,1)[0][1]['CPU die °C'],0)
        m.close()
