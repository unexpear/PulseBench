# SPDX-License-Identifier: GPL-3.0-or-later
import json,time,struct,tempfile,unittest
from pathlib import Path
from unittest.mock import patch,Mock
from PySide6.QtWidgets import QApplication,QInputDialog
from PySide6.QtTest import QTest
from pulsebench import Window
from telemetry import prepare,connect,record,Sensors
from cooling_analysis import temperature,response
from curve_tools import warmup
from lighting import band
from openrgb_sdk import profiles,sdk
from resources import Resources,describe_activity,drm_info,run_graphics
from process_context import Process,at,policy,set_mode,store,ALL,OFF
from cooling_sync import save_policy,load_policy,MONITOR,MANUAL
from integrations import Integrations
from timeline_views import default_series

CPU='CPU test °C'
GPU='GPU sensor °C'
RPM='Case RPM'
PCI='0000:03:00.0'
IGPU='0000:13:00.0'
class Sources(unittest.TestCase):
    def test_logical_and_memory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'proc').mkdir()
            for i in range(2):
                p=root/f'sys/devices/system/cpu/cpufreq/policy{i}';p.mkdir(parents=True)
                (p/'related_cpus').write_text(str(i))
                (p/'scaling_cur_freq').write_text(str((1+i)*2000000))
            stat=root/'proc/stat'
            stat.write_text('cpu 1 0 0 1 0\ncpu0 1 0 0 1 0\ncpu1 0 0 0 1 0')
            (root/'proc/meminfo').write_text('SwapTotal: 2097152 kB\nSwapFree: 1048576 kB\nCached: 512 kB\n')
            s=Sensors(root,period=1);first=s.sample(1)
            self.assertNotIn('CPU 0 load %',first)
            self.assertEqual(first['CPU policy mean MHz'],3000)
            self.assertEqual(first['CPU 1 MHz'],4000)
            self.assertEqual(first['Swap used GiB'],1)
            self.assertEqual(first['Swap used %'],50)
            stat.write_text('cpu 2 0 0 2 0\ncpu0 4 0 0 2 0\ncpu1 0 0 0 2 0')
            nxt=s.sample(2)
            self.assertEqual(nxt['CPU 0 load %'],75)
            self.assertEqual(nxt['CPU 1 load %'],0)
            self.assertEqual(len(default_series(14,nxt)),2)
            self.assertNotIn('CPU 0 load %',s.sample(10))
    def test_drm(self):
        info=f'drm-pdev: {PCI}\ndrm-client-id: 1\ndrm-engine-gfx: 200 ns\ndrm-memory-vram: 40 KiB'
        self.assertEqual(drm_info(info),{(PCI,'1','gfx'):200})
        self.assertEqual(drm_info('drm-engine-gfx: 12 ns'),{})
        names={PCI:'Fast',IGPU:'Onboard'}
        detail=describe_activity([('Game',IGPU,'gfx',160)],{PCI:{'discrete':True},IGPU:{'discrete':False}},names)
        self.assertIn('Integrated GPU',detail[0])
    def test_deltas_reuse_and_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);d=root/'11';d.mkdir()
            (d/'cgroup').write_text('0::/app-test')
            parts={11:Process('sample',6,20,1024)}
            r=Resources()
            def run(count,elapsed=2):
                with patch('resources.drm_clients',return_value=({(PCI,'7','gfx'):count*1000000},True)),patch('process_context.parse_stat',return_value=(11,parts[11])):
                    return r.collect(parts,elapsed,root,lambda:{'/app-test':('run',count*1024,1024)})
            self.assertFalse(run(1,None)['graphics'])
            result=run(5)
            self.assertEqual(result['graphics'],[('sample',PCI,'gfx',4)])
            self.assertIn(('sample','RX',2),result['network'])
            parts[11]=Process('other',7,23,300)
            self.assertFalse(run(9)['graphics'])
    def test_hotter_and_missing(self):
        self.assertEqual(temperature({CPU:70,GPU:75},(CPU,GPU)),75)
        self.assertIsNone(temperature({CPU:70},(CPU,GPU)))
        rows=[(i,{CPU:40,GPU:50+i%21}) for i in range(300)]
        self.assertGreater(warmup(rows,(CPU,GPU))[0],12)
        with self.assertRaises(ValueError):warmup([(t,{CPU:56}) for t in range(300)],(CPU,GPU))
    def test_stability_and_gap(self):
        samples=[(i,{CPU:50+i%15,RPM:700+200*(i%2)}) for i in range(60)]
        self.assertIn('Repeated reversals',response(samples,CPU,RPM))
        self.assertIn('Need 12',response(samples[::5],CPU,RPM))
        self.assertIn('0 reversals',response([(i,{CPU:65,RPM:850}) for i in range(35)],CPU,RPM))
    def test_lighting_hysteresis(self):
        self.assertEqual([band(t,80,None) for t in (50,75,80)],[0,1,2])
        self.assertEqual(band(79,80,2),2)
        self.assertEqual(band(73,80,1),1)
        self.assertEqual(band(70,80,1),0)
    def test_protocol(self):
        data=struct.pack('<IHH',14,1,6)+b'Green\0'
        self.assertEqual(profiles(data),['Green'])
        for bad in (data[:-1],data+b'?',b'',data[:-1]+b'x'):
            with self.assertRaises(ValueError):profiles(bad)
        with patch('openrgb_sdk.socket.create_connection') as conn,patch('openrgb_sdk.receive',side_effect=[struct.pack('<I',6),data]):
            with self.assertRaises(ValueError):sdk('Green')
            writes=conn.return_value.__enter__.return_value.sendall.call_args_list
            self.assertEqual([struct.unpack_from('<I',r.args[0],8)[0] for r in writes],[40,50,150])

