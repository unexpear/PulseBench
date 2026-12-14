# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile,time,unittest
from pathlib import Path
from PySide6.QtCore import QDateTime
from PySide6.QtWidgets import QApplication
from game_context import FPS_KEY,FRAME_KEY,overlay_samples,interfaces,nearby
from gamelog import Sample
from gamelog_ui import GameLogs
from pulsebench import CUSTOM,Window
from telemetry import connect,prepare,record
SIGNAL='Wi-Fi [wlp2s0] signal dBm'
LINK='Wi-Fi [wlp2s0] link state'
RX='Wi-Fi [wlp2s0] RX MiB/s'

class GameplayContext(unittest.TestCase):
    def test_aggregate_keeps_actual_extreme_timestamps(self):
        rows=[Sample(.1,62,16.1),Sample(.2,10,34.0),Sample(.3,27,84.0),Sample(1.4,52,16.0)]
        actual=dict(overlay_samples(rows,100))
        self.assertEqual(actual[100.2],{FPS_KEY:10})
        self.assertEqual(actual[100.3],{FRAME_KEY:84})
        self.assertEqual(actual[101.4],{FPS_KEY:52,FRAME_KEY:16})
        self.assertEqual(interfaces([SIGNAL,LINK,RX,'CPU °C'])['wlp2s0']['link state'],LINK)
        self.assertIsNone(nearby([(10,{LINK:1})],42,20))
        self.assertEqual(nearby([(10,{LINK:1}),(23,{LINK:0})],25,20),(23,{LINK:0}))

    def test_game_diagnostics_and_custom_timeline_nonpersistent_overlay(self):
        app=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'db';prepare(p)
            with connect(p) as db:
                now=float(int(time.time()))-65
                with db:
                    record(db,now,{SIGNAL:-47,LINK:1,RX:1.3})
                    record(db,now+20,{LINK:0})
                    record(db,now+40,{SIGNAL:-58,LINK:1,RX:0.3})
                w=Window(db,testing=True,control=Path(d))
                fake=Path(d)/'play.csv'
                fake.write_text('elapsed,fps,frametime\n0,60,16.7\n20000000000,10,100\n45000000000,60,16.7\n')
                g=GameLogs(w);g.load(fake);g.start.setDateTime(QDateTime.fromMSecsSinceEpoch(int(now*1000)))
                g.alignment.setChecked(True);app.processEvents()
                self.assertIn('Nearest Wi-Fi reading (0.0 s away): Link down',g.events.text())
                self.assertIn('not proof',g.events.text())
                self.assertIn(LINK,g.active_context())
                g.show_wifi.setChecked(False)
                self.assertNotIn(LINK,g.active_context())
                g.show_wifi.setChecked(True);g.show_history()
                self.assertIn(FPS_KEY,w.graph.series);self.assertIn(LINK,w.graph.series)
                w.apply_sensor_view([FPS_KEY,SIGNAL])
                self.assertEqual(w.group,CUSTOM)
                self.assertEqual(w.graph.series,[FPS_KEY,SIGNAL]);self.assertNotIn(LINK,w.graph.series)
                self.assertEqual(db.execute('SELECT count(*) FROM samples').fetchone()[0],3)
                w.clear_game_overlay()
                self.assertNotIn(FPS_KEY,w.chart_available)
                w.close()
