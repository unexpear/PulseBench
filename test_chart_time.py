# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile,time,unittest
from datetime import datetime,timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication,QDialog,QSpinBox,QComboBox,QPushButton
from chart_time import as_local,clock,tick_list,zoom_end
from pulsebench import Window
from telemetry import connect,prepare,record

def epoch(hour,minute=0,second=0):
    return datetime(2026,12,12,hour,minute,second,tzinfo=timezone.utc).timestamp()

class ClockAxis(unittest.TestCase):
    def test_clock_aligned_major_labels_are_not_rounded_fractions_of_range(self):
        a=epoch(14,13,33);b=a+900
        ticks=tick_list(a,b,640,lambda t:datetime.fromtimestamp(t,timezone.utc))
        self.assertGreaterEqual(len(ticks),3)
        self.assertTrue(all((t%60==0 and 'PM' in label) for t,label in ticks))
        gaps=[tb-ta for (ta,_),(tb,_) in zip(ticks,ticks[1:])]
        self.assertEqual(len(set(gaps)),1)
        self.assertTrue(a<=ticks[0][0]<ticks[-1][0]<=b)

    def test_seconds_minutes_and_half_hours_are_readable(self):
        local=lambda t:datetime.fromtimestamp(t,timezone.utc)
        t=epoch(13,0,11)
        self.assertIn('1:00:12 PM',[label for _,label in tick_list(t,t+8,640,local)])
        a=epoch(10,13)
        ticks=tick_list(a,a+3*3600,640,local)
        self.assertEqual([(b-a)//60 for (a,_),(b,_) in zip(ticks,ticks[1:])],[30]*(len(ticks)-1))
        self.assertIn('12:00 PM',[label for _,label in ticks])
        self.assertEqual(clock(local(epoch(0))),'12:00 AM')

    def test_local_offset_and_fall_back_are_unambiguous(self):
        kathmandu=ZoneInfo('Asia/Kathmandu')
        local=lambda t:datetime.fromtimestamp(t,kathmandu)
        a=epoch(8,17)
        ticks=tick_list(a,a+4*3600,680,local)
        self.assertTrue(all(local(t).minute in (0,30) for t,_ in ticks))
        eastern=ZoneInfo('America/New_York')
        a=datetime(2026,11,1,4,30,tzinfo=timezone.utc).timestamp()
        ticks=tick_list(a,a+3*3600,1200,lambda t:datetime.fromtimestamp(t,eastern))
        labels=dict(ticks).values()
        self.assertIn('1:00 AM EDT',labels);self.assertIn('1:00 AM EST',labels)
        self.assertEqual(list(dict(ticks)),sorted(dict(ticks)))

    def test_cursor_anchored_zoom_keeps_same_sample_under_pointer(self):
        for f in (0,.25,.5,1):
            end=1000;old=1800;new=1201
            point=end-old*(1-f)
            self.assertEqual(zoom_end(end,old,new,f)-new*(1-f),point)

    def test_exact_span_dialog_changes_display_not_recording(self):
        app=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as root:
            p=Path(root)/'db';prepare(p)
            with connect(p) as db:
                t=time.time()-70
                with db:
                    for n in range(4):record(db,t+20*n,{'CPU °C':40+n})
                w=Window(db,testing=True,control=Path(root));w.show();app.processEvents()
                self.assertEqual(w.span,900)
                n_before=db.execute('SELECT count(*) FROM samples').fetchone()[0]
                def enter():
                    d=app.activeModalWidget()
                    if not isinstance(d,QDialog):return
                    units=d.findChild(QComboBox);units.setCurrentIndex(0)
                    d.findChild(QSpinBox).setValue(37)
                    next(b for b in d.findChildren(QPushButton) if b.text()=='Show range').click()
                QTimer.singleShot(120,enter)
                w.edit_span(w.range.findData('edit'))
                self.assertEqual(w.span,37)
                self.assertEqual(w.range.currentText(),'37 s (custom)')
                self.assertEqual(db.execute('SELECT count(*) FROM samples').fetchone()[0],n_before)
                self.assertTrue('AM' in w.details.toPlainText() or 'PM' in w.details.toPlainText())
                w.close()
