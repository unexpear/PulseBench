# SPDX-License-Identifier: GPL-3.0-or-later
import io,json,sqlite3,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from cooling_sync import MONITOR,MANUAL,describe,list_hwmon,load_policy,local_read,save_policy
from cooling_sync_ui import CoolingSettings
from pulsebench import Window
from telemetry import connect,prepare

DEVICES={'devices':[
 {'uid':'uid1','name':'Motherboard','type':'Hwmon','info':{'channels':{
  'fan1':{'label':'Case','speed_options':{'fixed_enabled':True}},
  'fan2':{'label':'Second','speed_options':{'fixed_enabled':False}},
  'led':{'speed_options':None}}}},
 {'uid':'gpu','name':'AMD','type':'GPU','info':{'channels':{'fan1':{'speed_options':{'fixed_enabled': True}}}}}
]}

class CoolingSync(unittest.TestCase):
 def test_reports_current_graph_without_inventing_firmware_points(self):
  data={'/devices':DEVICES,'/devices/uid1/settings':{'settings':[{'channel_name':'fan1','profile_uid':'curve'}]},
        '/profiles':{'profiles':[{'uid':'curve','p_type':'Graph','name':'quiet','speed_profile':[[35,44],[66.5,100]],'temp_source':{'temp_name':'CPU'}}]}}
  def read(path,token):return data[path]
  device,gpu=list_hwmon(read=read)
  self.assertEqual(gpu[2]['fan1']['role'],'GPU fan')
  out=describe(device,read=read)
  self.assertIn('Assigned graph: quiet',out)
  self.assertIn('66.5 °C → 100%',out)
  self.assertIn('Temperature source: CPU',out)
  self.assertIn('another controller may own this fan',out)
  self.assertNotIn('AMD',out)
  data['/profiles']['profiles'][0]['p_type']='Default'
  out=describe(device,read=read)
  self.assertIn('Firmware curve points are not available',out)
  self.assertNotIn('66.5',out)

 def test_transport_is_loopback_get_only_redirects_not_followed(self):
  with patch('cooling_sync.http.client.HTTPConnection') as m:
   conn=m.return_value
   response=conn.getresponse.return_value;response.status=200
   response.read.return_value=json.dumps(DEVICES).encode()
   self.assertEqual(local_read('/devices'),DEVICES)
   m.assert_called_once_with('127.0.0.1',11987,timeout=3)
   conn.request.assert_called_once_with('GET','/devices',headers={'Accept':'application/json'})
   response.status=302
   with self.assertRaisesRegex(ValueError,'302'):local_read('/profiles')
   self.assertEqual(conn.request.call_count,2)
   with self.assertRaises(ValueError):local_read('/devices/uid1/settings/fan1/manual')
   self.assertEqual(conn.request.call_count,2)

 def test_modes_default_off_no_launch_or_api_and_stale_data_cleared(self):
  app=QApplication.instance() or QApplication([])
  with tempfile.TemporaryDirectory() as t:
   p=Path(t);f=p/'db';prepare(f)
   with connect(f) as db:
    w=Window(db,testing=True,control=p)
    d=CoolingSettings(w)
    with patch('cooling_sync_ui.list_hwmon') as probe,patch('cooling_sync_ui.QDesktopServices.openUrl') as browser:
     self.assertEqual(load_policy(db),MONITOR)
     d.find();d.open_controller()
     probe.assert_not_called();browser.assert_not_called()
     with patch('setup_actions.confirm',return_value=True):d.mode.setCurrentIndex(d.mode.findData(MANUAL))
     self.assertEqual(load_policy(db),MANUAL)
     d.open_controller();browser.assert_called_once()
     stamp=d.generation
     d.on_response((stamp,'devices',list_hwmon(read=lambda *x:DEVICES),''))
     self.assertTrue(d.refresh.isEnabled())
     d.token.setText('not-kept')
     d.mode.setCurrentIndex(d.mode.findData(MONITOR))
     self.assertFalse(d.refresh.isEnabled())
     self.assertFalse(d.token.text())
     d.on_response((stamp,'curve','stale result',''))
     self.assertNotIn('stale result',d.out.toPlainText())
    d.accept();w.close()
   with connect(f) as db:self.assertEqual(load_policy(db),MONITOR)
