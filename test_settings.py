# SPDX-License-Identifier: GPL-3.0-or-later
import time,unittest
from unittest.mock import patch
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialog,QDialogButtonBox,QDateTimeEdit,QMessageBox,QPushButton,QApplication
from test_capture import CaptureTests as WindowFixture
from telemetry import DAY, connect, prepare, preferences, prune, record, set_preferences

# Reuse the isolated database and GUI fixture without registering its tests here.
class SettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app=QApplication.instance() or QApplication([])
    setUp=WindowFixture.setUp
    tearDown=WindowFixture.tearDown

    def test_custom_cleanup_and_saved_records(self):
        s=self.win.settings
        now=time.time()
        stamps=[now-i*DAY for i in (6,5,4,2,1)]
        with self.db:
            for ts in stamps:record(self.db,ts,{'CPU °C':42})
            self.db.execute("INSERT INTO captures(label,start,end,status) VALUES('saved',?,?,'Complete')",(stamps[0]-1,stamps[0]+1))
            self.db.execute("INSERT INTO benchmark_runs(profile,started,ended,status,summary,log) VALUES('smallpt',?,?,'Complete','','')",(stamps[1],stamps[1]+2))
        s.auto.setChecked(True);s.days.setValue(3)
        with patch.object(QMessageBox,'question',return_value=QMessageBox.Cancel):s.save.click()
        self.assertEqual(preferences(self.db)['retention_days'],0)
        self.assertEqual(self.db.execute('SELECT count(*) FROM samples').fetchone()[0],5)
        with patch.object(QMessageBox,'question',return_value=QMessageBox.Yes):s.save.click()
        self.assertEqual(preferences(self.db)['retention_days'],3)
        self.assertEqual([t for t, in self.db.execute('SELECT ts FROM samples ORDER BY ts')],stamps[:2]+stamps[3:])
        with patch.object(QMessageBox,'question',return_value=QMessageBox.Cancel):s.clear.click()
        self.assertEqual(self.db.execute('SELECT count(*) FROM samples').fetchone()[0],4)
        with patch.object(QMessageBox,'question',return_value=QMessageBox.Yes):s.clear.click()
        self.assertEqual([t for t, in self.db.execute('SELECT ts FROM samples ORDER BY ts')],stamps[:2])

    def test_retention_off_and_preference_persistence(self):
        s=self.win.settings
        s.auto.setChecked(False);s.cpu.setValue(0);s.spikes.setCurrentIndex(1);s.span.setCurrentIndex(2);s.save.click()
        dbfile=self.root/'history.sqlite3'
        with self.db:
            record(self.db,time.time()-370*DAY,{'CPU °C':45})
        prepare(dbfile)
        with connect(dbfile) as other:
            self.assertEqual(preferences(other),{'retention_days':0,'cpu_reference':0,'spike_sensitivity':1,'default_minutes':60})
            self.assertEqual(other.execute('SELECT COUNT(*) FROM samples').fetchone()[0],1)

    def test_range_can_jump_to_older_history(self):
        w=self.win
        old=time.time()-14*DAY
        with self.db:
            record(self.db,old,{'CPU °C':47})
            record(self.db,time.time(),{'CPU °C':35})
        w.show()
        def accept():
            box=self.app.activeModalWidget()
            self.assertIsInstance(box,QDialog)
            edit=box.findChild(QDateTimeEdit)
            edit.setDateTime(edit.minimumDateTime())
            box.accept()
        QTimer.singleShot(0,accept)
        jump=next(b for b in w.findChildren(QPushButton) if b.text()=='Go to date…')
        jump.click()
        self.assertFalse(w.live)
        self.assertAlmostEqual(w.end-w.span/2,old,places=2)
        self.assertEqual(w.graph.rows[0][0],old)

    def test_cleanup_uses_a_rolling_cutoff_at_startup(self):
        p=self.root/'history.sqlite3'
        with self.db:
            set_preferences(self.db,{'retention_days':3})
            record(self.db,time.time()-10*DAY,{'CPU °C':50})
            record(self.db,time.time()-2*DAY,{'CPU °C':40})
        prepare(p)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM samples').fetchone()[0],1)


class LocalChoicesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app=QApplication.instance() or QApplication([])
    setUp=WindowFixture.setUp
    tearDown=WindowFixture.tearDown

    def test_restart(self):
        from pulsebench import Window
        w=self.win
        w.pick.setCurrentIndex(2)
        w.capture.duration.setCurrentIndex(w.capture.duration.findData(-1))
        w.capture.custom.setValue(33)
        w.bench.profile.setCurrentIndex(1)
        w.bench.reps.setCurrentIndex(1)
        w.settings.cpu.setValue(51)
        w.settings.span.setCurrentIndex(2)
        w.settings.save.click()
        w.close()
        w.timer.stop()
        self.db.close()
        self.db=connect(self.root/'history.sqlite3')
        self.win=w=Window(self.db,testing=True)
        self.assertEqual((w.group,w.span,w.settings.cpu.value()),(2,3600,51))
        self.assertEqual((w.capture.duration.currentData(),w.capture.custom.value()),(-1,33))
        self.assertEqual((w.bench.profile.currentData(),w.bench.reps.currentData()),('c-ray',3))
        self.assertFalse(w.bench.busy() or w.capture.active)

    def test_names(self):
        from timeline_views import display_names
        k='GPU [0000:03:00.0] AMD 1002:7550 amdgpu [0000:03:00.0] temp2 (junction) °C'
        from unittest.mock import patch
        with patch('resources.models',return_value={}):
            self.assertEqual(display_names([k])[k],'GPU 03:00.0 temp2 (junction) °C')
        with patch('resources.models',return_value={'0000:03:00.0':'Radeon'}):
            self.assertEqual(display_names([k])[k],'Radeon temp2 (junction) °C')
        pair=['nvme [nvme0/'+c*12+'] temp1 °C' for c in 'ab']
        self.assertEqual(display_names(pair),{k:k for k in pair})
del WindowFixture

class SectionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    setUp=SettingsTests.setUp
    tearDown=SettingsTests.tearDown

    def test_sections_at_compact_size_and_calibration_entry(self):
        from calibration_ui import TemperatureCalibration
        w=self.win
        s=w.settings
        w.resize(650,620)
        w.tabs.setCurrentWidget(s)
        w.show()
        for i,title in enumerate(('General','Recording','Graphs','Alerts','Storage','Hardware & Privacy','Dependencies')):
            s.nav.setCurrentRow(i)
            self.app.processEvents()
            self.assertEqual(s.pages.currentIndex(),i)
            self.assertEqual(s.nav.item(i).text(),title)
            self.assertEqual(s.pages.currentWidget().horizontalScrollBar().maximum(),0)
        s.nav.setCurrentRow(1)
        with patch.object(TemperatureCalibration,'exec',return_value=0) as opening:
            s.calibrate.click()
            opening.assert_called_once()
            with patch.object(w.bench,'busy',return_value=True),patch.object(QMessageBox,'information') as blocked:
                s.calibrate.click()
                blocked.assert_called_once()
                opening.assert_called_once()
        s.open_sensors()
        self.assertIs(w.tabs.currentWidget(),w.timeline)
        self.assertTrue(w.panel.isVisible())

    def test_alert_groups_and_rearm(self):
        from unittest.mock import Mock
        s=self.win.settings
        self.assertEqual(s.limits,{})
        for name,box in s.thresholds.items():box.setValue(60)
        sample={'CPU Tctl °C':64,'CPU CCD °C':65,'GPU edge °C':60,
                'RAM chip °C':65,'nvme composite drive °C':70,'board sensor °C':99}
        with self.db:
            for i,data in enumerate((sample,sample,{},sample,{'CPU CCD °C':59},sample),1):
                record(self.db,i,data)
        s.check_alerts(1)
        self.assertFalse(s.triggered)
        s.save.click()
        with patch.object(self.win,'tray',Mock()) as tray:
            s.check_alerts(1)
            self.assertEqual(s.triggered,{'CPU','GPU','RAM','Drives'})
            self.assertIn('CPU CCD',s.last_notice.text())
            self.assertNotIn('board',s.last_notice.text())
            for i in range(1,6):s.check_alerts(i)
            tray.showMessage.assert_called_once()
            s.check_alerts(6)
            self.assertEqual(tray.showMessage.call_count,2)
            self.assertNotIn('GPU',s.last_notice.text())

    def test_alerts_catch_up_after_ui_delay(self):
        from unittest.mock import Mock
        s=self.win.settings
        s.thresholds['CPU'].setValue(80)
        s.save.click()
        with self.db:
            for i in range(1,141):
                record(self.db,i,{'CPU Tctl °C':87 if i in (2,3,130) else 55},1)
        with patch.object(self.win,'tray',Mock()) as tray:
            s.check_alerts(1)
            s.check_alerts(140)
            self.assertEqual(tray.showMessage.call_count,1)
            s.check_alerts(140)
            self.assertEqual(tray.showMessage.call_count,2)
            self.assertFalse(s.triggered)
            s.check_alerts(140)
            self.assertEqual(tray.showMessage.call_count,2)

    def test_run_interval_guard_and_game_defaults(self):
        import game_protection
        s=self.win.settings
        old=self.win.period
        s.interval.setCurrentIndex(s.interval.findData(1))
        s.protect_games.setChecked(False)
        with patch.object(self.win.bench,'busy',return_value=True):
            s.apply()
            self.assertFalse(s.apply_calibration(1))
            self.assertEqual(self.win.period,old)
            self.assertTrue(game_protection.automatic(self.db))
        with patch.object(self.win.capture,'active',True):
            s.apply()
            self.assertEqual(self.win.period,old)
        s.apply()
        self.assertFalse(game_protection.automatic(self.db))

    def test_new_options_survive_restart_and_restore(self):
        from pulsebench import Window
        from process_context import set_mode,policy,ALL
        s=self.win.settings
        s.tray_start.setChecked(False)
        s.tray_close.setChecked(False)
        s.thresholds['GPU'].setValue(71)
        with self.db:set_mode(self.db,ALL)
        s.save.click()
        self.win.timer.stop()
        self.win.close()
        self.db.close()
        self.db=connect(self.root/'history.sqlite3')
        self.win=Window(self.db,testing=True)
        s=self.win.settings
        self.assertFalse(s.start_hidden or s.keep_running)
        self.assertEqual(s.limits,{'GPU':71})
        s.reset.click()
        self.assertFalse(s.keep_running)
        s.save.click()
        self.assertTrue(s.keep_running and s.start_hidden)
        self.assertFalse(s.limits)
        self.assertEqual(policy(self.db)[0],ALL)

    def test_tray_close_obeys_applied_choice(self):
        from unittest.mock import Mock
        w=self.win
        s=w.settings
        event=Mock()
        with patch.object(w,'tray',Mock()),patch.object(w,'quit_cleanly') as quit_app:
            w.closeEvent(event)
            quit_app.assert_not_called()
            s.tray_close.setChecked(False)
            s.save.click()
            w.closeEvent(event)
            quit_app.assert_called_once()

    def test_calibration_updates_only_interval(self):
        from telemetry import recording_period
        s=self.win.settings
        s.days.setValue(1)
        s.cpu.setValue(63)
        self.assertTrue(s.apply_calibration(2))
        self.assertEqual(recording_period(self.db),2)
        self.assertEqual(self.win.period,2)
        self.assertEqual(self.win.ram_timer.interval(),2000)
        self.assertEqual(preferences(self.db)['retention_days'],0)
        self.assertEqual(preferences(self.db)['cpu_reference'],40)
        self.assertEqual(s.interval.currentData(),2)
        s.reset.click()
        self.assertEqual(recording_period(self.db),2)
        s.save.click()
        self.assertEqual(recording_period(self.db),20)
        s.interval.setCurrentIndex(s.interval.findData(5))
        s.save.click()
        self.assertEqual(recording_period(self.db),5)
