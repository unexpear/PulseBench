# SPDX-License-Identifier: GPL-3.0-or-later
import os,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from pulsebench import Window
from telemetry import Sensors,prepare,connect,record,Sample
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

    def test_gaps(self):
        item=Sample(point(60,10,60,40));item.period=1
        self.assertEqual(pwm.bands([(1,item),(2,item),(5,item)]),[[1,2,'CPU PWM'],[5,5,'CPU PWM']])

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
                w.close()
