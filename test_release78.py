# SPDX-License-Identifier: GPL-3.0-or-later
"""Release regressions. All configuration writes are confined to temporary directories."""
import errno
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch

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


class InstallerRollback(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=self.root=Path(tmp.name)
        src=root/'bundle'
        (src/'_internal').mkdir(parents=True)
        (src/'benchmark').mkdir()
        (src/'PulseBench').write_text('new binary')
        (src/'_internal'/'library').write_text('new dependency')
        (src/'_internal'/'link').symlink_to('library')
        for mock in (patch.dict(os.environ,HOME=str(root),XDG_DATA_HOME=str(root/'data'),
                                XDG_CONFIG_HOME=str(root/'config'),XDG_STATE_HOME=str(root/'state')),
                     patch('pulsebench.sys.executable',str(src/'PulseBench')),
                     patch('pulsebench.sys.frozen',True,create=True)):
            mock.start()
            self.addCleanup(mock.stop)
        base,self.dest=pb.install_paths()
        self.image=base/'icons/hicolor/scalable/apps/io.pulsebench.Recorder.svg'
        self.desktop=base/'applications/io.pulsebench.Recorder.desktop'
        self.login=pb.integration_folder()/'io.pulsebench.Recorder.desktop'
        self.seen=pb.state_dir()/'seen'
        self.files=[self.dest,self.image,self.desktop,self.login]
        for path in [*self.files,self.seen]:path.parent.mkdir(parents=True,exist_ok=True)

    def seed(self):
        for i,path in enumerate(self.files):
            path.write_text(f'original {i}')
            path.chmod(0o640)
        (self.dest.parent/'alias').symlink_to('PulseBench')

    def assert_original(self):
        for i,path in enumerate(self.files):
            self.assertEqual(path.read_text(),f'original {i}')
            self.assertEqual(path.stat().st_mode&0o777,0o640)
        self.assertTrue((self.dest.parent/'alias').is_symlink())
        self.assertFalse(self.seen.exists())
        self.assertFalse(list(self.root.rglob('.install-*')))

    def test_each_published_entry_restores_the_whole_install(self):
        self.seed()
        replace,link=os.replace,os.link
        for failed in (self.dest.parent,self.image,self.desktop,self.login,self.seen):
            operation=replace if failed==self.dest.parent else link
            def fail(src,dst,**kwargs):
                if src.name=='new' and dst==failed:raise OSError('no space')
                operation(src,dst,**kwargs)
            with self.subTest(path=failed),patch('pulsebench.os.'+operation.__name__,side_effect=fail):
                with self.assertRaisesRegex(OSError,'no space'):pb.install_per_user(True)
                self.assert_original()

    def test_failure_to_launch_or_early_exit_restores_upgrade(self):
        self.seed()
        app=QApplication.instance() or QApplication([])
        for launch in [OSError('cannot execute'),Mock(poll=Mock(return_value=1))]:
            with patch('pulsebench.subprocess.Popen',side_effect=[launch]):
                self.assertEqual(pb.installer(app,test_click=True),1)
                self.assert_original()

    def test_initial_install_rollback_leaves_no_entries(self):
        self.dest.parent.rmdir()
        batch=pb._InstallTransaction()
        pb.install_per_user(True,batch)
        self.assertTrue(all(p.is_file() for p in self.files))
        self.assertIn('rolled back',pb._failed_launch(batch,pb.state_dir(),None))
        self.assertFalse(any(p.exists() for p in [*self.files,self.dest.parent,self.seen]))

    def test_login_removal_rolls_back_and_contention_does_not_replace_app(self):
        self.seed()
        batch=pb._InstallTransaction()
        pb.install_per_user(False,batch)
        self.assertFalse(self.login.exists())
        with self.assertRaisesRegex(RuntimeError,'in progress'):pb.install_per_user(True)
        batch.finish(rollback=True)
        self.assert_original()

    def test_rollback_without_hardlink_support(self):
        self.seed()
        batch=pb._InstallTransaction()
        with patch('pulsebench.os.link',side_effect=OSError(errno.EOPNOTSUPP,'unsupported')):
            pb.install_per_user(True,batch)
            batch.finish(rollback=True)
        self.assert_original()

    def test_unrelated_directory_is_not_replaced(self):
        other=self.dest.parent/'other'
        other.write_text('unrelated file')
        with self.assertRaises(OSError):pb.install_per_user(True)
        self.assertEqual(other.read_text(),'unrelated file')
        self.assertFalse(self.dest.exists())

    def test_noneditable_login_stays_linked_and_success_discards_backups(self):
        self.seed()
        self.login.unlink()
        self.login.symlink_to('missing')
        self.seen.write_text('existing marker')
        self.assertEqual(pb.install_per_user(None),self.dest)
        self.assertTrue(self.login.is_symlink())
        self.assertEqual(self.seen.read_text(),'existing marker')
        self.assertEqual(self.dest.read_text(),'new binary')
        self.assertTrue((self.dest.parent/'_internal/link').is_symlink())
        self.assertFalse(list(self.root.rglob('.install-*')))

    def test_unexpected_symlinks_are_never_followed(self):
        self.seed()
        other=self.root/'external'
        other.write_text('unrelated')
        for path in self.files:
            with self.subTest(path=path):
                path.unlink()
                path.symlink_to(other)
                with self.assertRaises(OSError):pb.install_per_user(True)
                self.assertEqual(other.read_text(),'unrelated')
                self.assertTrue(path.is_symlink())
                path.unlink()
                path.write_text('restored')
                self.assertFalse(list(self.root.rglob('.install-*')))

    def test_rollback_leaves_concurrent_edits_and_their_backup(self):
        self.seed()
        batch=pb._InstallTransaction()
        pb.install_per_user(True,batch)
        self.desktop.write_text('edited outside the installer')
        note=pb._failed_launch(batch,pb.state_dir(),None)
        self.assertIn('recovery files',note)
        self.assertEqual(self.desktop.read_text(),'edited outside the installer')
        self.assertEqual(next(self.desktop.parent.glob('.install-*/previous')).read_text(),'original 2')
        self.assertEqual(self.dest.read_text(),'original 0')

    def test_concurrent_link_during_publication_is_not_overwritten(self):
        self.seed()
        link=os.link
        def create_link(src,dst,**kwargs):
            if src.name=='new' and dst==self.desktop:dst.symlink_to('external')
            link(src,dst,**kwargs)
        with patch('pulsebench.os.link',side_effect=create_link):
            with self.assertRaisesRegex(RuntimeError,'recovery files'):pb.install_per_user(True)
        self.assertTrue(self.desktop.is_symlink())
        self.assertEqual(next(self.desktop.parent.glob('.install-*/previous')).read_text(),'original 2')
        self.assertEqual(self.dest.read_text(),'original 0')

    def test_confirmed_launch_commits_pending_upgrade(self):
        self.seed()
        app=QApplication.instance() or QApplication([])
        def launch(args,**kwargs):
            self.assertEqual(next(self.dest.parent.parent.glob('.install-*/previous/PulseBench')).read_text(),'original 0')
            self.assertTrue(pb.report_to_installer(args[-1],'saved'))
            return Mock(poll=Mock(return_value=0))
        with patch('pulsebench.subprocess.Popen',side_effect=launch):
            self.assertEqual(pb.installer(app,test_click=True),0)
        self.assertEqual(self.dest.read_text(),'new binary')
        self.assertFalse(list(self.root.rglob('.install-*')))

    def test_running_recorder_prevents_failed_launch_rollback(self):
        self.seed()
        for live in (True,False):
            batch=pb._InstallTransaction()
            pb.install_per_user(True,batch)
            child=Mock(poll=Mock(return_value=None if live else 1))
            with pb._installer_lock(pb.state_dir()):
                note=pb._failed_launch(batch,pb.state_dir(),child)
            self.assertIn('Previous files kept',note)
            self.assertEqual(self.dest.read_text(),'new binary')
            self.assertIsNone(batch.lock)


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
