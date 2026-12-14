# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile,time,unittest
from pathlib import Path
from PySide6.QtWidgets import QApplication
from telemetry import connect,prepare,record
from process_context import install,policy,store,set_mode,NETWORK
from pulsebench import Window
from gamelog import Sample
from traffic_view import BOTH,RX,TX,choices,covering,readings
from bench_ui import coverage
from calibration import category,recommendation,run_calibration
from test_calibration import SimClock

class TrafficCharts(unittest.TestCase):
    def test_nonthermal(self):
        for key,scope in [('CPU policy mean MHz','CPU, GPU and memory'),('CPU fan RPM','Fans'),
                          ('Session UDP TX B','Network'),('Ethernet [eth0] RX MiB/s','Network'),
                          ('RAM used GiB','CPU, GPU and memory'),('nvme0n1 read MiB/s','Storage and power')]:
            self.assertEqual(category(key),scope)
            clock=SimClock()
            r=run_calibration(lambda:{key:50000+int(clock.now/2)},clock,clock=clock.time)
            self.assertEqual(recommendation(r),(2,key,2))

    def test_frame_and_traffic(self):
        app=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'db';prepare(path)
            with connect(path) as db:
                w=Window(db,testing=True,control=Path(folder))
                start=time.time()-50
                with db:
                    set_mode(db,NETWORK)
                    for i in range(31):
                        stamp=start+i
                        record(db,stamp,{'CPU usage %':35},1)
                        if i in (0,8):continue
                        data=dict(since=stamp-1,network_protocols=[['Game','UDP',(30 if i==16 else 2)*1024,512],
                              ['Game','TCP',1024,1024],['Other','TCP',20000,20000]],network_seconds=1)
                        if i==30:data=dict(since=stamp-1,tcp_only=True,network=[['Game','RX',1]])
                        store(db,stamp,data,policy(db))
                self.assertEqual(choices(db,start,start+30)['Game'],{'UDP','TCP'})
                self.assertIn('31 sensor readings',coverage(db,start,start+30))
                w.traffic_choice=('Game',BOTH,(RX,TX))
                frames=[Sample(i+.5,10 if i==15 else 60,100 if i==15 else 16) for i in range(30)]
                w.set_game_overlay(frames,start,30)
                w.show();app.processEvents()
                t=w.traffic_plot
                self.assertTrue(t.isVisible())
                self.assertEqual(w.graph.area().width(),t.area().width())
                self.assertEqual(covering(t.intervals,t.ends,start+15.5)[1][RX],31)
                self.assertIsNone(covering(t.intervals,t.ends,start+7.5))
                self.assertNotIn(TX,t.intervals[-1][1])
                w.pin_sample(start+15.5,dict(w.graph.rows)[start+15.5])
                self.assertIn('31.000',w.details.toPlainText())
                self.assertEqual(t.selected,start+15.5)
                self.assertFalse(w.grab().isNull())
                self.assertFalse(any(RX in r for _,r in w.graph.rows))
                udp=list(readings(db,start,start+30,('Game','UDP',(TX,))))
                self.assertEqual(udp[-1][0],start+29)
                self.assertEqual(udp[-1][1][TX],.5)
                with db:set_mode(db,NETWORK,clear=True)
                w.refresh(True)
                self.assertFalse(t.intervals)
                w.close()
