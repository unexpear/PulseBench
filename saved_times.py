# SPDX-License-Identifier: GPL-3.0-or-later
"""Named durations stay separate from the recording interval."""
from PySide6.QtWidgets import QHBoxLayout,QComboBox,QInputDialog,QPushButton,QMessageBox
from chart_time import span_label

class SavedTimes(QHBoxLayout):
    def __init__(self,parent,db,kind,read,apply):
        super().__init__()
        self.owner,self.db,self.kind,self.read,self.apply=parent,db,kind,read,apply
        with db:db.execute('CREATE TABLE IF NOT EXISTS saved_times (kind TEXT,name TEXT COLLATE NOCASE,seconds INTEGER,PRIMARY KEY(kind,name))')
        self.box=QComboBox()
        self.box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.box.setMinimumContentsLength(17)
        self.addWidget(self.box,1)
        self.reload()
        self.box.activated.connect(self.choose)
        for label,fn in [('Save time…',self.save),('Delete time…',self.remove)]:
            b=QPushButton(label)
            b.clicked.connect(fn)
            self.addWidget(b)
    def reload(self,selected=None):
        self.box.clear()
        self.box.addItem('Saved '+self.kind+'…')
        for name,seconds in self.db.execute('SELECT name,seconds FROM saved_times WHERE kind=? ORDER BY name',(self.kind,)):
            self.box.addItem(name+' · '+span_label(seconds),(name,seconds))
            if name==selected:self.box.setCurrentIndex(self.box.count()-1)
    def choose(self,index):
        if index>0:self.apply(self.box.itemData(index)[1])
    def save(self):
        seconds=self.read()
        if seconds<=0:
            QMessageBox.information(self.owner,'Choose a duration','Pick a timed capture or enter custom minutes first.')
            return
        name,ok=QInputDialog.getText(self.owner,'Save '+self.kind,span_label(seconds)+' · Preset name')
        name=name.strip()
        if not ok or not name:return
        if len(name)>60:
            QMessageBox.information(self.owner,'Shorten name','Use up to 60 characters.')
            return
        row=self.db.execute('SELECT name FROM saved_times WHERE kind=? AND name=?',(self.kind,name)).fetchone()
        if row:
            name=row[0]
            if QMessageBox.question(self.owner,'Replace time?',f'Update {name}?',QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)!=QMessageBox.Yes:return
        with self.db:self.db.execute('INSERT OR REPLACE INTO saved_times VALUES(?,?,?)',(self.kind,name,seconds))
        self.reload(name)
    def remove(self):
        data=self.box.currentData()
        if data and QMessageBox.question(self.owner,'Delete saved time?',f'Remove {data[0]}?',QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)==QMessageBox.Yes:
            with self.db:self.db.execute('DELETE FROM saved_times WHERE kind=? AND name=?',(self.kind,data[0]))
            self.reload()
