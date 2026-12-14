# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
import graph_axes as ga
import telemetry as tm
import temp_units as tu
from pulsebench import Window
from hardware_setup import Setup
from hardware_profiles import current,load
from cooling_sync import load_policy,MONITOR
from process_context import policy,OFF,NETWORK
from session_ui import Graphs
from session_report import LABELS,export

class Axes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root=Path(folder.name)
        tm.prepare(root/'db')
        self.db=tm.connect(root/'db')
        self.addCleanup(self.db.close)
        self.w=Window(self.db,testing=True,control=root,data_base=root)
        self.w.timer.stop()
        self.addCleanup(self.w.close)

    def test_quick(self):
        wizard=Setup(self.w)
        self.assertEqual(policy(self.db)[0],OFF)
        wizard.quick_interval.setChecked(True)
        wizard.quick_network.setChecked(True)
        with patch('setup_actions.confirm',return_value=True):wizard.quick.click()
        self.assertEqual(tm.recording_period(self.db),1)
        self.assertEqual(policy(self.db)[0],NETWORK)
        self.assertEqual(load_policy(self.db),MONITOR)
        self.assertEqual(load(self.db,current(self.db)[0]),{'roles':{}})
        again=Setup(self.w)
        self.assertFalse(again.quick_network.isEnabled())
        self.assertEqual(again.old,{'roles':{}})

    def test_editor(self):
        e=ga.Editor(None,None,[(0,'FPS',(0,300))],{},(0,10,50))
        auto,a,b=e.fields[0]
        auto.setChecked(False);a.setValue(310)
        e.accept();self.assertFalse(e.result())
        a.setValue(100);e.begin.setValue(11)
        e.accept();self.assertFalse(e.result())
        e.end.setValue(21);e.accept();self.assertEqual(e.bounds,{0:(100,300)})
        with patch.object(tu,'fahrenheit',True):
            self.assertEqual(ga.convert('°C',(32,122),True),(0,50))

    def test_session(self):
        q=Graphs(self.db)
        d=dict(start=42,events=[],rows=[[100]*len(LABELS)]*100,title='test',notes=['one','two'])
        q.load([d,d])
        def apply(editor):
            auto,x,y=editor.fields[0]
            auto.setChecked(False);x.setValue(5);y.setValue(30)
            editor.begin.setValue(12);editor.end.setValue(42)
            editor.accept()
            return editor.result()
        with patch.object(ga.Editor,'exec',apply):q.axes()
        self.assertEqual((q.lo,q.hi),(12,42))
        self.assertEqual(q.limits[0],(5,30))
        self.assertIn('"windowRange":[12,42]',export(q.reports,q.keys,q.limits,(q.lo,q.hi)))
        q.full()
        self.assertEqual(q.limits,{})
        self.assertEqual(q.hi,99)

    def test_readiness(self):
        from guided import readiness
        with patch('guided.steam.installed',side_effect=OSError):
            self.assertIn('no stored evidence',readiness(self.w))

    def test_dashboard(self):
        d=self.w.dashboard
        d.limits={'CPU usage %':(20,40)}
        d.select_seconds(111);d.store(d.pages.currentText())
        d.load()
        self.assertEqual(d.span.currentData(),111)
        self.assertEqual(d.limits['CPU usage %'],[20,40])
