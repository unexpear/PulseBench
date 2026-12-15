# SPDX-License-Identifier: GPL-3.0-or-later
import os,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from pulsebench import Window
from telemetry import Sensors,prepare,connect,record,Sample,HWM
from timeline_views import PWM_GROUP,default_series
import fan_pwm as pwm

T='CPU k10temp [0000:00:18.3] temp1 (Tctl) °C'
G='GPU [0000:03:00.0] AMD 1002:7550 amdgpu [0000:03:00.0] temp1 (edge) °C'

def point(cpu,gpu,case,thermal,a=61,b=51):
    return {pwm.CPU:cpu,pwm.GPU:gpu,pwm.CASE:case,pwm.HEAT:thermal,T:a,G:b}

class Duty(unittest.TestCase):
    def test_sources(self):
        for row,expected in [(point(70,20,70,50),'CPU PWM'),(point(20,80,80,50),'GPU PWM'),
            (point(25,0,40,40,49,47),'Minimum'),(point(25,0,52,51.5),'CPU heat'),
            (point(25,0,65,65,50,70),'GPU heat'),(point(67,66,67,50),'Tie'),
            (point(30,75,48,45),'Unclear'),({pwm.CASE:44},'Unclear'),({},None)]:
            self.assertEqual(pwm.reason(row),expected)
        self.assertEqual(pwm.heat_duty([[30,40],[50,40],[60,50],[80,100]],55),45)
        self.assertEqual(pwm.heat_duty([[30,40],[80,100]],95),100)

    def test_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            hw=root/'sys/class/hwmon/hwmon3'
            hw.mkdir(parents=True)
            for k,v in [('name','test'),('fan1_input',0),('pwm1',0),('fan2_input',700),('pwm2',255),
                        ('fan3_input',400),('pwm3',256),('fan4_input',500)]:
                (hw/k).write_text(str(v))
            data=Sensors(root).sample()
            self.assertEqual(sorted(v for k,v in data.items() if k.endswith(' PWM %')),[0,100])
            self.assertEqual(Sensors(root).temperatures(),{})

    def test_freshness(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,XDG_RUNTIME_DIR=tmp),patch('fan_pwm.Path.home',return_value=Path(tmp)):
            path=Path(tmp)/'.local/state/coolercontrol-monitor/config.toml'
            path.parent.mkdir(parents=True);path.touch()
            inputs=Path(tmp)/'pulsebench-duty';inputs.mkdir()
            for name,value in [('cpu',30000),('gpu',0)]:(inputs/name).write_text(str(value))
            r={pwm.CPU:30,pwm.GPU:0,pwm.CASE:52,T:56,G:50}
            with patch('fan_pwm.read_profile',return_value=[[50,40],[60,60]]):
                pwm.add_demand(r)
                self.assertEqual(r.pop(pwm.HEAT),52)
                os.utime(inputs/'cpu',(10,10))
                pwm.add_demand(r)
                self.assertNotIn(pwm.HEAT,r)

    def test_auto_firmware_and_full_speed_mix(self):
        # Use isolated sysfs, config and relay files. No writes to real devices.
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,XDG_RUNTIME_DIR=tmp):
            root=Path(tmp)
            board=root/'board'
            board.mkdir()
            for name,value in dict(pwm1=66,pwm1_auto_start=66,pwm1_enable=2,fan1_input=1550,
                                   pwm6=255,pwm6_enable=0,fan6_input=1900).items():
                (board/name).write_text(str(value))
            chip='it8696_abcd'
            nodes=[HWM(board,board,chip,'board')]
            folder=root/'pulsebench-duty'
            folder.mkdir()
            (folder/'cpu').write_text('25882')
            (folder/'gpu').write_text('0')
            path=root/'config.toml'
            path.touch()
            s=Sensors()
            s.mapping={'roles':{chip+' [board] fan1':'CPU',chip+' [board] fan6':'Case'},
                       'binding':'selected','cpu':T,'gpu':G}
            def read(cpu=87.6,gpu=37,duty=0):
                row={T:cpu,G:gpu,pwm.GPU:duty}
                s.hardware(row)
                return row
            mix=('selected','fan6',[[50,40],[80,100]],'board',[])
            with patch('telemetry.hwmon_sources',return_value=nodes),patch('telemetry.gpu_devices',return_value=[]), \
                 patch('graphics_probe.additional'),patch('fan_pwm.config_paths',return_value=(path,)), \
                 patch('fan_pwm.bindings',return_value=[mix]):
                row=read()
                self.assertNotIn(pwm.CPU,row)
                self.assertEqual(row[pwm.CPU_START],25.882)
                self.assertEqual(row[chip+' [board] fan1 RPM'],1550)
                self.assertEqual(row[pwm.HEAT],100)
                self.assertEqual(pwm.reason(row),'CPU heat')
                self.assertIn('override',pwm.detail(row))
                self.assertEqual(pwm.reason(read(51,83)),'GPU heat')
                self.assertNotIn(pwm.HEAT,read(79.5))
                self.assertNotIn(pwm.HEAT,read(40))
                (folder/'gpu').write_text('100000')
                self.assertEqual(pwm.reason(read(40,40,100)),'GPU PWM')
                self.assertEqual(pwm.reason(read(82,40,100)),'Tie')
                self.assertNotIn(pwm.HEAT,read())
                (folder/'gpu').write_text('0')
                os.utime(folder/'gpu',(5,5))
                self.assertNotIn(pwm.HEAT,read())
                (folder/'gpu').write_text('0')
                s.mapping['binding']='different'
                self.assertNotIn(pwm.HEAT,read())
                s.mapping['binding']='selected'
                self.assertIsNone(pwm.read_profile(path,0,0,'selected','fan5'))
                (board/'pwm6').write_text('102')
                self.assertNotIn(pwm.HEAT,read(40))
                (board/'pwm6_enable').write_text('1')
                self.assertEqual(pwm.reason(read(40)),'Minimum')
                (board/'pwm1_enable').write_text('1')
                row=read(40)
                self.assertEqual(row[pwm.CPU],25.882)
                self.assertNotIn(pwm.CPU_START,row)
                (board/'pwm1_enable').write_text('2')
                (board/'pwm1_auto_start').write_text('64')
                self.assertNotIn(pwm.HEAT,read())

    def test_unrelated_controller_mode_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            board=Path(tmp)
            (board/'pwm6').write_text('255')
            (board/'pwm6_enable').write_text('0')
            s=Sensors()
            s.mapping={'roles':{'other [board] fan6':'Case'}}
            with patch('telemetry.hwmon_sources',return_value=[HWM(board,board,'other','board')]), \
                 patch('telemetry.gpu_devices',return_value=[]),patch('graphics_probe.additional'), \
                 patch('fan_pwm.add_demand') as demand:
                row={}
                s.hardware(row)
                self.assertEqual(row[pwm.CASE],100)
                demand.assert_not_called()

    def test_verified_start_is_a_relay_input_only(self):
        row=Sample({pwm.CPU_START:60,pwm.GPU:30,pwm.HEAT:40,pwm.CASE:60})
        row.period=1
        self.assertEqual(pwm.reason(row),'CPU start')
        self.assertNotIn(pwm.CPU_START,default_series(PWM_GROUP,set(row)))
        self.assertIn('live PWM unavailable',pwm.detail(row))
        checks=pwm.DutyCheck()
        checks.observe(0,row,True)
        self.assertEqual(checks.samples,1)
        self.assertFalse(checks.report())
        del row[pwm.HEAT]
        self.assertEqual(pwm.reason(row),'Unclear')

    def test_gaps(self):
        item=Sample(point(60,10,60,40));item.period=1
        self.assertEqual(pwm.bands([(1,item),(2,item),(5,item)]),[[1,2,'CPU PWM'],[5,5,'CPU PWM']])

    def test_older_it8696_duty_is_unverified(self):
        old=point(70,20,70,50)
        old['it8696_abcd [motherboard] fan1 RPM']=1450
        original=old.copy()
        self.assertTrue(pwm.unverified_cpu(old))
        self.assertIn('unverified',pwm.detail(old))
        self.assertEqual(pwm.reason(old),'Unclear')
        self.assertEqual(old,original)
        # A completely different board may legitimately report the same duty.
        other=point(25.882,0,40,40)
        other['other [motherboard] fan1 RPM']=1350
        self.assertFalse(pwm.unverified_cpu(other))
        old['it8696_abcd [motherboard] fan2 auto start %']=30
        self.assertFalse(pwm.unverified_cpu(old))
        self.assertEqual(pwm.reason(old),'CPU PWM')

    def test_older_it8696_chart_annotation(self):
        app=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'db';prepare(path)
            with connect(path) as db:
                old=point(25.882,0,40,40)
                old['it8696_abcd [board] fan1 RPM']=1350
                ts=time.time()-2
                with db:record(db,ts,old,1)
                w=Window(db,testing=True,control=Path(tmp))
                w.pick.setCurrentIndex(PWM_GROUP)
                w.show();app.processEvents()
                self.assertIn('unverified',w.legend.toPlainText())
                self.assertIn('unverified',w.details.toPlainText())
                self.assertIn(pwm.CPU,w.graph.series)
                w.close();w.timer.stop()

    def test_graph(self):
        app=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'db';prepare(path)
            with connect(path) as db:
                w=Window(db,testing=True,control=Path(tmp))
                now=time.time()-5
                with db:
                    for i in range(90):
                        record(db,now-89+i,point(70,20,70,50) if i<45 else point(30,80,80,50),1)
                w.pick.setCurrentIndex(PWM_GROUP);w.show();app.processEvents()
                self.assertEqual(w.graph.series,list(pwm.KEYS))
                self.assertEqual(w.graph.unit_scales,{'%':(0,100)})
                self.assertIn('GPU PWM',w.details.toPlainText())
                self.assertEqual(len(w.graph.pwm_bands),2)
                self.assertFalse(w.grab().isNull())
                row={pwm.CPU_START:25.882,pwm.GPU:0,pwm.HEAT:100,pwm.CASE:100,T:85,G:40,
                     'CPU fan RPM':1700,'Case fan RPM':1900}
                with db:record(db,now+1,row,1)
                w.refresh(True)
                self.assertEqual(set(w.fans.series),{'CPU fan RPM','Case fan RPM'})
                self.assertIn('CPU duty unavailable',w.fan_caption.text())
                self.assertNotEqual(w.graph.series_color(0),w.fans.series_color(0))
                self.assertIn('CPU heat',w.details.toPlainText())
                self.assertIn('1700',w.details.toPlainText())
                self.assertNotIn('1700.0%',w.details.toPlainText())
                self.assertNotIn('1900.0%',w.legend.toPlainText())
                w.pick.setCurrentIndex(0)
                self.assertEqual(w.details.height(),48)
                w.close()
