# SPDX-License-Identifier: GPL-3.0-or-later
import json, tempfile, time, unittest
from dataclasses import replace
from pathlib import Path
from PySide6.QtWidgets import QApplication
from fanadvice import analyze, check_pair, trial
from fanadvice_ui import FanAdvice
from pulsebench import Window
from telemetry import connect, prepare, record

XML="""<PhoronixTestSuite><System><Identifier>run</Identifier><Hardware>test box</Hardware><Software>test OS</Software></System>
<Result><Identifier>pts/c-ray-2.0.0</Identifier><Description>1080p</Description><Arguments>fixed</Arguments>
<Scale>Seconds</Scale><Proportion>LIB</Proportion><Data><Entry><Identifier>run</Identifier>
<Value>100</Value><RawString>100:101:99</RawString></Entry></Data></Result></PhoronixTestSuite>"""
TEMP='CPU test °C'
RPM='case RPM'

class FanAdviceTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name);p=self.root/'test.sqlite';prepare(p)
        self.app=QApplication.instance() or QApplication([])
        self.db=connect(p);self.addCleanup(self.db.close)
        w=self.w=Window(self.db,testing=True,control=self.root);self.addCleanup(w.close)
        now=time.time()-600
        with self.db:
            for uid,duty,base in [(1,30,60),(2,50,55)]:
                t=now+uid*160
                ctx={'OS':'Bazzite','Kernel':'test','fan_curve_snapshot':{'header':'verified case group','sensor':'CPU',
                    'source':'user_confirmed_external','points':[[40,duty],[80,100]]}}
                self.db.execute("INSERT INTO benchmark_runs VALUES (?,?,?,?,?,?,?,?)",
                    (uid,'c-ray',t,t+130,'Complete','ok','',json.dumps(ctx)))
                path=w.bench.result_xml((uid,))
                path.parent.mkdir(parents=True);path.write_text(XML)
                for i in range(6):record(self.db,t+20*i,{TEMP:base+i,RPM:900+uid*45})
        w.bench.refresh_runs()
        self.a,self.b=(trial(self.db,i,w.bench.result_xml((i,))) for i in (1,2))

    def test_real_ui_requires_confirmation_and_never_writes(self):
        before=self.db.total_changes
        d=FanAdvice(self.w.bench); self.addCleanup(d.close)
        self.assertFalse(d.action.isEnabled())
        d.confirm.setChecked(True)
        self.assertTrue(d.action.isEnabled());d.action.click()
        self.assertIn('from run #2',d.status.toPlainText())
        self.assertIn('5.0 °C lower',d.status.toPlainText())
        self.assertIn('No fan settings changed',d.status.toPlainText())
        self.assertEqual(self.db.total_changes,before)

    def test_fewer_passes_or_changed_platform_do_not_compare(self):
        with self.assertRaisesRegex(ValueError,'at least 3'):
            check_pair(self.a,replace(self.b,score=replace(self.b.score,passes=(100,))))
        with self.assertRaisesRegex(ValueError,'kernel'):
            check_pair(self.a,replace(self.b,context={'OS':'Bazzite','Kernel':'other'}))

    def test_margin_and_variation_are_not_clear_wins(self):
        result,_=analyze(self.a,replace(self.b,score=replace(self.b.score,value=105,passes=(105,104,106))),TEMP)
        self.assertIn('more than 3% worse',result)
        result,_=analyze(self.a,replace(self.b,score=replace(self.b.score,passes=(100,120,95))),TEMP)
        self.assertIn('variation exceeded',result)

    def test_same_curve_or_missing_sensor_does_not_suggest(self):
        with self.assertRaisesRegex(ValueError,'identical'):
            check_pair(self.a,replace(self.b,curve=self.a.curve))
        with self.assertRaisesRegex(ValueError,'at least 5'):
            analyze(self.a,self.b,'missing')
