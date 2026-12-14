# SPDX-License-Identifier: GPL-3.0-or-later
"""Release regressions. All configuration writes are confined to temporary directories."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pulsebench as pb
from PySide6.QtWidgets import QApplication
from cooling_sync import load_policy, MONITOR
from process_context import policy, OFF
from telemetry import prepare, connect


class LoginSafety(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.folder = Path(root.name)
        self.entry = self.folder / 'io.pulsebench.Recorder.desktop'
        self.dest = self.folder / 'app' / 'PulseBench'
        directory = patch('pulsebench.integration_folder',return_value=self.folder)
        directory.start()
        self.addCleanup(directory.stop)

    def test_links_and_directories_untouched(self):
        other = self.folder / 'other'
        other.write_text('preserve')
        self.entry.symlink_to(other)
        for on in (True,False):
            with self.assertRaises(OSError):
                pb.write_autostart(on,self.dest)
        self.assertEqual(other.read_text(),'preserve')
        self.assertTrue(self.entry.is_symlink())
        self.entry.unlink()
        self.entry.mkdir()
        with self.assertRaises(OSError):
            pb.write_autostart(True,self.dest)

    def test_failed_write_preserves_original_entry(self):
        self.entry.write_text('unchanged')
        with patch('pulsebench.os.replace',side_effect=OSError('simulated failure')):
            with self.assertRaises(OSError):
                pb.write_autostart(True,self.dest)
        self.assertEqual(self.entry.read_text(),'unchanged')
        self.assertEqual(list(self.folder.iterdir()),[self.entry])

    def test_installed_login_never_reinstalls(self):
        with patch('pulsebench.install_paths',return_value=(self.folder,self.dest)), \
             patch('pulsebench.sys.frozen',True,create=True), \
             patch('pulsebench.sys.executable',str(self.dest)), \
             patch('pulsebench.install_per_user') as install:
            pb.set_autostart(True)
            self.assertTrue(pb.startup_state()[0])
            pb.set_autostart(False)
            self.assertFalse(self.entry.exists())
            install.assert_not_called()


class OptionalComponents(unittest.TestCase):
    def test_missing_files_and_restricted_startup_do_not_block_monitoring(self):
        app=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            prepare(root/'test.db')
            db=connect(root/'test.db')
            try:
                with patch('pulsebench.startup_state',return_value=(False,False)), \
                     patch('bench_ui.bundle_dir',return_value=root), \
                     patch('bench_ui.probe_path',return_value=root/'missing'):
                    w=pb.Window(db,testing=True,control=root,data_base=root)
                    try:
                        w.timer.stop()
                        self.assertFalse(w.startup.isEnabled())
                        self.assertFalse(w.bench.catalog_btn.isEnabled())
                        self.assertFalse(w.bench.run_btn.isEnabled())
                        self.assertFalse(w.bench.busy())
                        self.assertEqual(load_policy(db),MONITOR)
                        self.assertEqual(policy(db)[0],OFF)
                        w.bench.profile.setCurrentIndex(w.bench.profile.findData('memory'))
                        self.assertFalse(w.bench.run_btn.isEnabled())
                        self.assertIn('build_probes',w.bench.desc.text())
                        app.processEvents()
                    finally:
                        w.close()
            finally:
                db.close()
