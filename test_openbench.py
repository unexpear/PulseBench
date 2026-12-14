# SPDX-License-Identifier: GPL-3.0-or-later
import io,json,unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication,QMessageBox
from openbench import api,catalog,catalog_entries,compatible,result_id,unpack
from catalog_ui import Catalog,Compare
from benchmarks import bundle_dir

XML='''<PhoronixTestSuite><System><Identifier>Ryzen sample</Identifier><Hardware>Ryzen reference</Hardware></System>
<Result><Identifier>pts/c-ray-2.0.0</Identifier><Description>1080p - 16 rays</Description><Arguments>-s 1920x1080 -r 16</Arguments>
<Scale>Seconds</Scale><Proportion>LIB</Proportion><Data><Entry><Identifier>Ryzen sample</Identifier><Value>43.595</Value>
<RawString>43.0:44.19</RawString></Entry></Data></Result></PhoronixTestSuite>'''
class PublicTests(unittest.TestCase):
    def test_no_upload_action_or_foreign_url(self):
        with self.assertRaises(ValueError):api('upload_result',score=1)
        with self.assertRaises(ValueError):result_id('https://elsewhere.test/result/2611113-NE-SONU2657583')
        self.assertEqual(result_id('https://openbenchmarking.org/result/2611113-ne-sonu2657583'),'2611113-NE-SONU2657583')
    def test_public_api_contains_only_id_and_client_version(self):
        class Reply(io.BytesIO): pass
        with patch('openbench.urllib.request.build_opener') as m:
            m.return_value.open.return_value=Reply(b'{"openbenchmarking":{}}')
            api('clone_openbenchmarking_result',i='2611113-NE-SONU2657583')
            req=m.return_value.open.call_args.args[0]
            self.assertEqual(req.full_url,'https://openbenchmarking.org/f/client.php')
            self.assertEqual(req.data,b'r=clone_openbenchmarking_result&client_version=10860&i=2611113-NE-SONU2657583')
    def test_exact_matching_checks_revision_arguments_units_and_direction(self):
        a=unpack(XML);self.assertEqual(a[0].passes,(43.0,44.19))
        for old,new in [('2.0.0','2.0.1'),('1920','3840'),('Seconds','Milliseconds'),('LIB','HIB')]:
            self.assertFalse(compatible(a,unpack(XML.replace(old,new))))
        self.assertEqual(len(compatible(a,unpack(XML))),1)
        with self.assertRaises(ValueError):unpack('<!DOCTYPE a>'+XML)
    def test_catalog_supports_empty_suite_arrays_and_full_snapshot(self):
        tests={'check':{'title':'Check','versions':['1.2.3'],'supported_platforms':['Linux']}}
        self.assertEqual(catalog_entries({'tests':tests,'suites':[]},'system')[0][0],'system/check-1.2.3')
    @unittest.skipUnless((bundle_dir()/'pts/ob-cache/openbenchmarking.org/pts.index').is_file(),'Optional offline Phoronix catalog missing')
    def test_bundled_snapshot(self):
        rows,online=catalog(bundle_dir());self.assertFalse(online)
        self.assertGreater(len(rows),500)
        self.assertTrue(any(r[3]=='Suite' for r in rows))
    def test_gui_catalog_confirmation_and_correct_reference_direction(self):
        app=QApplication.instance() or QApplication([])
        fixture=catalog_entries({'tests':{'scimark2':{'versions':['1.0.0']}}},'pts')
        with patch('catalog_ui.catalog',return_value=(fixture,False)):
            d=Catalog(None)
        d.filter.setText('scimark2')
        self.assertGreater(d.list.count(),0)
        from preflight import Report
        ident=d.list.currentItem().data(256)[0]
        d.report=Report(ident,checked=1,metadata={ident:('Test',{})})
        d.run.setEnabled(True)
        with patch.object(QMessageBox,'question',return_value=QMessageBox.Cancel):
            d.run.click();self.assertIsNone(d.choice)
        with patch.object(QMessageBox,'question',return_value=QMessageBox.Yes):
            d.run.click();self.assertTrue(d.choice[0].startswith('pts/'))
        compare=Compare(None,unpack(XML.replace('43.595','50')),Path('/tmp/composite.xml'))
        compare.loaded((unpack(XML),''))
        self.assertIn('14.7% higher',compare.out.toPlainText())
        self.assertIn('Lower is better.',compare.out.toPlainText())

    def test_case_sensitive_preset_and_original_spacing(self):
        a=unpack(XML.replace('-r 16','--model "TEST  A"'))
        for change in ('--model "test  a"','--model "TEST A"'):
            self.assertFalse(compatible(a,unpack(XML.replace('-r 16',change))))

    def test_saved_comparison_shows_real_passes_and_environment_difference(self):
        from tempfile import TemporaryDirectory
        app=QApplication.instance() or QApplication([])
        with TemporaryDirectory() as d:
            p=Path(d)/'composite.xml';p.write_text(XML)
            local={'OS':'Bazzite','Image':'new','Kernel':'7.3.6'}
            older={'OS':'Bazzite','Image':'old','Kernel':'7.3.6'}
            c=Compare(None,unpack(XML.replace('43.595','50')),p,[('Previous',p,older)],local)
            c.previous.setCurrentIndex(1)
            o=c.out.toPlainText()
            self.assertIn('Image: old',o)
            self.assertIn('Environment differs: Image',o)
            self.assertIn('2 recorded passes: 43, 44.19.',o)
            self.assertIn('14.7% higher',o)
            c.loaded((unpack(XML),''))
            self.assertIn('Environment match unverified',c.out.toPlainText())

    def test_additive_db_upgrade_and_incomplete_runs_cannot_be_compared(self):
        import sqlite3, tempfile
        from bench_ui import create_run_schema
        from pulsebench import Window
        from telemetry import connect,prepare
        app=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); f=p/'data';prepare(f)
            with connect(f) as db:
                db.execute('CREATE TABLE benchmark_runs (id INTEGER PRIMARY KEY, profile TEXT, started REAL, ended REAL, status TEXT, summary TEXT, log TEXT)')
                db.execute("INSERT INTO benchmark_runs VALUES (1,'c-ray',123,125,'Cancelled','old result','')")
                create_run_schema(db)
                self.assertEqual(db.execute("SELECT summary,context FROM benchmark_runs").fetchone(),('old result','{}'))
                create_run_schema(db)
                w=Window(db,testing=True,control=p,data_base=p)
                f=w.bench.result_xml((1,));f.parent.mkdir(parents=True);f.write_text(XML)
                w.bench.show_result()
                self.assertFalse(w.bench.compare_btn.isEnabled())
                db.execute("UPDATE benchmark_runs SET status='Complete' WHERE id=1")
                w.bench.show_result()
                self.assertTrue(w.bench.compare_btn.isEnabled())
                w.close()
