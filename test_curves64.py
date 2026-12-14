# SPDX-License-Identifier: GPL-3.0-or-later
import json,time,tempfile,unittest
from pathlib import Path
from dataclasses import replace
from unittest.mock import patch,Mock
from PySide6.QtWidgets import QApplication,QMessageBox,QInputDialog
from PySide6.QtCore import Qt
from pulsebench import Window
from telemetry import prepare,connect,record
from curve_tools import template,PRESETS,warmup,quietest,capture
from fanplan import FanPlan,check_curve
from curve_ui import CurveGuide
from cooling_sync_ui import CoolingSettings
from timeline_views import SeriesDialog
from test_fanadvice import XML
import cooling_sync as c

TEMP='CPU temperature °C'
FAN='Case RPM'
TOKEN='cc_'+'a'*32

class Curves(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base=Path(tmp.name)
        prepare(base/'test')
        self.db=connect(base/'test')
        self.addCleanup(self.db.close)
        self.w=Window(self.db,testing=True,control=base,data_base=base)
        self.addCleanup(self.w.close)
        self.w.timer.stop()
        self.f=FanPlan(self.w)
        self.addCleanup(self.f.close)
        with self.db:
            for uid,rpm,peak,duty in [(1,810,77,35),(2,1020,71,50)]:
                tag=dict(header='FAN4_PUMP',sensor='CPU',role='Case fan',points=[[35,duty],[77,100]],source='user_confirmed_external')
                start=time.time()-1000+uid*300
                self.db.execute("INSERT INTO captures(id,label,start,end,status,cooling) VALUES(?,?,?,?,'Complete',?)",
                    (uid,'Game',start,start+120,json.dumps(tag)))
                ctx={'OS':'test','Kernel':'test','fan_curve_snapshot':tag}
                self.db.execute("INSERT INTO benchmark_runs VALUES(?,?,?,?,?,?,?,?)",
                    (uid,'c-ray',start,start+120,'Complete','','',json.dumps(ctx)))
                path=self.w.bench.result_xml((uid,))
                path.parent.mkdir(parents=True)
                path.write_text(XML)
                for i in range(121):
                    record(self.db,start+i,{TEMP:peak-20+i%21,FAN:rpm},1)
    def test_dual_temperatures(self):
        devices=[dict(uid=k,name=k,type=k,info=dict(model='Discrete Radeon',temps={'temp1':dict(label=k)})) for k in ('CPU','GPU')]
        devices.append(dict(uid='mix',name='Combined',type='CustomSensors',info=dict(temps={})))
        sensors=[];graphs=[]
        def read(path,token):
            return {'/handshake':dict(shake=True,safe_mode=False),'/profiles':dict(profiles=graphs),
                    '/devices':dict(devices=devices),'/custom-sensors':dict(custom_sensors=sensors)}[path]
        def post(method,path,body,headers):
            data=json.loads(body)
            if path=='/custom-sensors':
                sensors.append(data)
                devices[-1]['info']['temps'][data['id']]={}
            else:
                self.assertEqual(path,'/profiles')
                graphs.append(data)
        _,cpus,gpus=c.source_choices(TOKEN,read)
        self.assertIn('Discrete Radeon',gpus[0][2])
        def create(name,gpu):
            return c.create_graph(name,template('Quiet',80,40),cpus[0],TOKEN,confirmed=True,read=read,gpu=gpu)
        with patch('cooling_sync.http.client.HTTPConnection') as h:
            h.return_value.request.side_effect=post
            h.return_value.getresponse.return_value.status=201
            with self.assertRaises(ValueError):create('Bad',cpus[0])
            h.assert_not_called()
            for name in ('Balanced','Quiet'):self.assertIn('verified',create(name,gpus[0]))
            self.assertEqual(len(sensors),1)
            self.assertEqual(sensors[0]['mix_function'],'Max')
            self.assertEqual(graphs[0]['temp_source'],dict(device_uid='mix',temp_name=sensors[0]['id']))
            sensors[0]['mix_function']='Avg'
            with self.assertRaises(ValueError):create('Danger',gpus[0])
            self.assertEqual(len(graphs),2)
        with self.db:record(self.db,time.time(),{TEMP:48,'GPU edge °C':71},1)
        guide=CurveGuide(self.f)
        guide.second.setCurrentIndex(1);guide.preview()
        self.assertTrue(guide.draft['sensor'].startswith('Max · '))
        d=CoolingSettings(self.f,guide.draft)
        self.assertEqual(d.combine.currentIndex(),1)
        self.assertFalse(d.upload.isEnabled())
        d.close();guide.close()

    def test_templates(self):
        for name in PRESETS:
            p=template(name,80,40)
            self.assertEqual(p[-1],(77,100))
            self.assertTrue(all(v>=40 for _,v in p))
            check_curve([(str(t),str(v)) for t,v in p])
        self.assertEqual(template('Quiet',80,35,12)[-1],(68,100))
        with self.assertRaises(ValueError):template('Quiet',55,30,30)
    def test_windows(self):
        rows=[(i,{TEMP:42+(i%21)*.5}) for i in range(241)]
        rise,n=warmup(rows,TEMP)
        self.assertGreaterEqual(n,10)
        self.assertEqual(rise,10)
        with self.assertRaises(ValueError):warmup(rows[:100],TEMP)
        with self.assertRaises(ValueError):warmup([(i*30,d) for i,d in rows],TEMP)
    def test_capture_and_benchmark(self):
        d=CurveGuide(self.f)
        self.assertEqual(d.draft['points'],template('Balanced',80,35))
        for mode in (4,5):
            d.method.setCurrentIndex(mode)
            d.fan.setCurrentIndex(0)
            d.preview()
            self.assertIsNone(d.draft)
            d.confirm.setChecked(True)
            d.preview()
            self.assertIsNotNone(d.draft,d.result.toPlainText())
            self.assertIn('run 1',d.draft['name'])
            d.target.setValue(76)
            self.assertFalse(d.use.isEnabled())
            d.preview()
            self.assertIn('run 2',d.draft['name'])
            d.target.setValue(70)
            d.preview()
            self.assertIsNone(d.draft)
            d.target.setValue(80)
        d.method.setCurrentIndex(3)
        d.preview()
        self.assertTrue(d.draft,d.result.toPlainText())
        d.close()
    def test_inadequate_and_inconsistent(self):
        a,b=[capture(self.db,i) for i in (1,2)]
        for bad in (replace(b,duration=45),replace(b,periods=(2,)),replace(b,rpm={FAN:(0,90)}),
                    replace(b,curve={**b.curve,'header':'CPU'}),replace(b,longest_gap=10)):
            with self.assertRaises(ValueError):quietest((a,bad),TEMP,FAN,80,0)
        self.assertEqual(quietest((a,b),TEMP,FAN,77,0)[0].uid,2)
    def test_score_guard(self):
        from fanadvice import trial
        a,b=[trial(self.db,i,self.w.bench.result_xml((i,))) for i in (1,2)]
        a=replace(a,score=replace(a.score,value=115,passes=(115,116,114)))
        winner,lines=quietest((a,b),TEMP,FAN,80,0)
        self.assertEqual(winner.uid,2)
        self.assertIn('performance loss',lines[1])
    def test_multiple_views(self):
        d=SeriesDialog(self.w,{TEMP,FAN},[TEMP],True,{TEMP,FAN})
        d.title.setText('Heat')
        d.save_named()
        d.clear()
        d.items.item(next(i for i in range(2) if d.items.item(i).data(Qt.UserRole)==FAN)).setCheckState(Qt.Checked)
        d.points.setChecked(False)
        d.title.setText('Speed')
        d.save_named()
        d.close()
        d=SeriesDialog(self.w,set(),[],False,set())
        for title,key,points in [('Speed',FAN,False),('Heat',TEMP,True)]:
            d.library.setCurrentText(title)
            self.assertEqual(d.selection(),[key])
            self.assertEqual(d.points.isChecked(),points)
        with patch.object(QMessageBox,'question',return_value=QMessageBox.Yes):d.delete_named()
        self.assertEqual(d.library.count(),2)
        d.close()
    def test_multiple_goals(self):
        f=self.f
        f.header.setText('CPU_FAN')
        f.sensor.setText('CPU')
        for target in (72,82):
            f.name.setText(str(target));f.target=target
            f.fill(template('Quiet',target,35));f.save_plan()
        other=FanPlan(self.w)
        other.saved.setCurrentText('72')
        self.assertEqual(other.target,72)
        self.assertEqual(other.points()[-1][0],69)
        with patch.object(QMessageBox,'question',return_value=QMessageBox.Yes):other.remove()
        self.assertEqual(other.saved.count(),2)
        other.close()
    def test_monitor_only(self):
        d=CoolingSettings(self.f,dict(name='test',sensor='CPU',points=template('Quiet',80,30)))
        with patch('cooling_sync.http.client.HTTPConnection') as h:
            d.show();self.app.processEvents()
            d.fetch_sources();d.confirm_upload()
            self.assertFalse(d.upload.isEnabled())
            self.assertFalse(d.read_sources.isEnabled())
            h.assert_not_called()
            d.close()
    def test_create_only(self):
        device=dict(uid='cpu',name='Processor',info={'temps':{'t':dict(label='Tctl')}})
        profiles=[]
        def read(path,token):
            return {'/handshake':dict(shake=True,safe_mode=False),'/devices':dict(devices=[device]),'/profiles':dict(profiles=profiles)}[path]
        src=c.temperature_sources(TOKEN,read)[0]
        args=('Night',template('Quiet',80,30),src,TOKEN)
        with patch('cooling_sync.http.client.HTTPConnection') as http:
            with self.assertRaises(ValueError):c.create_graph(*args,read=read)
            with self.assertRaises(ValueError):c.create_graph(*args[:2],('bad','uid','x'),TOKEN,confirmed=True,read=read)
            http.assert_not_called()
            def request(method,path,body,headers):
                self.assertEqual((method,path),('POST','/profiles'))
                profiles.append(json.loads(body))
            http.return_value.request.side_effect=request
            http.return_value.getresponse.return_value.status=200
            self.assertIn('verified “Night”',c.create_graph(*args,confirmed=True,read=read))
            with self.assertRaises(ValueError):c.create_graph(*args,confirmed=True,read=read)
            http.return_value.request.assert_called_once()
            self.assertNotIn(TOKEN,str(list(self.db.iterdump())))
    def test_time_libraries(self):
        d,n,units=self.w.time_span_dialog()
        units.setCurrentIndex(0)
        c=self.w.capture
        c.duration.setCurrentIndex(c.duration.findData(-1))
        for i in [12,19]:
            with patch.object(QInputDialog,'getText',return_value=(str(i),True)):
                n.setValue(i*100)
                d.times.save()
                c.custom.setValue(i)
                c.times.save()
        self.assertEqual(d.times.box.count(),3)
        d.times.choose(1);c.times.choose(1)
        self.assertEqual((n.value(),c.custom.value()),(1200,12))
        d.close()
    def test_cancel_upload_and_unverified(self):
        d=CoolingSettings(self.f,dict(name='test',sensor='CPU',points=template('Quiet',80,30)))
        from cooling_sync import save_policy,MANUAL
        save_policy(self.db,MANUAL)
        d.mode.blockSignals(True);d.mode.setCurrentIndex(1);d.mode.blockSignals(False)
        d.sources.addItem('CPU',('cpu','t','CPU'))
        d.sources.setCurrentIndex(0);d.controls()
        self.assertTrue(d.upload.isEnabled())
        with patch.object(QInputDialog,'getText',return_value=('Night',True)) as prompt,patch.object(QMessageBox,'exec',return_value=QMessageBox.Cancel),patch('cooling_sync.http.client.HTTPConnection') as h:
            d.confirm_upload()
            prompt.assert_called_once()
            h.assert_not_called()
        d.close()
        with patch('cooling_sync.http.client.HTTPConnection') as h:
            h.return_value.getresponse.return_value.status=200
            src=('uid','key','x')
            with patch('cooling_sync.temperature_sources',return_value=[src]):
                out=c.create_graph('Check',[(35,50),(79,100)],src,TOKEN,confirmed=True,
                    read=lambda p,t:{'shake':True,'safe_mode':False,'profiles':[]})
            self.assertIn('unverified',out)
            h.return_value.request.assert_called_once()
    def test_missing_speed_cannot_hide_overheating(self):
        start=self.db.execute('SELECT start FROM captures WHERE id=1').fetchone()[0]
        with self.db:record(self.db,start+20,{TEMP:85},1)
        pair=[capture(self.db,x,(TEMP,FAN)) for x in (1,2)]
        self.assertEqual(pair[0].temperatures[TEMP].peak,85)
        self.assertEqual(quietest(pair,TEMP,FAN,80,0)[0].uid,2)
        with self.db:
            for i in range(45,60):record(self.db,start+i,{TEMP:60},1)
        with self.assertRaises(ValueError):quietest((capture(self.db,1,(TEMP,FAN)),pair[1]),TEMP,FAN,80,0)
    def test_history_gap_and_missing_sample(self):
        rows=[(i,{TEMP:45+i%20} if i%15 else {}) for i in range(480)]
        with self.assertRaises(ValueError):warmup(rows,TEMP)
    def test_failed_upload_is_not_retried(self):
        with patch('cooling_sync.http.client.HTTPConnection') as h:
            h.return_value.getresponse.side_effect=TimeoutError
            src=('uid','key','x')
            with patch('cooling_sync.temperature_sources',return_value=[src]):
                with self.assertRaisesRegex(ValueError,'uncertain'):
                    c.create_graph('Check',[(35,50),(79,100)],src,TOKEN,confirmed=True,
                        read=lambda p,t:{'shake':True,'safe_mode':False,'profiles':[]})
            h.return_value.request.assert_called_once()
