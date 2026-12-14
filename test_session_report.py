# SPDX-License-Identifier: GPL-3.0-or-later
import unittest,tempfile,json,sqlite3
from pathlib import Path
from unittest.mock import patch
import telemetry as tm,auto_frames
import session_report as sr
from session_ui import Graphs
from PySide6.QtWidgets import QApplication
from app_traffic import wine_scope

class SessionReports(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def test_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'test'
            tm.prepare(path)
            db=tm.connect(path)
            self.addCleanup(db.close)
            for t in range(100,220):
                tm.record(db,t+.3,{'CPU usage %':28,'GPU [a] usage %':4,'GPU [a] temp1 (edge) °C':56,'GPU [a] temp2 (junction) °C':71},1)
                if t==150:continue
                auto_frames.save(db,t+.3,{(9,t):(100,1000,100,t+.1,81 if t==130 else 10,t+.2)})
            db.execute('insert into process_context(stamp,data) values(?,?)',(130.5,json.dumps(dict(since=129.5,network_seconds=1,network_protocols=[['wineserver','UDP',1024,1024]]))))
            db.commit()
            session=next(auto_frames.sessions(db))
            d=sr.build(db,session)
            self.assertEqual(d['events'],[30])
            self.assertIsNone(d['rows'][50][0])
            self.assertEqual(d['rows'][30][12],2)
            self.assertEqual(d['rows'][0][2],4)
            self.assertEqual(d['rows'][0][8],71)
            self.assertTrue(any('Possible menu' in line for line in d['notes']))
            self.assertIn('cooling',sr.compare(d,d))
            d['title']='</script><script>alert(1)</script>'
            content=sr.export([d,d],[0,1,2])
            self.assertEqual(content.count('</script>'),1)
            self.assertNotIn('/*PAYLOAD*/',content)
            graph=Graphs(db)
            graph.load([d,d])
            graph.jump(1)
            self.assertEqual((graph.cursor,graph.lo,graph.hi),(30,15,45))
            graph.full()
            self.assertEqual(graph.hi,119)
            graph.load([])
            self.assertFalse(graph.isEnabled())
            db.execute("insert into report_layouts values('Mine','[0,5,10]')")
            self.assertEqual(Graphs(db).layouts['Mine'],[0,5,10])
            with self.assertRaises(InterruptedError):sr.build(db,session,cancel=lambda:True)

    def test_scoped_wine(self):
        with patch('app_traffic.Path.read_text',return_value='0::/user.slice/app-steam-123.scope'):
            self.assertEqual(wine_scope(3,'wineserver'),'wineserver Steam 123')
        with patch('app_traffic.Path.read_text',return_value='0::/app-steam-123.scope/steam-456.scope'):
            self.assertEqual(wine_scope(3,'wineserver'),'wineserver')
        from traffic_view import RX
        self.assertEqual(sr.rates({('wineserver Steam 456','UDP'):{RX:5},('wineserver Steam 123','UDP'):{RX:3}},None,123),[8,None,3])

    def test_missing_devices(self):
        self.assertEqual(len(sr.sensors({},{})),len(sr.LABELS)-2)
        self.assertIsNone(sr.sensors({'GPU [a] usage %':3,'GPU [b] usage %':90},{})[0])
