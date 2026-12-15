# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
import hardware_profiles as hp
from hardware_setup import Setup, compatibility
from telemetry import Sensors,prepare,connect,record
from graphics_probe import nvidia
from pulsebench import Window
from cooling_sync import discover_port,load_policy,save_policy,MANUAL,MONITOR
from fan_pwm import bindings,temperatures
import test_hardware_detection as fixtures


class Portable(unittest.TestCase):
    write=fixtures.HardwareDetection.write
    link=fixtures.HardwareDetection.link
    gpu=fixtures.HardwareDetection.gpu
    chip=fixtures.HardwareDetection.chip

    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        path=self.root/'db'
        prepare(path)
        self.db=connect(path)
        self.addCleanup(self.db.close)

    def test_nvidia_multiple_cards_and_missing_fields(self):
        out={}
        nvidia('00000000:05:00.0, 45, 63, 1024, 4096, 2000, 4000, 121.1, [N/A]\n'
               '00000000:04:00.0, 95, N/A, 0, 0, NaN, 30, -1, 33',
               {'0000:04:00.0':'GPU A','0000:05:00.0':'GPU B'},out)
        self.assertEqual(out['GPU B VRAM used %'],25)
        self.assertEqual(out['GPU A usage %'],95)
        self.assertNotIn('GPU B fan speed %',out)
        self.assertNotIn('GPU A core MHz',out)
        self.assertNotIn('GPU A core °C',out)

    def test_intel_and_suspended(self):
        base=self.gpu(0,'0000:09:00.0','0x8086','0x1234','xe')
        self.write(base+'/tile0/gt0/freq0/cur_freq',876)
        self.assertIn(876,Sensors(self.root).sample().values())
        self.write(base+'/power/runtime_status','suspended')
        self.assertNotIn(876,Sensors(self.root).sample().values())

    def test_role_mapping_and_pwm_only(self):
        hw='sys/class/hwmon/hwmon7/'
        self.write(hw+'name','otherchip')
        for n in range(1,7):self.write(hw+f'pwm{n}',255)
        sensor=Sensors(self.root)
        sensor.sample()
        sensor.mapping={'roles':dict(zip(sensor.channels,(*hp.ROLES[1:],'Case')))}
        out=sensor.sample()
        for role in hp.ROLES[1:]:
            self.assertEqual(out[role+' fan PWM %'],100)
        self.assertEqual(out['Case fan 2 PWM %'],100)

    def test_learning_scoped_to_matching_hardware_and_roles(self):
        db=self.db
        with patch('hardware_profiles.time.time',side_effect=[1,3,5,7]):
            hp.activate(db,'a')
            save_policy(db,MANUAL)
            hp.save(db,'a',{'roles':{'one':'Case'}})
            hp.activate(db,'b')
            self.assertEqual(load_policy(db),MONITOR)
            hp.activate(db,'a')
        for ts in range(1,10):record(db,ts,{'test':1})
        self.assertEqual([ts for ts,_ in hp.learning_history(db,0,10)],[3,4,7,8,9])
        with self.assertRaises(ValueError):hp.check_trial(db,4,8)
        hp.check_trial(db,7,8)
        self.assertEqual(hp.load(db,'a')['roles'],{'one':'Case'})

    def window(self):
        w=Window(self.db,testing=True,control=self.root)
        def dispose():
            from PySide6.QtCore import QCoreApplication,QEvent
            w.timer.stop();w.close();w.deleteLater()
            QCoreApplication.sendPostedEvents(w,QEvent.DeferredDelete)
        self.addCleanup(dispose)
        return w

    def test_wizard_shows_auto_start_separately_from_live_duty(self):
        w=self.window()
        hw='sys/class/hwmon/hwmon1/'
        for field,value in dict(name='it8696',fan1_input=1320,fan1_label='CPU',pwm1=66,pwm1_enable=2,
                                pwm1_auto_start=66).items():
            self.write(hw+field,value)
        sensor=Sensors(self.root)
        report=compatibility(sensor,sensor.sample(),[])
        self.assertIn('No readable PWM duty',report)
        self.assertIn('Live PWM is unavailable',report)
        self.write(hw+'pwm2',0)
        self.write(hw+'pwm2_enable',1)
        self.write(hw+'fan3_input',0)
        with patch('hardware_setup.Sensors',return_value=sensor),patch('hardware_setup.hardware_report',return_value='Hardware'):
            d=Setup(w)
            self.assertEqual(float(d.table.item(0,1).text()),1320)
            auto=d.table.item(0,2)
            self.assertEqual(auto.text(),'Auto · start 25.9%')
            self.assertIn('relay',auto.toolTip())
            self.assertIn('fixed',auto.toolTip())
            self.assertEqual(d.table.item(1,2).text(),'0.0%')
            self.assertEqual(float(d.table.item(2,1).text()),0)
            self.assertEqual(d.table.item(2,2).text(),'—')

    def test_wizard_and_dashboard(self):
        w=self.window()
        hw='sys/class/hwmon/hwmon1/'
        self.write(hw+'name','generic')
        self.write(hw+'fan2_input',850)
        with patch('hardware_setup.Sensors',return_value=Sensors(self.root)),patch('hardware_setup.hardware_report',return_value='Hardware'):
            d=Setup(w)
            d.show()
            d.next()
            self.app.processEvents()
            d.next()
            next(iter(d.boxes.values())).setCurrentText('Pump')
            d.next()
            with patch('setup_actions.confirm',return_value=True):d.accept()
            self.assertIn('Pump',hp.load(self.db,d.key)['roles'].values())
        w.dashboard.adapt()
        self.assertTrue(w.dashboard.auto)

    def test_no_hardware(self):
        s=Sensors(self.root)
        report=compatibility(s,s.sample(),[])
        self.assertIn('No RPM',report)
        self.assertIn('No readable PWM',report)

    def test_discovery_without_specific_device_ids(self):
        path=self.write('config.toml','[settings]\nport=12345')
        with patch('fan_pwm.config_paths',return_value=(path,)):
            self.assertEqual(discover_port(),12345)
        sensors=[dict(id=k,cs_type='File',file_path='/run/pulsebench-duty/'+k) for k in ('cpu','gpu')]
        sensors.append(dict(id='thermal',cs_type='Mix',mix_function='Max',
            sources=[dict(temp_source=dict(device_uid=x,temp_name='temp3')) for x in ('x','y')]))
        profiles=[dict(uid=k,p_type='Graph',temp_source=dict(device_uid='virtual',temp_name=k),
            speed_profile=[[0,40],[40,40],[60,60],[80,80],[100,100]]) for k in ('cpu','gpu','thermal')]
        profiles.append(dict(uid='case',p_type='Mix',mix_function_type='Max',member_profile_uids=['cpu','gpu','thermal']))
        cfg={'profiles':profiles,'custom_sensors':sensors,'device-settings':{'boardX':{'fan9':{'profile_uid':'case'}}}}
        self.assertEqual(list(bindings(cfg))[0][1],'fan9')
        profiles[-1]['mix_function_type']='Min'
        self.assertFalse(list(bindings(cfg)))
        self.assertEqual(temperatures({'GPU A °C':40,'GPU B °C':45}),(None,None))
