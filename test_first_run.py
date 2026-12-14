# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile
import unittest
from pathlib import Path
from PySide6.QtWidgets import QApplication
from pulsebench import Window, Collector, startup_default, report_to_installer
from telemetry import prepare, connect
import time

class FirstRun(unittest.TestCase):
    def test_fresh_and_existing_login_preferences(self):
        self.assertTrue(startup_default(False,False,False))
        self.assertFalse(startup_default(True,True,False))
        self.assertFalse(startup_default(False,True,False))
        self.assertTrue(startup_default(True,True,True))

    def test_confirmation_is_atomic_in_private_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/'status'
            self.assertTrue(report_to_installer(p,'saved'))
            self.assertEqual(p.read_text(),'saved')
            self.assertEqual(list(Path(temp).iterdir()),[p])
            self.assertFalse(report_to_installer(Path(temp)/'missing'/'status','saved'))

    def test_readiness_badge_never_claims_first_reading_before_commit(self):
        app=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'data';prepare(path);collector=Collector(path)
            with connect(path) as db:
                w=Window(db,collector,testing=True,control=Path(temp))
                self.assertEqual(w.update_recording_status(),'STARTING RECORDER')
                collector.last_saved_mono=time.monotonic();collector.last_saved=time.time()
                self.assertEqual(w.update_recording_status(),'NO READABLE SENSORS YET')
                collector.seen_readings=True
                self.assertEqual(w.update_recording_status(),'RECORDING')
                self.assertIn('Last saved:',w.badge.toolTip())
                collector.last_saved_mono-=60
                self.assertEqual(w.update_recording_status(),'WAITING FOR NEW DATA')
                collector.error='disk not writable'
                self.assertEqual(w.update_recording_status(),'RECORDING ERROR')
                self.assertIn('disk not writable',w.badge.toolTip())
                w.close()
