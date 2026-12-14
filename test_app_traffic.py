# SPDX-License-Identifier: GPL-3.0-or-later
import sqlite3
import unittest
from unittest.mock import patch
from app_traffic import Traffic,range_lines
from process_context import Process,install,store,policy

class TrafficTest(unittest.TestCase):
    @patch('app_traffic.snapshot')
    def test_between_samples(self,get):
        t=Traffic()
        get.return_value=(1,{})
        self.assertIsNone(t.sample({},None)['network_seconds'])
        get.return_value=(1,{42:(512,128,111,17,b'Game\nX'),43:(16,64,112,6,b'thread')})
        data=t.sample({112:Process('Steam',1,0)},2)
        self.assertEqual(data['network_protocols'],[('Game X','UDP',512,128),('Steam','TCP',16,64)])
        self.assertFalse(t.sample({},2)['network_protocols'])
        self.assertNotIn('111',str(data))
        self.assertNotIn('thread',str(data))
        get.return_value=(2,{44:(10000,10000,111,17,b'Game')})
        self.assertIsNone(t.sample({},2)['network_seconds'])
        get.side_effect=OSError()
        self.assertIsNone(t.sample({},2))
        self.assertFalse(t.before)

    @patch('app_traffic.existing',return_value={8:('Game','UDP')})
    @patch('app_traffic.snapshot')
    def test_existing_and_unknown(self,get,live):
        t=Traffic()
        get.return_value=(1,{8:(100,200,0,0,b'')})
        t.sample({},None)
        live.return_value={}
        get.return_value=(1,{8:(103,220,0,0,b''),9:(50,30,0,0,b'')})
        result=t.sample({},1)
        self.assertTrue(result['network_partial'])
        self.assertEqual(result['network_protocols'],[('Game','UDP',3,20)])
        t.reset()
        self.assertFalse(t.owners)

    def test_view(self):
        db=sqlite3.connect(':memory:')
        db.execute('CREATE TABLE samples(ts REAL PRIMARY KEY)')
        install(db)
        for stamp in [2,4,6]:
            store(db,stamp,dict(since=stamp-2,network_seconds=2,network_protocols=[('Game','UDP',300,120)]),policy(db))
        lines=range_lines(db,1,6)
        self.assertIn('4.0 seconds',lines[0])
        self.assertIn('RX 600 B   TX 240 B',lines[-1])
        db.close()
