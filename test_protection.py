# SPDX-License-Identifier: GPL-3.0-or-later
import json
import tempfile
import unittest
from pathlib import Path
import auto_frames as frames
import game_protection as gp
import telemetry as tm

class Protection(unittest.TestCase):
    def test_full_protected_budget_batches_scans_and_obeys_limit_changes(self):
        from unittest.mock import patch
        from pulsebench import Collector
        recorder=Collector(self.path)
        with patch('pulsebench.database_usage',return_value=(32*tm.MIB,32*tm.MIB)), \
             patch('pulsebench.trim_size',return_value=0) as trim:
            tm.set_size_limit(self.db,16)
            for t in range(60):
                self.assertEqual(recorder.trim_for_sample(self.db,100+t,t),(0,True))
            trim.assert_called_once_with(self.db,latest=100)
            recorder.trim_for_sample(self.db,160,60)
            self.assertEqual(trim.call_count,2)
            tm.set_size_limit(self.db,20)
            recorder.trim_for_sample(self.db,161,61)
            self.assertEqual(trim.call_count,3)
            tm.set_size_limit(self.db,0)
            self.assertEqual(recorder.trim_for_sample(self.db,162,62),(0,False))
            self.assertEqual(trim.call_count,3)

    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/'test.db'
        tm.prepare(self.path)
        self.db=tm.connect(self.path)
        self.addCleanup(self.db.close)

    def save(self,t,game=1,delay=2):
        with self.db:
            tm.record(self.db,t+delay,{'CPU usage %':30},1)
            frames.save(self.db,t+delay,{(game,t):(5,50,100,t+.2,10,t+.3)})

    def test_upgrade_protects_before_prune_and_preserves_unpin(self):
        self.save(21)
        with self.db:
            self.db.execute('DROP TABLE game_pins')
            self.db.execute("DELETE FROM preferences WHERE key='protect_games'")
        tm.prepare(self.path)
        self.assertTrue(gp.pinned(self.db,(1,21,22)))
        gp.change(self.db,(1,21,22),False)
        self.save(22)
        tm.prepare(self.path)
        self.assertFalse(gp.pinned(self.db,(1,21,23)))
        self.assertEqual(gp.impact(self.db),(1,2,10))
        self.assertEqual(gp.impact(self.db,24),(1,1,5))
        self.save(500)
        self.assertTrue(gp.pinned(self.db,(1,500,501)))
        gp.change(self.db,(1,21,23),True)
        self.assertEqual(gp.impact(self.db),(0,0,0))

    def test_existing_age_policy(self):
        self.save(31)
        with self.db:
            self.db.execute('DROP TABLE game_pins')
            self.db.execute("DELETE FROM preferences WHERE key='protect_games'")
            tm.set_preferences(self.db,dict(retention_days=1))
        tm.prepare(self.path)
        self.assertFalse(gp.automatic(self.db))
        self.assertFalse(list(frames.sessions(self.db)))

    def test_clear_and_expiry_keep_complete_game(self):
        self.save(100)
        self.save(105,delay=4)
        with self.db:
            for t in (70,100,101,104,108,130):
                tm.record(self.db,t,{'GPU fan RPM':1400},1)
                self.db.execute('INSERT INTO process_context VALUES(?,?)',(t,json.dumps({'x':5})))
            tm.set_preferences(self.db,dict(retention_days=1))
            self.assertEqual(tm.prune(self.db),2)
            self.assertEqual(tm.prune(self.db,clear=True),0)
            self.assertEqual(list(self.db.execute('SELECT stamp FROM process_context ORDER BY stamp')),[(100,),(101,),(104,),(108,)])
        self.assertEqual(list(frames.sessions(self.db)),[(1,100,106)])
        gp.change(self.db,(1,100,106),False)
        with self.db:tm.prune(self.db,clear=True)
        self.assertFalse(list(frames.sessions(self.db)))
        with self.assertRaises(ValueError):gp.change(self.db,(1,100,106),True)

    def test_overlapping_games_and_split_writes(self):
        self.save(100)
        self.save(100,delay=3)
        self.save(220)
        self.save(108,game=2)
        gp.change(self.db,(2,108,109),False)
        self.assertEqual(gp.impact(self.db),(0,0,0))
        with self.db:
            self.db.execute("UPDATE preferences SET value=0 WHERE key='protect_games'")
        self.save(341)
        self.assertEqual(gp.impact(self.db),(1,1,5))
        with self.db:tm.prune(self.db,clear=True)
        self.assertEqual(self.db.execute('SELECT sum(count) FROM game_frames').fetchone()[0],20)

    def test_size_limit_preserves_frame_owner(self):
        self.save(11)
        with self.db:
            tm.set_size_limit(self.db,16)
            self.db.execute("INSERT INTO samples VALUES(200,zeroblob(17000000))")
            tm.record(self.db,201,{'CPU usage %':5},1)
            self.assertEqual(tm.trim_size(self.db,201),1)
        self.assertEqual(list(frames.sessions(self.db)),[(1,11,12)])

    def test_crossing_traffic_survives(self):
        self.save(100,delay=.9)
        with self.db:
            for t in (99.98,101.9,102.9):
                tm.record(self.db,t,{},1)
                self.db.execute('INSERT INTO process_context VALUES(?,?)',
                    (t,json.dumps(dict(since=t-0.95,until=t+.05,network_seconds=1))))
            tm.prune(self.db,clear=True)
        self.assertEqual([r[0] for r in self.db.execute('SELECT stamp FROM process_context ORDER BY stamp')],[99.98,101.9])

    def test_late_frame_unites_old_and_protected_sessions(self):
        self.save(100)
        gp.change(self.db,(1,100,101),False)
        self.save(221)
        self.save(220)
        self.assertTrue(gp.pinned(self.db,(1,100,222)))
        with self.db:tm.prune(self.db,clear=True)
        self.assertEqual(list(frames.sessions(self.db)),[(1,100,222)])
