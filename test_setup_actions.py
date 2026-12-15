# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication,QCheckBox,QDialogButtonBox
from PySide6.QtCore import QTimer
import setup_actions as sa
import telemetry as tm
import cooling_sync as cs
from process_context import policy,OFF,NETWORK
from pulsebench import Window
from cooling_sync_ui import CoolingSettings
from hardware_setup import Setup

class Actions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base=Path(temp.name)
        tm.prepare(base/'db')
        self.db=tm.connect(base/'db')
        self.addCleanup(self.db.close)
        self.w=Window(self.db,testing=True,control=base,data_base=base)
        self.w.timer.stop()
        self.addCleanup(self.w.close)

    def test_check_then_decline(self):
        with patch('setup_actions.confirm',return_value=False) as confirm,patch('setup_actions.QProcess') as proc:
            self.assertEqual(sa.check(self.w)['network'][0][2],sa.local_network)
            self.w.gaming.reload()
            confirm.assert_not_called()
            self.assertFalse(sa.offer_missing(self.w,self.w,'network'))
            confirm.assert_called_once()
            self.assertEqual(policy(self.db)[0],OFF)
            proc.assert_not_called()

    def test_approved_only_changes_selection(self):
        with patch('setup_actions.confirm',return_value=True) as confirm,patch('setup_actions.QProcess') as proc:
            self.assertTrue(sa.offer_missing(self.w,self.w,'network'))
            self.assertEqual(policy(self.db)[0],NETWORK)
            self.assertEqual(tm.recording_period(self.db),tm.PERIOD)
            self.assertEqual(cs.load_policy(self.db),cs.MONITOR)
            confirm.assert_called_once()
            proc.assert_not_called()

    def test_decline_wizard_and_controller(self):
        with patch('setup_actions.confirm',return_value=False):
            wizard=Setup(self.w)
            wizard.quick_interval.setChecked(True)
            wizard.quick_network.setChecked(True)
            wizard.quick.click()
            self.assertEqual(policy(self.db)[0],OFF)
            self.assertEqual(tm.recording_period(self.db),tm.PERIOD)
            dialog=CoolingSettings(self.w)
            dialog.mode.setCurrentIndex(dialog.mode.findData(cs.MANUAL))
            self.assertEqual(cs.load_policy(self.db),cs.MONITOR)
            self.assertFalse(dialog.manual())

    def test_os_never_starts_on_rejection(self):
        with patch('setup_actions.confirm',return_value=False),patch('setup_actions.QProcess') as process:
            for action in (sa.controller(False),sa.rgb_action(True),sa.controller(True)):
                self.assertFalse(sa.run_action(self.w,action))
            process.assert_not_called()
        with self.assertRaises(ValueError):sa.package('anything')
        with self.assertRaises(ValueError):sa.helper_action(Path('/no-such-helper'))

    def test_consent_is_opt_in(self):
        states=[]
        def inspect():
            d=QApplication.activeModalWidget()
            box=d.findChild(QDialogButtonBox)
            yes=next(b for b in box.buttons() if b.text()=='Apply changes')
            states.append(yes.isEnabled())
            d.findChild(QCheckBox).click()
            states.append(yes.isEnabled())
            d.reject()
        QTimer.singleShot(1,inspect)
        self.assertFalse(sa.confirm(self.w,'Read only fixture','No command runs here',True))
        self.assertEqual(states,[False,True])

    def test_packaged_hashes(self):
        helper=Path('net-accounting')
        if not (helper/'traffic').exists():self.skipTest('Compiled optional helper absent')
        a=sa.helper_action(helper)
        self.assertTrue(a.admin)
        self.assertTrue(a.payload)
        compile(a.command[-1],'helper','exec')
        self.assertNotIn('install.sh',a.command[-1])

    def test_dependencies_and_revoke(self):
        s=self.w.settings
        with patch('setup_actions.confirm',return_value=False) as confirm,patch('setup_actions.QProcess') as proc:
            s.nav.setCurrentRow(s.dependencies_index)
            confirm.assert_not_called()
            self.assertIn('Recording off',s.dependencies['traffic'][0].text())
            self.assertFalse(sa.revoke_helper(s,self.w))
            self.assertTrue(confirm.call_args.args[-1])
            proc.assert_not_called()
        with patch('setup_actions.confirm',return_value=True):
            s.dependencies['traffic'][1].itemAt(1).widget().click()
            self.assertEqual(policy(self.db)[0],NETWORK)
            self.db.execute("INSERT INTO process_context VALUES (1,'{}')")
            s.dependencies['traffic'][1].itemAt(1).widget().click()
            self.assertEqual(policy(self.db)[0],OFF)
            self.assertIn('previous history retained',s.dependencies['traffic'][0].text())
            cs.save_policy(self.db,cs.MANUAL)
            s.refresh_dependencies()
            s.dependencies['controller'][1].itemAt(0).widget().click()
            self.assertEqual(cs.load_policy(self.db),cs.MONITOR)

    def test_inactive_helper_at_boot(self):
        with patch('guided.network_socket',return_value=False),patch('resources.host',side_effect=[
            'ActiveState=inactive\nUnitFileState=enabled','ActiveState=inactive',
            'ActiveState=inactive\nUnitFileState=disabled','ActiveState=inactive']):
            self.assertEqual(sa.helper_status()[1:],(True,False))
            self.assertEqual(sa.helper_status()[1:],(False,True))

    def test_monitor_only_ignores_unused_features(self):
        import guided
        self.w.startup.blockSignals(True)
        self.w.startup.setChecked(False)
        self.w.startup.blockSignals(False)
        with patch('guided.frame_status',return_value=(False,False,'Native Steam missing.')):
            self.assertEqual(guided.health(self.w),[])
        with patch('guided.frame_status',return_value=(True,False,'Native Steam missing.')):
            self.assertIn('Native Steam missing.',guided.health(self.w))
        with patch('guided.frame_status',return_value=(True,True,'Unsupported Steam configuration.')),patch('guided.mango',return_value=True):
            self.assertIn('Unsupported Steam',sa.game_needs(self.w)[0][1])

    def test_network_health_reports_recent_idle_and_failed_without_activation(self):
        import guided,time,json
        from process_context import set_mode
        set_mode(self.db,NETWORK)
        now=time.time()
        def add(t,partial=False):
            self.db.execute('INSERT INTO process_context VALUES (?,?)',(t,json.dumps({
                'network_seconds':1,'network_partial':partial,'network_protocols':[]})))
        add(now-7200)
        add(now-5,True)
        service='inactive'
        def host(*args):
            return ('ActiveState=active\nUnitFileState=enabled' if args[2].endswith('.socket')
                    else 'ActiveState='+service)
        with patch('guided.network_socket',return_value=True),patch('resources.host',side_effect=host),patch('app_traffic.snapshot') as snap:
            idle=sa.network_status(self.w)
            self.assertIn('service idle',idle.text)
            self.assertIn('UDP unverified',idle.text)
            self.assertFalse(idle.problem)
            service='active'
            add(now-1)
            self.assertTrue(sa.network_status(self.w).recent)
            service='failed'
            self.w.readiness=state=sa.check(self.w)
            self.assertFalse(state['helper'].recent)
            self.assertIn('service failed',state['helper'].text)
            self.assertIn('Verify helper',state['network'][0][0])
            self.assertTrue(any('UDP helper failed' in s for s in guided.health(self.w)))
            self.w.settings.refresh_dependencies()
            self.assertIn('service failed',self.w.settings.dependencies['helper'][0].text())
            snap.assert_not_called()

    def test_launcher_custom_and_default_state_lock(self):
        import subprocess
        wrapper=Path('pulsebench-game').read_text().replace('/usr/bin/systemd-run',"printf '%s\\n'")
        self.assertNotIn('systemd-run',wrapper)
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp)
            config=home/'.config/pulsebench'
            config.mkdir(parents=True)
            (config/'record-frames').touch()
            (config/'recorder').touch(mode=0o700)
            for state in (home/'.local/state',home/'custom state'):
                env={'HOME':tmp,'PATH':'/usr/bin'}
                if state.name=='custom state':env['XDG_STATE_HOME']=str(state)
                result=subprocess.run(['/usr/bin/bash','-c',wrapper,'launcher','123','/usr/bin/true'],
                    env=env,capture_output=True,text=True,check=True)
                self.assertTrue((state/'pulsebench/instance.lock').is_file())
                self.assertIn('--setenv=XDG_STATE_HOME='+str(state),result.stdout.splitlines())

    def test_steam_review_new_games_old_launcher_and_untouched_custom_options(self):
        import guided,steam_frames as steam,hashlib,sys
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp)
            vdf=home/'userdata/1/config/localconfig.vdf'
            vdf.parent.mkdir(parents=True)
            config=home/'config'
            config.mkdir()
            flag=config/'record-frames'
            flag.touch()
            dest=home/'app/PulseBench'
            (dest.parent/'source').mkdir(parents=True)
            dest.touch(mode=0o700)
            (config/'recorder').symlink_to(dest)
            (dest.parent/'source/pulsebench-game').write_bytes(b'new wrapper')
            launcher=home/'launcher'
            old=b'old wrapper'
            launcher.write_bytes(old)
            launcher.chmod(0o700)
            games={'11':'Existing','22':'New title','33':'Personal setup'}
            with patch.multiple(steam,home=home,steam=home,config=config,launcher=launcher,
                                PREVIOUS_LAUNCHER=hashlib.sha256(old).hexdigest()), \
                 patch('steam_frames.installed',return_value=games),patch('auto_frames.switch',return_value=flag), \
                 patch.object(sys,'frozen',True,create=True),patch.object(sys,'executable',str(dest)), \
                 patch('pulsebench.install_paths',return_value=(dest.parent,dest)),patch('guided.mango',return_value=True), \
                 patch('guided.QMessageBox.information'),patch('guided.QMessageBox.warning') as warning:
                empty='\t'*4+'"apps"\n'+'\t'*4+'{\n'+'\t'*4+'}\n'
                original=steam.update(empty,['11','33']).replace(str(launcher)+' 33','CUSTOM')
                vdf.write_text(original)
                state=sa.check(self.w)
                self.assertIn('1 of 3',state['game_summary'])
                self.assertIn('1 to review',state['game_summary'])
                self.assertIn('launcher update',state['game_summary'])
                self.assertIn('Review Steam',state['games'][0][0])
                with patch('setup_actions.confirm',return_value=False) as confirm:
                    self.assertFalse(sa.local_frames(self.w,self.w))
                    preview=confirm.call_args.args[2]
                    self.assertIn('New title',preview)
                    self.assertIn('Personal setup · Custom launch options preserved',preview)
                    self.assertIn('Replace the previous',preview)
                self.assertEqual(launcher.read_bytes(),old)
                self.assertEqual(vdf.read_text(),original)
                self.assertFalse(list(config.glob('*.bak')))
                with patch('setup_actions.confirm',return_value=True) as confirm:
                    launcher.write_bytes(b'custom wrapper')
                    guided.configure(self.w,self.w)
                    confirm.assert_not_called()
                    warning.assert_called_once()
                    self.assertEqual(launcher.read_bytes(),b'custom wrapper')
                    self.assertEqual(vdf.read_text(),original)
                    launcher.write_bytes(old)
                    self.assertTrue(guided.configure(self.w,self.w))
                    self.assertEqual(launcher.read_bytes(),b'new wrapper')
                    self.assertEqual(vdf.read_text(),steam.update(original,['22']))
                    self.assertIn('2 of 3',guided.game_coverage().summary)
                    self.assertEqual(sa.game_needs(self.w),[])
                    self.assertTrue(guided.remove_launchers(self.w,self.w))
                    self.assertEqual(vdf.read_text(),steam.update(original,['11'],True))

    def test_revoke_command_scope(self):
        import os,subprocess
        with patch.dict(os.environ,{'PKEXEC_UID':'1234'}),patch('os.geteuid',return_value=0),patch('subprocess.run') as run:
            run.return_value.returncode=0
            with self.assertRaises(SystemExit) as result:exec(sa.REVOKE,{})
            self.assertEqual(result.exception.code,0)
            self.assertEqual([call.args[0][1:] for call in run.call_args_list],[
                ['disable','--now','pulsebench-traffic@1234.socket'],['stop','pulsebench-traffic@1234.service']])

    def test_disconnect_steam(self):
        import guided,steam_frames as steam
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp)
            config=home/'config'
            config.mkdir()
            flag=config/'record-frames'
            flag.touch()
            vdf=home/'userdata/1/config/localconfig.vdf'
            vdf.parent.mkdir(parents=True)
            with patch.multiple(steam,home=home,steam=home,config=config,launcher=home/'launcher'),patch('auto_frames.switch',return_value=flag):
                text='\t'*4+'"apps"\n'+'\t'*4+'{\n'+'\t'*4+'}\n'
                text=steam.update(text,['12','34']).replace(str(steam.launcher)+' 34','CUSTOM')
                vdf.write_text(text)
                with patch('setup_actions.confirm',return_value=False):
                    self.assertFalse(guided.remove_launchers(self.w,self.w))
                self.assertEqual(vdf.read_text(),text)
                with patch('setup_actions.confirm',return_value=True):
                    self.assertTrue(guided.remove_launchers(self.w,self.w))
                self.assertEqual(vdf.read_text(),steam.update(text,['12'],True))
                self.assertEqual(next(config.glob('*.bak')).read_text(),text)
                self.assertFalse(flag.exists())
                self.assertTrue((config/'disconnected').exists())

    def test_source_gates_registration_and_upgrades(self):
        with patch('guided.installed_app',return_value=False),patch('guided.mango',return_value=False),patch('setup_actions.package') as pkg:
            w=self.w
            w.startup.blockSignals(True)
            w.startup.setChecked(False)
            w.startup.blockSignals(False)
            wizard=Setup(w)
            self.assertFalse(wizard.quick_login.isEnabled())
            with self.assertRaisesRegex(ValueError,'Install PulseBench'):
                sa.local_frames(w,w)
            pkg.assert_not_called()
            wizard.quick_login.setChecked(True)
            wizard.quick_interval.setChecked(True)
            wizard.quick_network.setChecked(True)
            with patch('guided.QMessageBox.warning') as warn:wizard.quick.click()
            warn.assert_called_once()
            self.assertEqual(w.period,tm.PERIOD)
            self.assertEqual(policy(w.db)[0],OFF)

    def test_startup_failure_rolls_back_setup(self):
        import sqlite3
        w=self.w
        w.startup.blockSignals(True)
        w.startup.setChecked(False)
        w.startup.blockSignals(False)
        w.startup.setEnabled(True)
        with patch('guided.installed_app',return_value=True),patch('setup_actions.confirm',return_value=True),patch('guided.QMessageBox.warning'):
            wizard=Setup(w)
            wizard.quick_login.setChecked(True)
            wizard.quick_interval.setChecked(True)
            wizard.quick_network.setChecked(True)
            with patch('pulsebench.set_autostart',side_effect=OSError('Read-only startup folder')):
                wizard.quick.click()
            self.assertEqual(w.period,tm.PERIOD)
            self.assertEqual(policy(w.db)[0],OFF)
            self.assertFalse(w.startup.isChecked())
            with patch('pulsebench.set_autostart') as login,patch('hardware_profiles.save',side_effect=sqlite3.Error('Full disk')):
                wizard.quick.click()
                self.assertEqual([c.args[0] for c in login.call_args_list],[True,False])
            self.assertEqual(tm.recording_period(w.db),tm.PERIOD)
            self.assertEqual(policy(w.db)[0],OFF)
            self.assertFalse(w.startup.isChecked())

    def test_game_config_access_error(self):
        import guided
        with patch('auto_frames.switch',side_effect=PermissionError('Config unavailable')):
            self.assertIn('inaccessible',guided.frame_status()[2])
            self.w.settings.refresh_dependencies()
            self.assertIn('inaccessible',self.w.settings.dependencies['games'][0].text())
            sa.check(self.w)
            Setup(self.w)

    def test_optional_helper_preflight_and_verify(self):
        w=self.w
        with patch('guided.network_socket',return_value=False),patch('setup_actions.helper_problem',return_value='Missing cgroup'),patch('setup_actions.run_action') as launch:
            with self.assertRaisesRegex(ValueError,'Missing cgroup'):sa.install_helper(w,w)
            launch.assert_not_called()
        with patch('guided.network_socket',return_value=True),patch('resources.host',side_effect=[
            'ActiveState=active\nUnitFileState=enabled','ActiveState=failed']):
            self.assertIn('service failed',sa.helper_status()[0])
            with patch('app_traffic.snapshot',side_effect=OSError('No reply')) as snap:
                with patch('setup_actions.confirm',return_value=False):self.assertFalse(sa.install_helper(w,w))
                snap.assert_not_called()
                with patch('setup_actions.confirm',return_value=True),self.assertRaisesRegex(ValueError,'unverified'):
                    sa.install_helper(w,w)
        with patch('guided.network_socket',side_effect=[False,True]),patch('setup_actions.helper_problem',return_value=''),patch('setup_actions.enable_action'),patch('setup_actions.run_action',return_value=True),patch('app_traffic.snapshot',return_value=(1,{})) as snap,patch('setup_actions.QMessageBox.information'):
            self.assertTrue(sa.install_helper(w,w))
            snap.assert_called_once()
        self.assertEqual(policy(w.db)[0],OFF)

    def test_steam_new_block_reversible_and_safe(self):
        import guided,steam_frames as steam,os,sys
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp)
            config=home/'config'
            vdf=home/'userdata/1/config/localconfig.vdf'
            vdf.parent.mkdir(parents=True)
            dest=home/'app/PulseBench'
            (dest.parent/'source').mkdir(parents=True)
            dest.touch()
            (dest.parent/'source/pulsebench-game').write_text('fixture')
            original='\t'*4+'"apps"\n'+'\t'*4+'{\n'+'\t'*5+'"12"\n'+'\t'*5+'{\n'+'\t'*5+'}\n'+'\t'*4+'}\n'
            real=home/'local.vdf'
            real.write_text(original)
            vdf.symlink_to(real)
            with patch.multiple(steam,home=home,steam=home,config=config,launcher=home/'launcher'),patch('auto_frames.switch',return_value=config/'record-frames'),patch('steam_frames.installed',return_value={'12':'Existing','34':'New'}),patch.object(sys,'frozen',True,create=True),patch.object(sys,'executable',str(dest)),patch('pulsebench.install_paths',return_value=(dest.parent,dest)),patch('guided.mango',return_value=True),patch('setup_actions.confirm',return_value=True),patch('guided.QMessageBox.information'),patch('guided.QMessageBox.warning') as warning:
                guided.configure(self.w,self.w)
                warning.assert_called_once()
                self.assertTrue(vdf.is_symlink())
                vdf.unlink()
                vdf.write_text(original)
                replace=os.replace
                def fail_final_step(a,b):
                    if b==vdf:raise OSError('Simulate a late failure')
                    return replace(a,b)
                with patch('os.replace',side_effect=fail_final_step):guided.configure(self.w,self.w)
                self.assertEqual(vdf.read_text(),original)
                self.assertFalse(steam.launcher.exists())
                self.assertFalse((config/'record-frames').exists())
                self.assertFalse((config/'recorder').is_symlink())
                guided.configure(self.w,self.w)
                self.assertEqual(vdf.read_text().count('%command%'),2)
                self.assertTrue(guided.remove_launchers(self.w,self.w))
                self.assertEqual(vdf.read_text(),original)
