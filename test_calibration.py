# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile
import unittest
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from calibration import run_calibration,recommendation
from calibration_ui import TemperatureCalibration
from telemetry import Sensors

class SimClock:
    def __init__(self):
        self.now=0
        self.cancel=False
    def time(self):return self.now
    def is_set(self):return self.cancel
    def wait(self,seconds):
        self.now+=seconds
        return self.cancel

class Calibration(unittest.TestCase):
    def test_full_default_duration_and_poll_budget_with_virtual_clock(self):
        c=SimClock()
        actual=[]
        def sample():
            actual.append(c.now)
            return {'CPU °C':40}
        got=run_calibration(sample,c,clock=c.time)
        self.assertEqual(got.elapsed,60)
        self.assertEqual(got.polls,120)
        self.assertEqual((actual[0],actual[-1]),(0,59.5))
        self.assertEqual(got.sensors['CPU °C'].samples,120)
        self.assertIsNone(got.sensors['CPU °C'].fastest)
        self.assertIsNone(recommendation(got))

    def test_choices_and_no_auto_change_when_stopped(self):
        for length,gap,expected in [(30,.5,1),(60,2,2),(60,5,5),(300,10,10),(300,25,20)]:
            c=SimClock()
            result=run_calibration(lambda:{'CPU °C':40+int(c.now/gap)%2},c,duration=length,clock=c.time)
            self.assertEqual(result.polls,2*length)
            self.assertEqual(recommendation(result),(expected,'CPU °C',gap))
            result.stopped=True
            self.assertIsNone(recommendation(result))

    def test_skip_sparse_sensors(self):
        c=SimClock()
        result=run_calibration(lambda:{'CPU °C':c.now} if c.now<10 else {},c,clock=c.time)
        self.assertIsNone(recommendation(result))

    def test_optional_application(self):
        from unittest.mock import Mock
        c=SimClock()
        result=run_calibration(lambda:{'CPU °C':40+int(c.now/2)%2},c,clock=c.time)
        app=QApplication.instance() or QApplication([])
        save=Mock(return_value=True)
        d=TemperatureCalibration(apply_period=save)
        self.assertEqual(d.length.currentData(),60)
        d.length.setCurrentIndex(0)
        self.assertEqual(d.duration,30)
        d.auto.setChecked(False)
        d.result_queue.put(result)
        d.update_result()
        save.assert_not_called()
        d.auto.setChecked(True)
        d.result_queue.put(result)
        d.update_result()
        save.assert_called_once_with(2)
        result.stopped=True
        d.result_queue.put(result)
        d.update_result()
        save.assert_called_once()
        d.close()

    def test_counts_intervals_and_missing(self):
        c=SimClock()
        readings=iter(({'CPU °C':40,'DIMM °C':38}, {'CPU °C':41,'DIMM °C':38},
                       {'CPU °C':42}, {'CPU °C':42,'DIMM °C':39},
                       {'CPU °C':45,'DIMM °C':39,'invalid °C':float('nan')}, {'CPU °C':41}))
        got=run_calibration(lambda:next(readings),c,duration=3,interval=.5,clock=c.time)
        self.assertEqual(got.polls,6)
        self.assertAlmostEqual(got.elapsed,3)
        self.assertEqual((got.sensors['CPU °C'].samples,got.sensors['CPU °C'].changes,got.sensors['CPU °C'].peak),(6,4,45))
        self.assertAlmostEqual(got.sensors['CPU °C'].fastest,.5)
        self.assertAlmostEqual(got.sensors['CPU °C'].typical,.5)
        self.assertAlmostEqual(got.mean_poll_gap,.5)
        self.assertIsNone(got.sensors['DIMM °C'].typical)
        self.assertEqual(got.sensors['DIMM °C'].samples,4)
        self.assertEqual(got.sensors['DIMM °C'].changes,0)
        self.assertIsNone(got.sensors['DIMM °C'].fastest)
        self.assertNotIn('invalid °C',got.sensors)

    def test_no_burst_and_stop(self):
        c=SimClock()
        actual=[]
        def sample():
            actual.append(c.now)
            if len(actual)==1:c.now+=1.8
            if len(actual)==3:c.cancel=True
            return {}
        got=run_calibration(sample,c,duration=5,interval=.5,clock=c.time)
        self.assertTrue(got.stopped)
        self.assertEqual(actual,[0,1.8,2.3])
        self.assertFalse(got.sensors)

    def test_temperature_probe_shares_identity_and_reads_no_fans_or_load(self):
        from unittest.mock import patch
        import telemetry
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            hw=root/'sys/class/hwmon/hwmon0'
            hw.mkdir(parents=True)
            (hw/'name').write_text('k10temp')
            (hw/'temp1_input').write_text('41375')
            (hw/'fan1_input').write_text('1200')
            gpu=root/'sys/class/drm/card0/device'
            core=gpu/'hwmon/hwmon1'
            core.mkdir(parents=True)
            (core/'name').write_text('amdgpu')
            (core/'temp1_input').write_text('56000')
            (gpu/'power').mkdir()
            (gpu/'power/runtime_status').write_text('suspended')
            with patch('telemetry.num',wraps=telemetry.num) as read_number:
                actual=Sensors(root).temperatures()
                names=[c.args[0].name for c in read_number.call_args_list]
            self.assertEqual(names,['temp1_fault','temp1_input'])
            self.assertEqual(actual,{key:val for key,val in Sensors(root).sample().items() if key.endswith(' °C')})
            self.assertEqual(list(actual.values()),[41.375])

    def test_click_in_real_dialog_runs_to_completion_then_can_stop(self):
        app=QApplication.instance() or QApplication([])
        tick=iter(range(40,90))
        dialog=TemperatureCalibration(sample=lambda:{'CPU °C':next(tick)},duration=.16,interval=.03)
        dialog.show()
        QTest.mouseClick(dialog.start_button,Qt.LeftButton)
        for _ in range(20):
            if not dialog.check.isActive():break
            QTest.qWait(30)
        self.assertIn('Finished',dialog.state.text())
        self.assertEqual(dialog.table.rowCount(),1)
        self.assertTrue(dialog.start_button.isEnabled())
        dialog.duration=5
        QTest.mouseClick(dialog.start_button,Qt.LeftButton)
        QTest.mouseClick(dialog.stop_button,Qt.LeftButton)
        for _ in range(20):
            if not dialog.check.isActive():break
            QTest.qWait(30)
        self.assertIn('Stopped early',dialog.state.text())
        dialog.close()
