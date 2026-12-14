# SPDX-License-Identifier: GPL-3.0-or-later
import json
import random
import sqlite3
import unittest

import sample_codec as codec
import telemetry


class PackedHistory(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE samples(ts REAL PRIMARY KEY,payload TEXT NOT NULL)')
        self.db.execute('CREATE TABLE cadence(ts REAL PRIMARY KEY,seconds INTEGER NOT NULL)')
        codec.install(self.db)
        self.data = {f'temp °C {i}': i+0.125 for i in range(11)}

    def bases(self):
        return self.db.execute('SELECT count(*) FROM sample_bases').fetchone()[0]

    def test_seek_prune_and_replace(self):
        for ts in range(1, 5):
            telemetry.record(self.db, ts, dict(self.data, rpm=ts), 1)
        self.assertEqual(self.bases(), 1)
        self.db.execute('DELETE FROM samples WHERE ts<4')
        self.assertEqual(telemetry.history(self.db, 4, 4)[0][1]['rpm'], 4)
        telemetry.record(self.db, 4, self.data, 5)
        self.assertEqual(self.bases(), 1)
        self.assertEqual(telemetry.history(self.db,4,4)[0][1].period, 5)
        telemetry.record(self.db, 4, {'x': 1})
        self.assertEqual(self.bases(), 0)

    def test_roundtrip(self):
        rng = random.Random(8)
        expected = []
        for ts in range(300):
            data = {k: rng.randint(-90000, 90000)/1000 for k in self.data}
            data['counter'] = (-1)**ts * (2**50+ts)
            telemetry.record(self.db, ts, data, 1)
            expected.append((ts,data))
        self.assertEqual(self.bases(),3)
        self.assertEqual(telemetry.history(self.db,0,299),expected)
        self.assertIsInstance(telemetry.history(self.db,150,150)[0][1]['counter'],int)
        self.db.execute('DELETE FROM samples')
        self.assertEqual(self.bases(),0)

    def test_convert_mixed_and_rollback(self):
        for ts,value in enumerate([1, 1.000012, True, 'absent', None, 2**60, -0.0]):
            self.db.execute('INSERT INTO samples VALUES (?,?)',(ts,json.dumps(dict(self.data,x=value))))
        self.db.commit()
        old = telemetry.history(self.db,0,10)
        self.assertEqual(codec.compress_history(self.db),1)
        self.assertEqual(codec.compress_history(self.db),0)
        self.assertEqual(telemetry.history(self.db,0,10),old)
        self.db.rollback()
        self.assertEqual(self.bases(),0)
        self.assertEqual(telemetry.history(self.db,0,10),old)

    def test_damage_detected(self):
        raw = codec.encode(self.db,0,self.data)
        with self.assertRaises(ValueError):
            codec.decode(self.db,raw[:-1]+bytes([raw[-1]^1]))
        self.db.execute('DELETE FROM sample_bases')
        with self.assertRaises(ValueError):
            codec.decode(self.db,raw)
