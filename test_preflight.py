# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
from tempfile import TemporaryDirectory
import io,unittest,zipfile
from unittest.mock import patch
from benchmarks import bundle_dir
from preflight import read_archive,requirements,check,remove,installed,stage,Report

BASE=bundle_dir()
TEST=b'<PhoronixTestSuite><TestProfile><SupportedPlatforms>Linux</SupportedPlatforms><EnvironmentSize>1</EnvironmentSize></TestProfile></PhoronixTestSuite>'
SUITE=b'<PhoronixTestSuite><SuiteInformation/><Execute><Test>pts/test</Test></Execute></PhoronixTestSuite>'
DOWNLOAD=b'<PhoronixTestSuite><Downloads><Package><URL>https://example.invalid/do-not-fetch</URL><FileSize>12000</FileSize></Package></Downloads></PhoronixTestSuite>'

class SafeTests(unittest.TestCase):
    def test_bad_archive_layout_rejected(self):
        mem=io.BytesIO()
        with zipfile.ZipFile(mem,'w') as z:
            z.writestr('test-definition.xml',TEST)
            z.writestr('../escape.sh','exit 1')
        with self.assertRaises(ValueError):read_archive(mem.getvalue(),'test-definition.xml')
    def test_platform_arch_gate_and_requirements(self):
        x=TEST.replace(b'Linux',b'Windows').replace(b'</TestProfile>',b'<SupportedArchitectures>aarch64</SupportedArchitectures></TestProfile>')
        with TemporaryDirectory() as d, patch('preflight.platform.machine',return_value='x86_64'):
            r=check('pts/test-1.0','Test',BASE,Path(d),[],lambda ident,k:{'test-definition.xml':x})
            self.assertEqual(r.checked,1)
            self.assertFalse(r.allowed)
            self.assertTrue(any('supported CPU' in n for n in r.issues))
        missing,unknown=requirements({'driver','other'},{'driver':{'FileCheck':'loader, executable OR substitute'}},
                                     {'driver':{'PackageName':'example-driver'}},lambda x:x=='loader')
        self.assertIn('driver: executable OR substitute',missing[0])
        self.assertEqual(unknown,['other'])
    def test_metadata_only_does_not_run_scripts_and_pins_suite(self):
        def fetch(i,k):
            return {'suite-definition.xml':SUITE} if k=='Suite' else {
                'test-definition.xml':TEST,'downloads.xml':DOWNLOAD,'support-check.sh':b'echo DO_NOT_RUN;exit 2'}
        rows=[('pts/test-1.0','Example','CPU','Test','',True)]
        with TemporaryDirectory() as d:
            p=Path(d)
            r=check('pts/suite-1.0','Suite',BASE,p,rows,fetch)
            self.assertTrue(r.allowed,r.issues)
            self.assertEqual(r.downloads,12000)
            self.assertEqual(list(p.iterdir()),[])
            self.assertTrue(any('additional check' in n for n in r.unknown))
            stage(r,p)
            self.assertIn('pts/test-1.0',(p/'test-suites/pts/suite-1.0/suite-definition.xml').read_text())
    def test_removes_only_selected_installed_files_and_rejects_links(self):
        with TemporaryDirectory() as d:
            root=Path(d)
            test=root/'installed-tests/pts/test-1.0';test.mkdir(parents=True)
            (test/'.hidden').write_text('remove')
            sibling=test.with_name('sibling-1.0');sibling.mkdir()
            keep=[root/'test-results',root/'logs',root/'download-cache']
            for p in keep:p.mkdir()
            (test/'out').symlink_to(keep[0],target_is_directory=True)
            other=test.with_name('link-1.0');other.symlink_to(keep[1],target_is_directory=True)
            self.assertEqual(installed(root),['pts/sibling-1.0','pts/test-1.0'])
            with self.assertRaises(ValueError):remove(root,'pts/link-1.0')
            remove(root,'pts/test-1.0')
            self.assertFalse(test.exists())
            self.assertTrue(sibling.exists() and all(p.exists() for p in keep))
    def test_unknown_suite_dependency_fails_closed(self):
        with TemporaryDirectory() as d:
            r=check('pts/suite-1.0','Suite',BASE,Path(d),[],lambda ident,k:{'suite-definition.xml':SUITE})
            self.assertFalse(r.allowed)
            self.assertIn('Cannot resolve',r.issues[0])

    def test_privileged_and_display_only_profiles_block_before_download(self):
        meta=TEST.replace(b'</TestProfile>', b'<RequiresRootInstall>TRUE</RequiresRootInstall><RequiresRoot>TRUE</RequiresRoot><RequiresDisplay>TRUE</RequiresDisplay></TestProfile>')
        with TemporaryDirectory() as d, patch.dict('os.environ', {'DISPLAY':'','WAYLAND_DISPLAY':''}):
            base=Path(d)
            r=check('pts/test-1.0','Test',BASE,base,[],lambda *_:{'test-definition.xml':meta})
            self.assertFalse(r.allowed)
            self.assertIn('administrator access to install',' '.join(r.issues))
            self.assertIn('administrator access to run',' '.join(r.issues))
            self.assertIn('no graphical session',' '.join(r.issues))
            self.assertEqual(list(base.iterdir()),[])

    def test_declared_no_display_and_platform_support_script(self):
        meta=TEST.replace(b'</TestProfile>',b'<TestType>Graphics</TestType><RequiresDisplay>FALSE</RequiresDisplay></TestProfile>')
        with TemporaryDirectory() as d, patch.dict('os.environ', {'DISPLAY':'','WAYLAND_DISPLAY':''}):
            r=check('pts/test-1.0','Test',BASE,Path(d),[],lambda *_:{'test-definition.xml':meta,'support-check_linux.sh':b'exit 99'})
            self.assertTrue(r.allowed,r.issues)
            self.assertTrue(any('additional check' in n for n in r.unknown))