class Desktop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        base=Path(tmp.name);p=base/'history';prepare(p)
        db=self.db=connect(p);self.addCleanup(db.close)
        w=self.w=Window(db,testing=True,control=base,data_base=base)
        self.addCleanup(w.close);self.addCleanup(w.timer.stop)
        now=time.time()
        with db:
            for i in range(16):record(db,now+i-15,{CPU:50+i,GPU:72,RPM:1300,'CPU usage %':i},1)
    def test_dashboard_and_persistence(self):
        b=self.w.dashboard;self.w.show();self.w.tabs.setCurrentWidget(b);QTest.qWait(60)
        self.assertIn(CPU,b.keys);self.assertEqual(len(b.samples[CPU]),16)
        self.assertFalse(b.grab().isNull())
        original=list(b.keys)
        with patch.object(QInputDialog,'getText',return_value=('Games',True)):b.new_page()
        b.move(0,1);b.span.setCurrentIndex(2)
        b.pages.setCurrentText('Overview')
        self.assertEqual(b.keys,original)
        b.pages.setCurrentText('Games')
        self.assertEqual(b.keys[1],original[0]);self.assertEqual(b.span.currentData(),3600)
        self.assertTrue(self.db.execute("SELECT config FROM dashboards WHERE name='Games'").fetchone())
    def test_combined_plot(self):
        c=self.w.cooling;c.reload()
        i=next(i for i in range(c.temp.count()) if isinstance(c.temp.itemData(i),tuple))
        c.temp.setCurrentIndex(i)
        self.assertEqual(c.plot.points,[(72,1300)]*16)
    def test_readonly_integrations(self):
        self.assertEqual(load_policy(self.db),MONITOR)
        self.assertEqual(policy(self.db)[0],OFF)
        with patch('integrations.sdk') as rgb,patch('integrations.local_read') as cc,patch('integrations.host',return_value=''),patch('integrations.cardwire',return_value=('',{})):
            d=Integrations(self.w);d.show();QTest.qWait(80)
            d.fetch();d.enable();self.w.lighting.start({})
            self.assertFalse(self.w.lighting.active)
            rgb.assert_not_called();cc.assert_not_called()
            self.assertFalse(d.listing.isEnabled());d.close()
    def test_light_stops_on_policy_change(self):
        db=self.db
        save_policy(db,MANUAL)
        with patch('lighting.sdk') as send:
            light=self.w.lighting
            light.start(dict(profiles=['Green','Yellow','Red','Blue','Purple'],target=80,key=CPU))
            QTest.qWait(60)
            light.poll()
            send.assert_called_once()
            self.assertEqual(send.call_args.args[0],'Green')
            save_policy(db,MONITOR);light.poll()
            self.assertFalse(light.active)
    def test_private_attribution_deletion(self):
        db=self.db;set_mode(db,ALL)
        ts=db.execute('SELECT max(ts) FROM samples').fetchone()[0]
        store(db,ts,dict(since=ts-1,graphics=[('Game',PCI,'gfx',350)]),policy(db))
        self.assertEqual(run_graphics(db,ts-2,ts)[0][0],'Game')
        self.assertFalse(run_graphics(db,ts-.2,ts))
        set_mode(db,OFF,clear=True)
        self.assertFalse(run_graphics(db,ts-2,ts))

