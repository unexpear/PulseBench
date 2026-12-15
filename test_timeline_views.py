# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile,time,unittest
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QDialog
from timeline_views import SeriesDialog,default_series,default_fans,load_view,scales
from telemetry import connect,prepare,record
from pulsebench import CUSTOM,Window
from theme import apply

CPU='CPU temperature °C'; FAN='Case group RPM'; GPU='GPU junction °C'
class ChartViews(unittest.TestCase):
    def test_one_scale_per_unit_and_no_scale_for_missing_line(self):
        rows=[(1,{CPU:40,FAN:850,GPU:70,'CPU usage %':32}),(2,{CPU:55,FAN:1380,GPU:68})]
        r=scales([CPU,FAN,GPU,'CPU usage %','Disk W'],rows,40)
        self.assertEqual(set(r),{'°C','RPM','%'})
        self.assertEqual(r['%'],(0,100))
        self.assertGreater(r['RPM'][1],1380)
        self.assertGreater(r['°C'][1],70)

    def test_dense_presets_have_a_manageable_default(self):
        all_fans={f'Fan {i} RPM' for i in range(1,14)}
        self.assertEqual(default_fans(all_fans),['Fan 1 RPM','Fan 2 RPM','Fan 3 RPM'])
        self.assertEqual(len(default_series(3,all_fans)),5)
        self.assertEqual(default_series(0,{CPU,FAN}),[CPU])

    def test_mapped_cpu_demand_hidden_only_when_redundant(self):
        demand='CPU demand °C'
        tctl='CPU temp1 (Tctl) °C'
        ccd='CPU temp3 (Tccd1) °C'
        sample={demand:50,tctl:50,ccd:50}
        keys=set(sample)
        self.assertEqual(default_series(0,keys,[(1,sample),(2,{tctl:61,ccd:58})]),[tctl,ccd])
        self.assertEqual(set(default_series(0,keys,[(1,sample),(2,{demand:63,tctl:61,ccd:58})])),keys)
        self.assertEqual(default_series(0,{demand}),[demand])
        self.assertIn(demand,sample)
        self.assertIn(demand,keys)

    def test_picker_filter_does_not_drop_checked_items(self):
        app=QApplication.instance() or QApplication([])
        dialog=SeriesDialog(None,{CPU,FAN,GPU},[CPU],False,{CPU,GPU})
        dialog.search.setText('group')
        choices=[dialog.items.item(i) for i in range(dialog.items.count())]
        only=next(i for i in choices if not i.isHidden());self.assertEqual(only.data(Qt.UserRole),FAN)
        self.assertIn('No reading in this window',only.text())
        only.setCheckState(Qt.Checked)
        self.assertEqual(set(dialog.selection()),{CPU,FAN})
        dialog.clear();self.assertEqual(dialog.selection(),[])
        dialog.close()

    def test_custom_overlay_keyboard_and_preset_reset_at_compact_size(self):
        app=QApplication.instance() or QApplication([]);apply(app)
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'data.sqlite';prepare(path)
            with connect(path) as db:
                now=time.time()-10
                with db:
                    for i in range(10):
                        record(db,now-20*(10-i),{CPU:40+i,FAN:900+20*i,**{f'Fan {j} RPM':890+j for j in range(12)}})
                w=Window(db,testing=True,control=Path(d));w.resize(650,620);w.show();app.processEvents()
                self.assertEqual(w.graph.series,[CPU]);self.assertTrue(w.fans.isVisible())
                self.assertLessEqual(len(w.fans.series),3)
                self.assertLess(w.graph.geometry().bottom(),w.fan_caption.geometry().top())
                w.apply_sensor_view([CPU,FAN],True);app.processEvents()
                self.assertEqual(w.group,CUSTOM)
                self.assertEqual(w.graph.series,[CPU,FAN]);self.assertFalse(w.fans.isVisible())
                self.assertEqual(list(w.graph.unit_scales),['°C','RPM'])
                self.assertIn('Independent scales',w.legend.toPlainText())
                self.assertEqual(load_view(db),([CPU,FAN],True))
                QTest.keyClick(w.graph,Qt.Key_End);last=w.graph.selected
                QTest.keyClick(w.graph,Qt.Key_Left)
                self.assertAlmostEqual(last-w.graph.selected,20)
                self.assertIn('48',w.details.toPlainText())
                self.assertFalse(w.grab().isNull())
                w.pick.setCurrentIndex(0);app.processEvents()
                self.assertEqual(w.graph.series,[CPU]);self.assertTrue(w.fans.isVisible())
                w.pick.setCurrentIndex(CUSTOM);self.assertEqual(w.graph.series,[CPU,FAN]);w.close()

class CheckboxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def test_presets_and_custom(self):
        from pulsebench import GROUPS
        from capture_ui import csv_capture
        import csv
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'db'
            prepare(p)
            now=time.time()-2
            sample={'RAM used %':22,'CPU usage %':30,'GPU [card0] VRAM used %':20,
                    'nvme0n1 busy %':10,'CPU policy mean MHz':3100,'Battery [BAT0] charge %':90,
                    'Ethernet [eth0] RX MiB/s':1,'fan RPM':1200}
            db=connect(p)
            with db:record(db,now,sample)
            w=Window(db,testing=True)
            def item(key):
                return next(w.lines.item(i) for i in range(w.lines.count()) if w.lines.item(i).data(Qt.UserRole)==key)
            for i,name in enumerate(GROUPS):
                w.pick.setCurrentIndex(i)
                self.assertEqual(w.group,i)
                self.assertIsInstance(default_series(i,set(sample)),list)
            w.pick.setCurrentText('System usage')
            self.assertEqual(len(w.graph.series),4)
            item('RAM used %').setCheckState(Qt.Unchecked)
            self.assertNotIn('RAM used %',w.graph.series)
            out=Path(d)/'export.csv'
            csv_capture(db,(1,'check',now-1,None,now+1,'Complete'),out)
            with out.open() as f:self.assertEqual(next(csv.DictReader(f))['RAM used %'],'22')
            w.pick.setCurrentText('RAM usage')
            self.assertIn('RAM used %',w.graph.series)
            w.pick.setCurrentIndex(CUSTOM)
            item('fan RPM').setCheckState(Qt.Checked)
            item('RAM used %').setCheckState(Qt.Checked)
            self.assertEqual(set(w.graph.series),{'fan RPM','RAM used %'})
            w.close();w.timer.stop();db.close()
            db=connect(p)
            w=Window(db,testing=True)
            self.assertEqual(set(w.graph.series),{'fan RPM','RAM used %'})
            w.pick.setCurrentText('System usage')
            self.assertNotIn('RAM used %',w.graph.series)
            w.restore_lines.click()
            self.assertIn('RAM used %',w.graph.series)
            w.close();w.timer.stop();db.close()
