# SPDX-License-Identifier: GPL-3.0-or-later
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
import tempfile,time
from PySide6.QtWidgets import QApplication,QFileDialog,QMessageBox
from storage import DB,FOLDER,activate,cancel,locations,queue
from telemetry import connect,prepare,record
from pulsebench import Window

class StorageTests(TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.control=self.root/'state';self.control.mkdir()
        self.drive=self.root/'My Drive';self.drive.mkdir()
        self.database=self.control/DB
        prepare(self.database)

    def test_moves_live_wal_snapshot_settings_and_benchmark_log_without_deleting(self):
        oldlog=self.control/'phoronix'/'local.log'
        oldlog.parent.mkdir();oldlog.write_text('benchmark result')
        db=connect(self.database)
        self.addCleanup(db.close)
        makeshift=WindowFixture(self.control,db)
        self.addCleanup(makeshift.close)
        with db:
            record(db,time.time(),{'CPU °C':44})
            db.execute("UPDATE preferences SET value=3 WHERE key='retention_days'")
            db.execute("INSERT OR REPLACE INTO preferences VALUES('retention_days',3)")
            db.execute("INSERT INTO captures(label,start,end,status) VALUES('game',1,2,'Complete')")
            db.execute("INSERT INTO benchmark_runs(profile,started,ended,status,summary,log) VALUES('smallpt',1,2,'Complete','result',?)",(str(oldlog),))
        self.assertTrue((self.control/(DB+'-wal')).exists())
        path=queue(self.control,self.drive)
        self.assertFalse(path.exists())
        dest,warning=activate(self.control)
        self.assertEqual(dest,self.drive/FOLDER)
        self.assertIsNone(warning)
        self.assertEqual(activate(self.control),(dest,None))
        self.assertTrue(self.database.is_file())
        self.assertEqual((dest/'phoronix'/'local.log').read_text(),'benchmark result')
        with connect(dest/DB) as copied:
            self.assertEqual(json.loads(copied.execute("SELECT payload FROM samples").fetchone()[0]),{'CPU °C':44})
            self.assertEqual(copied.execute("SELECT value FROM preferences WHERE key='retention_days'").fetchone(),(3,))
            self.assertEqual(copied.execute('SELECT label FROM captures').fetchone(),('game',))
            self.assertEqual(copied.execute('SELECT log FROM benchmark_runs').fetchone(),(str(dest/'phoronix'/'local.log'),))
        self.assertEqual(db.execute('SELECT log FROM benchmark_runs').fetchone(),(str(oldlog),))

    def test_conflict_and_cancel_leave_source_and_destination_alone(self):
        path=queue(self.control,self.drive)
        cancel(self.control)
        self.assertEqual(locations(self.control),(self.control,None))
        self.assertFalse(path.exists())
        queue(self.control,self.drive)
        path.mkdir()
        marker=path/'other_app';marker.touch()
        active,warning=activate(self.control)
        self.assertIn('No files were overwritten',warning)
        self.assertEqual(active,self.control)
        self.assertTrue(marker.exists())

    def test_missing_active_drive_does_not_start_a_second_empty_history(self):
        target=queue(self.control,self.drive)
        activate(self.control)
        target.rename(self.drive/'moved')
        with self.assertRaisesRegex(FileNotFoundError,'Reconnect the drive'):
            activate(self.control)
        self.assertFalse(target.exists())

    def test_gui_queues_and_cancels_folder_selection(self):
        with connect(self.database) as db:
            w=WindowFixture(self.control,db)
            with patch.object(QFileDialog,'getExistingDirectory',return_value=str(self.drive)),patch.object(QMessageBox,'question',return_value=QMessageBox.Yes):
                w.settings.change.click()
            new=self.drive/FOLDER
            self.assertIn(str(new),w.settings.path.text())
            self.assertEqual(locations(self.control),(self.control,new))
            self.assertFalse(new.exists())
            w.settings.undo.click()
            self.assertEqual(locations(self.control),(self.control,None))
            w.close()

    def test_size_only_oldest_first_and_saved_windows(self):
        from telemetry import database_usage,set_size_limit,trim_size,MIB,prune
        db=connect(self.database)
        self.addCleanup(db.close)
        w=WindowFixture(self.control,db)
        self.addCleanup(w.close)
        t=time.time()-12*86400
        payload={'sensor'*400:12}
        with db:
            db.execute("INSERT OR REPLACE INTO preferences VALUES('retention_days',0)")
            db.execute("INSERT INTO captures(label,start,end,status) VALUES('saved',?,?,'Complete')",(t,t+1))
            db.execute("INSERT INTO benchmark_runs(profile,started,ended,status,summary,log) VALUES('smallpt',?,?,'Complete','','')",(t+100,t+110))
            for i in range(4900):record(db,t+i,payload,1)
            db.execute('INSERT INTO process_context VALUES(?,?)',(t+4,'{}'))
            self.assertEqual(prune(db),0)
            set_size_limit(db,16)
            self.assertGreater(prune(db),0)
        self.assertLessEqual(database_usage(db)[0],16*MIB)
        kept={stamp for stamp, in db.execute('SELECT ts FROM samples')}
        self.assertTrue({t,t+1,t+60,t+100,t+150,t+4899}<=kept)
        self.assertFalse({t+2,t+59,t+151}&kept)
        self.assertEqual(db.execute('SELECT COUNT(*) FROM process_context').fetchone()[0],0)
        with db:
            for i in range(4900,5100):
                record(db,t+i,payload,1)
                trim_size(db,latest=t+i)
        self.assertLessEqual(database_usage(db)[0],16*MIB)
        self.assertEqual(db.execute('PRAGMA quick_check').fetchone()[0],'ok')

    def test_active_capture_over_target_survives_restart_and_age(self):
        from telemetry import database_usage,set_size_limit,trim_size,MIB,prune
        db=connect(self.database)
        self.addCleanup(db.close)
        w=WindowFixture(self.control,db)
        self.addCleanup(w.close)
        t=time.time()-10*86400
        with db:
            db.execute("INSERT INTO captures(label,start,end,status) VALUES('active',?,NULL,'Recording')",(t,))
            for i in range(4300):record(db,t+i,{'key'*800:42},1)
            record(db,t-100,{'previous':11})
            set_size_limit(db,16)
            self.assertEqual(prune(db),1)
            self.assertEqual(trim_size(db),0)
        prepare(self.database)
        self.assertGreater(database_usage(db)[0],16*MIB)
        self.assertEqual(db.execute('SELECT count(*) FROM samples').fetchone()[0],4300)
        w.settings.refresh_usage()
        self.assertIn('Above the saved limit',w.settings.usage.text())

    def test_limit_cancel_save_restore_and_reopen(self):
        from telemetry import size_limit,preferences
        with connect(self.database) as db:
            w=WindowFixture(self.control,db)
            s=w.settings
            self.assertTrue(s.cap.isChecked())
            self.assertTrue(s.mib.isEnabled())
            s.cap.setChecked(True)
            s.mib.setValue(512)
            s.auto.setChecked(False)
            with patch.object(QMessageBox,'question',return_value=QMessageBox.Cancel):s.save.click()
            self.assertEqual(size_limit(db),3072)
            self.assertEqual(preferences(db)['retention_days'],0)
            with patch.object(QMessageBox,'question',return_value=QMessageBox.Yes):s.save.click()
            self.assertEqual(size_limit(db),512)
            w.timer.stop();w.close()
        with connect(self.database) as db:
            w=WindowFixture(self.control,db)
            s=w.settings
            self.assertTrue(s.cap.isChecked())
            self.assertEqual(s.mib.value(),512)
            self.assertFalse(s.auto.isChecked())
            s.reset.click()
            with patch.object(QMessageBox,'question',return_value=QMessageBox.Yes):s.save.click()
            self.assertEqual(size_limit(db),3072)
            self.assertEqual(preferences(db)['retention_days'],0)
            w.close()

    def test_legacy_free_pages_reclaim_without_history_loss(self):
        from telemetry import database_usage,set_size_limit,trim_size
        db=connect(self.database)
        self.addCleanup(db.close)
        db.execute('PRAGMA auto_vacuum=NONE')
        db.execute('VACUUM')
        w=WindowFixture(self.control,db)
        self.addCleanup(w.close)
        with db:
            for i in range(4500):record(db,time.time()+i,{'test'*600:42},1)
            set_size_limit(db,16)
            trim_size(db)
        before=database_usage(db)
        self.assertGreater(before[1],before[0])
        count=db.execute('SELECT count(*) FROM samples').fetchone()
        w.toggle_record()
        with patch.object(QMessageBox,'question',return_value=QMessageBox.Yes):w.settings.compact()
        self.assertLess(database_usage(db)[1],before[1])
        self.assertEqual(db.execute('SELECT count(*) FROM samples').fetchone(),count)
        self.assertEqual(db.execute('PRAGMA quick_check').fetchone()[0],'ok')

def WindowFixture(control,db):
    global app
    app=QApplication.instance() or QApplication([])
    return Window(db,testing=True,control=control)

class UnlimitedHistoryTests(TestCase):
    def test_no_expiration_and_explicit_unlimited_survive_restart(self):
        from telemetry import size_limit, set_size_limit, preferences
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/DB
            prepare(path)
            with connect(path) as db:
                self.assertEqual(size_limit(db),3072)
                self.assertEqual(preferences(db)['retention_days'],0)
                record(db,time.time()-100*86400,{'CPU °C':53})
                set_size_limit(db,0)
            prepare(path)
            with connect(path) as db:
                self.assertEqual(size_limit(db),0)
                self.assertEqual(db.execute('SELECT count(*) FROM samples').fetchone()[0],1)
