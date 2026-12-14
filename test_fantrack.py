# SPDX-License-Identifier: GPL-3.0-or-later
import csv,json,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication,QMessageBox
from faninspect import inventory,report
from fanplan import FanPlan
from capture_ui import csv_capture
from bench_ui import write_csv
from pulsebench import Window
from telemetry import Sensors,connect,prepare,record

class FanTrack(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        self.root=Path(t.name)

    def write(self,name,value):
        p=self.root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(value)

    def test_linux_inventory_paths_and_missing_fault_rpm_are_not_pwm_matches(self):
        self.write('sys/class/dmi/id/board_name','B850 Sample')
        chip='sys/devices/platform/it87.1234/hwmon/hwmon8/'
        for name,v in {'name':'it87952','fan4_input':'1134','fan4_fault':'1','fan2_input':'923',
                       'fan2_label':'Case hint','pwm1':'83'}.items(): self.write(chip+name,v)
        driver=self.root/'sys/bus/platform/drivers/it87';driver.mkdir(parents=True)
        (self.root/'sys/devices/platform/it87.1234/driver').symlink_to(driver)
        dirs=self.root/'sys/class/hwmon';dirs.mkdir(parents=True)
        (dirs/'hwmon8').symlink_to(self.root/chip)
        data=inventory(self.root)
        self.assertEqual(data['board']['board_name'],'B850 Sample')
        d=data['devices'][0];self.assertEqual(d['driver'],'it87')
        self.assertEqual(d['pwm'],['pwm1'])
        self.assertEqual(d['channels'][0]['rpm'],923)
        self.assertTrue(d['channels'][1]['fault'])
        self.assertIsNone(d['channels'][1]['rpm'])
        self.assertIn('Control not verified',report(data))
        out=Sensors(self.root).sample()
        self.assertFalse(any(' fan4' in key for key in out))
        self.assertEqual(next(v for key,v in out.items() if key.endswith('fan2 (Case hint) RPM')),923)

    def test_explicit_tag_copies_identity_and_points_to_capture_and_benchmark(self):
        app=QApplication.instance() or QApplication([])
        p=self.root/'data';prepare(p)
        with connect(p) as db:
            w=Window(db,testing=True,control=self.root)
            f=FanPlan(w);f.header.setText('FAN4_PUMP');f.sensor.setText('CPU')
            for (a,b),(t,d) in zip(f.inputs,[(40,50),(75,100)]):a.setText(str(t));b.setText(str(d))
            f.save.click()
            w.capture.fan_tag.setChecked(True);w.bench.fan_tag.setChecked(True)
            with patch.object(QMessageBox,'question',return_value=QMessageBox.Cancel):
                w.capture.start('cancelled');self.assertIsNone(w.capture.active)
            with patch.object(QMessageBox,'question',return_value=QMessageBox.Yes),patch('bench_ui.run',return_value=('Complete','fixture','',time.time())):
                w.capture.start('tagged');record(db,time.time(),{'GPU usage %':54});db.commit()
                w.capture.stop(); w.bench.start()
                until=time.monotonic()+2
                while w.bench.busy() and time.monotonic()<until:app.processEvents();time.sleep(.005)
            self.assertFalse(w.capture.fan_tag.isChecked())
            self.assertFalse(w.bench.fan_tag.isChecked())
            self.assertEqual(w.bench.row()[4],'Complete')
            f.header.setText('Another header');f.save.click()
            self.assertIn('FAN4_PUMP',w.capture.detail.text())
            self.assertIn('FAN4_PUMP',w.bench.result.text())
            record(db,w.bench.row()[2]+.01,{'GPU usage %':52});db.commit()
            for name,func,row in [('capture',csv_capture,w.capture.selected()),('bench',write_csv,w.bench.row())]:
                o=self.root/(name+'.csv');self.assertGreaterEqual(func(db,row,o),1)
                with o.open() as inp: self.assertIn('FAN4_PUMP',next(csv.DictReader(inp))['Fan curve (user-reported)'])
            meta=json.loads(db.execute('SELECT context FROM benchmark_runs').fetchone()[0])
            self.assertEqual(meta['fan_curve_snapshot']['points'],[[40,50],[75,100]])
            self.assertEqual(meta['fan_curve_snapshot']['source'],'user_confirmed_external')
            w.capture.start('untagged');w.capture.stop()
            self.assertEqual(db.execute('SELECT cooling FROM captures WHERE label="untagged"').fetchone(),('null',))
            f.close();w.close()

class BoardRPM(unittest.TestCase):
    def test_siv_headers_and_active_fan_defaults(self):
        from timeline_views import default_fans,short_label
        from faninspect import header_name
        keys=['it8696_a0060507 [it87.2624/eaf1c3ba69c6] fan%d RPM'%i for i in range(1,7)]
        rows=[(1,dict(zip(keys,[1318,0,0,0,0,1541]))),(2,{keys[-1]:0})]
        self.assertEqual(default_fans(keys,rows)[:2],[keys[0],keys[5]])
        self.assertEqual(short_label(keys[0]),'CPU_FAN RPM')
        self.assertEqual(short_label(keys[3]),'SYS_FAN3 RPM')
        self.assertEqual(short_label(keys[5]),'SYS_FAN4_PUMP RPM')
        self.assertFalse(header_name('it8696','fan6'))
