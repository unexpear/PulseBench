# SPDX-License-Identifier: GPL-3.0-or-later
import os,tempfile,unittest
from pathlib import Path
from auto_frames import FrameReader,save,history,sessions
from telemetry import prepare,connect,record
from game_context import FRAME_KEY,AVG_KEY,FPS_KEY
from traffic_view import covering

class AutoFrames(unittest.TestCase):
    def test_cleanup_without_capture_only_retires_idle_owned_logs(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'frames'
            reader=FrameReader(root)
            def csv(run,name='Game',when=100):
                p=root/run/(name+'_2026-12-13_15-14-26.csv')
                p.parent.mkdir(parents=True,exist_ok=True)
                p.write_bytes(b'fps,frametime,elapsed\n60,16,1\n')
                os.utime(p,(when,when))
                return p
            idle=csv('123-99999999')
            active=csv(f'123-{os.getpid()}')
            recent=csv('124-99999999',when=200)
            other=csv('unrelated')
            unrelated=csv('125-99999999')
            unrelated.write_text('different,columns\n')
            os.utime(unrelated,(100,100))
            link=unrelated.with_name('Link_2026-12-13_15-14-26.csv')
            link.symlink_to(other)
            (root/'126-99999999').symlink_to(other.parent)
            linked=csv('127-99999999')
            os.link(linked,root/'hard-link')
            alias=Path(d)/'alias'
            alias.symlink_to(root)
            FrameReader(alias).cleanup(401)
            self.assertTrue(idle.exists())
            reader.cleanup(401)
            self.assertFalse(idle.parent.exists())
            for p in (active,recent,unrelated,other,link,linked):self.assertTrue(p.exists(),p)
            reader.cleanup(501)
            self.assertFalse(recent.exists())
            self.assertTrue(active.exists())

    def test_alignment_cleanup_and_split_writes(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'123-456'/'Test_2026-12-13_15-14-26.csv'
            path.parent.mkdir()
            path.write_bytes(b'fps,frametime,elapsed\n60,16,100000000\n10,100,320000000\n70,14,')
            os.utime(path,(100.95,100.95))
            reader=FrameReader(Path(d))
            batches=reader.poll(101,1)
            self.assertFalse(reader.poll(101.01,1))
            dbpath=Path(d)/'history'
            prepare(dbpath)
            with connect(dbpath) as db:
                record(db,101,{},1)
                save(db,101,batches)
                with path.open('ab') as f:f.write(b'350000000\n50,20,450000000\n')
                os.utime(path,(101.08,101.08))
                record(db,102,{},1)
                save(db,102,reader.poll(102,1))
                points=history(db,100,102,123)
                self.assertEqual(len(points),2)
                ts,metrics=points[0]
                self.assertAlmostEqual(ts,100.95)
                self.assertEqual(metrics[FRAME_KEY],100)
                self.assertEqual(metrics[FPS_KEY],10)
                self.assertAlmostEqual(metrics[AVG_KEY],3000/130)
                self.assertEqual(covering([(101,{'since':100}),(102,{'since':101})],[101,102],ts)[0],101)
                self.assertEqual(list(sessions(db)),[(123,100,102)])
                self.assertFalse(history(db,100,102,456))
                db.execute('DELETE FROM samples')
                self.assertFalse(history(db,100,102))
    def test_stale_link_invalid(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);folder=root/'123-456';folder.mkdir()
            path=folder/'Test_2026-12-13_15-14-26.csv'
            path.write_bytes(b'fps,frametime,elapsed\nNaN,1,20\n')
            self.assertFalse(FrameReader(root).poll(path.stat().st_mtime,1))
            path.rename(root/'original')
            path.symlink_to(root/'original')
            self.assertFalse(FrameReader(root).poll(path.stat().st_mtime,1))