class NetworkOnly(unittest.TestCase):
    def test_idle_and_reuse(self):
        from resources import tcp_rates,tcp_counters
        rows='users:(("test",pid=10,fd=2)) ino:2 sk:12a bytes_sent:512 bytes_received:1000'
        with patch('resources.host',return_value=rows):
            a=tcp_counters({10:Process('test',15,0)})
        self.assertEqual(a,{(10,15,'12a'):('test',1000,512)})
        self.assertEqual(tcp_rates(a,a,1),[])
        b={(10,15,'12a'):('test',2024,2560)}
        self.assertIn(('test','TX',1.0),tcp_rates(a,b,2))
        self.assertFalse(tcp_rates(b,a,2))
        self.assertFalse(tcp_rates(a,{(10,16,'12a'):('test',2024,2560)},1))
        self.assertFalse(tcp_rates(a,{(10,15,'99'):('test',2024,2560)},1))
        with patch('resources.host',return_value=rows+' pid=11,fd=7'):
            self.assertFalse(tcp_counters({10:Process('test',15,0)}))
    def test_tcp_transfer(self):
        import socket,os
        from resources import tcp_counters,tcp_rates
        from process_context import scan
        parts,_=scan()
        with socket.socket() as server,socket.socket() as sender:
            server.bind(('127.0.0.1',0));server.listen()
            sender.connect(server.getsockname())
            with server.accept()[0] as receiver:
                sender.sendall(b'x')
                receiver.recv(1)
                before=tcp_counters({os.getpid():parts[os.getpid()]})
                sender.sendall(b'x'*16384)
                self.assertEqual(len(receiver.recv(16384,socket.MSG_WAITALL)),16384)
                after=tcp_counters({os.getpid():parts[os.getpid()]})
                rates=tcp_rates(before,after,1)
                self.assertEqual(sorted((k,v) for _,k,v in rates),[('RX',16),('TX',16)])
    def test_network_only_privacy(self):
        from process_context import Tracker,NETWORK
        import process_ui
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'test'
            prepare(path)
            with connect(path) as db:
                set_mode(db,NETWORK)
                self.assertEqual(policy(db)[0],NETWORK)
                t=Tracker()
                # Exercise both paths independently of the host's optional helper.
                with patch('app_traffic.snapshot',side_effect=OSError), \
                     patch('resources.tcp_counters',return_value={}),patch.object(t.resources,'collect') as full:
                    data=t.collect(1,network_only=True)
                    full.assert_not_called()
                self.assertEqual(set(data),{'network_only','since','partial','accessible','tcp_only','tcp_seen','network'})
                self.assertIn('TCP ONLY',process_ui.network_lines(data)[0])
                with patch('app_traffic.snapshot',return_value=(1,{})),patch.object(t.resources,'collect') as full:
                    data=t.collect(1,network_only=True)
                    full.assert_not_called()
                self.assertEqual(set(data),{'network_only','since','partial','accessible','network_protocols','network_seconds','network_partial'})
                self.assertIn('UDP + TCP',process_ui.network_lines(data)[0])
