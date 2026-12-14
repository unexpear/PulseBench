# SPDX-License-Identifier: GPL-3.0-or-later
"""Controller tests always use a simulated transport. Never contact a live daemon."""
import json,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch,Mock
from PySide6.QtWidgets import QApplication,QMessageBox
from PySide6.QtTest import QTest
from pulsebench import Window
from cooling_sync import (MANUAL,MONITOR,load_policy,list_hwmon,assign_profile,validate_assignment,
                          graph_profiles,describe,local_read)
from cooling_sync_ui import CoolingSettings
from cooling_ui import paired
from faninspect import classify
from fanplan import FanPlan,get_draft
from telemetry import connect,prepare,record
from fanadvice import trial,analyze,check_pair
import test_fanadvice as fixtures

GRAPH={'name':'Evening','uid':'g1','p_type':'Graph','speed_profile':[[32.5,45],[43,55],[51,60],[60,75],[75,88],[83,100]],
       'temp_source':{'device_uid':'cpu1','temp_name':'Package'},'function_uid':'1'}
CHANNEL={'label':'Case fan 1','speed_options':{'fixed_enabled':True,'min_duty':25,'max_duty':100}}
DEVICE={'uid':'fanDevice','type':'Hwmon','name':'Board','info':{'channels':{'fan1':CHANNEL}}}
TOKEN='cc_'+'a'*32

def controller(path,token=''):
    return {'/devices':{'devices':[DEVICE]},'/handshake':{'shake':True,'safe_mode':False},
            '/profiles':{'profiles':[GRAPH]},'/devices/fanDevice/settings':{'settings':[{'profile_uid':'g1','channel_name':'fan1'}]}}[path]

class ProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base=Path(tmp.name)
        path=base/'test.sqlite'
        prepare(path)
        self.db=connect(path)
        self.addCleanup(self.db.close)
        self.w=Window(self.db,testing=True,control=base)
        self.addCleanup(self.w.close)
        self.addCleanup(self.w.timer.stop)
        # Block all real controller network requests even if a test fails.
        self.transport=patch('cooling_sync.http.client.HTTPConnection')
        self.http=self.transport.start()
        self.addCleanup(self.transport.stop)

    def test_new_profile_validation_and_multiple_profiles(self):
        d=FanPlan(self.w)
        d.fill([(40,45),(65,75)])
        d.save.click()
        self.assertIsNone(get_draft(self.db))
        self.assertIn('Enter',d.status.text())
        d.name.setText('Shared quiet')
        d.header.setText('SYS_FAN1')
        d.members.setValue(4)
        d.sensor.setText('CPU')
        d.save.click()
        self.assertEqual(get_draft(self.db)['members'],4)
        d.name.setText('Shared fast')
        d.inputs[0][1].setText('60')
        d.save.click()
        self.assertEqual(d.plot.points[0],(40,60))
        self.assertEqual(get_draft(self.db)['name'],'Shared fast')
        d.close()
        d=FanPlan(self.w)
        d.saved.setCurrentText('Shared quiet')
        self.assertEqual(d.members.value(),4)
        self.assertEqual(d.points()[0],(40,45))
        self.assertEqual(get_draft(self.db)['name'],'Shared fast')
        d.save.click()
        self.assertEqual(get_draft(self.db)['name'],'Shared quiet')
        d.close()
        self.http.assert_not_called()

    def test_legacy_migration(self):
        with self.db:
            self.db.execute('CREATE TABLE fan_plan(id INTEGER PRIMARY KEY,header TEXT,sensor TEXT,points TEXT)')
            self.db.execute("INSERT INTO fan_plan VALUES(1,'SYS_FAN','CPU','[[33,42],[77,95]]')")
        d=FanPlan(self.w)
        self.assertEqual(d.points(),[(33,42),(77,95)])
        self.assertEqual(d.name.text(),'Default')
        self.assertEqual(d.header.text(),'SYS_FAN')
        d.close()

    def test_channel_roles_and_pairs(self):
        for chip,label,expect in [('amdgpu','fan1','GPU fan'),('it','CPU_FAN1','CPU fan'),('it','fan1','Unclassified'),
            ('it','SYS_FAN2','Case fan'),('Liquidctl','Pump','Pump')]:
            self.assertEqual(classify(chip,label),expect)
        readings=[(1,{'temp':1,'fan':0}),(2,{'temp':2}),(3,{'fan':7}),(4,{'temp':5,'fan':93})]
        self.assertEqual(paired(readings,'temp','fan'),[(1,0),(5,93)])
        with self.db:record(self.db,time.time(),{'CPU °C':44,'Case RPM':900})
        self.w.cooling.reload()
        self.assertEqual(self.w.cooling.plot.points,[(44,900)])
        self.http.assert_not_called()

    def test_monitor_auto_detection_close_and_late_reply(self):
        d=CoolingSettings(self.w)
        d.show()
        self.app.processEvents()
        d.find();d.profiles();d.confirm_assignment()
        self.http.assert_not_called()
        with patch('cooling_sync_ui.list_hwmon',return_value=list_hwmon(read=controller)) as discover:
            with patch('setup_actions.confirm',return_value=True):d.mode.setCurrentIndex(1)
            for _ in range(20):
                if not d.running:break
                QTest.qWait(10)
            discover.assert_called_once()
            self.assertEqual(d.devices.count(),1)
        d.token.setText(TOKEN)
        stamp=d.generation
        d.reject()
        self.assertFalse(d.token.text())
        d.on_response((stamp,'curve','late result',''))
        self.assertEqual(d.out.toPlainText(),'')
        self.assertFalse(any(TOKEN in s for s in self.db.iterdump()))
        self.http.assert_not_called()

    def test_import_and_cancel_assignment(self):
        d=CoolingSettings(self.w)
        with patch('setup_actions.confirm',return_value=True):d.mode.setCurrentIndex(1)
        d.on_response((d.generation,'devices',list_hwmon(read=controller),''))
        d.on_response((d.generation,'profiles',graph_profiles(read=controller),''))
        self.assertTrue(d.assign.isEnabled(),d.assign.toolTip())
        self.assertIn('32.5',d.out.toPlainText())
        def inspect(editor):
            self.assertEqual(editor.points(),[tuple(p) for p in GRAPH['speed_profile']])
            self.assertEqual(editor.sensor.text(),'Package')
            self.assertEqual(editor.name.text(),'Evening')
            self.assertEqual(editor.header.text(),'')
            editor.header.setText('Confirmed header')
            editor.save.click()
        with patch.object(FanPlan,'exec',inspect):d.import_btn.click()
        self.assertEqual(get_draft(self.db)['points'][0],(32.5,45))
        with patch.object(QMessageBox,'exec',return_value=0):
            d.assign.click()
        self.http.assert_not_called()
        d.mode.setCurrentIndex(0)
        self.assertEqual(load_policy(self.db),MONITOR)
        self.assertFalse(d.assign.isEnabled())
        d.close()

    def test_refuse_stale_or_invalid_assignment(self):
        device=list_hwmon(read=controller)[0]
        for profile in [dict(GRAPH,name='Changed'),dict(GRAPH,speed_profile=[[10,0],[80,100]]),
                        dict(GRAPH,temp_source=None),dict(GRAPH,speed_profile=[[40,80],[70,55]])]:
            with self.assertRaises(ValueError):assign_profile(device,'fan1',profile,TOKEN,confirmed=True,read=controller)
        with self.assertRaises(ValueError):assign_profile(device,'fan1',GRAPH,TOKEN,read=controller)
        with self.assertRaises(ValueError):assign_profile(device,'fan1',GRAPH,'',confirmed=True,read=controller)
        for overrides in [{'fixed_enabled':False},{'role':'Pump'},{'min_duty':70}]:
            changed=(device[0],device[1],{'fan1':dict(device[2]['fan1'],**overrides)})
            with self.assertRaises(ValueError):validate_assignment(changed,'fan1',GRAPH)
        self.http.assert_not_called()

    def test_simulated_confirmed_assignment_exact_path_no_retry(self):
        device=list_hwmon(read=controller)[0]
        connection=self.http.return_value
        response=connection.getresponse.return_value
        response.status=200
        result=assign_profile(device,'fan1',GRAPH,TOKEN,confirmed=True,read=controller)
        self.assertIn('confirmed',result)
        self.assertEqual(connection.request.call_args.args,('PUT','/devices/fanDevice/settings/fan1/profile'))
        self.assertEqual(json.loads(connection.request.call_args.kwargs['body']),{'profile_uid':'g1'})
        response.status=302
        with self.assertRaises(ValueError):assign_profile(device,'fan1',GRAPH,TOKEN,confirmed=True,read=controller)
        self.assertEqual(connection.request.call_count,2)

    def test_mixed_rate_and_partial_coverage(self):
        t=fixtures.FanAdviceTests()
        t.setUp()
        self.addCleanup(t.doCleanups)
        start,end=t.db.execute('SELECT started,ended FROM benchmark_runs WHERE id=2').fetchone()
        def sample(periods):
            with t.db:
                t.db.execute('DELETE FROM samples WHERE ts BETWEEN ? AND ?',(start,end))
                for i,period in enumerate(periods):record(t.db,start+i,{fixtures.TEMP:52},period)
            return trial(t.db,2,t.w.bench.result_xml((2,)))
        for periods in [[1]*131,[1]*80+[20]*51]:
            b=sample(periods)
            with self.assertRaisesRegex(ValueError,'interval'):analyze(t.a,b,fixtures.TEMP)
        from dataclasses import replace
        with self.assertRaisesRegex(ValueError,'gaps'):check_pair(t.a,replace(t.b,longest_gap=61))
        with self.assertRaisesRegex(ValueError,'shared fan count'):
            check_pair(t.a,replace(t.b,curve=dict(t.b.curve,members=4)))
        with self.assertRaisesRegex(ValueError,'80%'):
            analyze(t.a,replace(t.b,duration=320),fixtures.TEMP)
