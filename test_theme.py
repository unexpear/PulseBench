# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile,unittest
from pathlib import Path
from PySide6.QtGui import QColor,QPalette
from PySide6.QtWidgets import QApplication,QLabel,QPushButton
from pulsebench import Window
from theme import apply,ACCENT,CANVAS,FIELD,MUTED,PANEL,TEXT,WARN,PULSE_SVG
from telemetry import connect,prepare
from fanadvice_ui import FanAdvice
from calibration_ui import TemperatureCalibration
from catalog_ui import Catalog,ManageTests

def luminance(color):
    values=QColor(color).getRgbF()[:3]
    lin=lambda x:x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4
    return sum(w*lin(x) for w,x in zip((.2126,.7152,.0722),values))

def ratio(a,b):
    hi,lo=sorted((luminance(a),luminance(b)),reverse=True)
    return (hi+.05)/(lo+.05)

class SharedThemeTests(unittest.TestCase):
    def test_text_status_and_primary_button_contrast(self):
        for a,b in ((TEXT,CANVAS),(TEXT,FIELD),(MUTED,CANVAS),(MUTED,PANEL),(ACCENT,PANEL),(WARN,PANEL),('#0c2423','#80dfc7')):
            self.assertGreaterEqual(ratio(a,b),4.5,(a,b))
        self.assertIn('stroke="'+ACCENT+'"',PULSE_SVG)

    def test_theming_and_compact_tab_layout(self):
        app=QApplication.instance() or QApplication([])
        apply(app)
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'test';prepare(p)
            with connect(p) as db:
                w=Window(db,testing=True,control=Path(tmp));w.resize(680,625);w.show()
                for idx,n in enumerate(('Overview','Timeline','Insights','Gaming','Benchmarks','Cooling','Settings')):
                    w.tabs.setCurrentIndex(idx);app.processEvents()
                    self.assertEqual(w.tabs.tabText(idx),n)
                    tab=w.tabs.currentWidget()
                    self.assertLessEqual(tab.minimumSizeHint().width(),tab.width(),n)
                    self.assertLessEqual(tab.minimumSizeHint().height(),tab.height(),n)
                    for button in tab.findChildren(QPushButton):
                        if button.isVisible():
                            self.assertGreaterEqual(button.width(),button.sizeHint().width(),button.text())
                self.assertEqual(w.bench.run_btn.property('pbRole'),'primary')
                self.assertEqual(w.capture.begin.property('pbRole'),'primary')
                for dlg,text in [(FanAdvice(w.bench),'Suggest a case-fan curve'),(TemperatureCalibration(w.capture),'Sensor polling calibration'),
                                 (Catalog(w),'Phoronix test catalog'),(ManageTests(w,Path(tmp)),'Manage downloaded tests')]:
                    dlg.show();app.processEvents()
                    self.assertEqual(dlg.palette().color(QPalette.Window).name(),CANVAS)
                    self.assertEqual(dlg.findChild(QLabel,'dialogHeading').text(),text)
                    dlg.close()
                w.close()
