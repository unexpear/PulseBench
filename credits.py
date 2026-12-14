# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
import sys
from PySide6.QtWidgets import QDialog,QVBoxLayout,QComboBox,QPlainTextEdit

def root():
    return Path(sys.executable if getattr(sys,'frozen',False) else __file__).resolve().parent

def notices(parent):
    d=QDialog(parent)
    d.setWindowTitle('PulseBench · Credits and licenses')
    d.resize(780,590)
    col=QVBoxLayout(d)
    choices=QComboBox()
    text=QPlainTextEdit()
    text.setReadOnly(True)
    col.addWidget(choices)
    col.addWidget(text)
    base=root()
    choices.addItem('Project credits and component notices',str(base/'LICENSES.txt'))
    for name in ('licenses','benchmark/licenses','benchmark/pts/COPYING','benchmark/BUILD-INFO.txt'):
        path=base/name
        for file in sorted(path.rglob('*')) if path.is_dir() else [path]:
            if file.is_file() and not file.is_symlink():
                choices.addItem(str(file.relative_to(base)),str(file))
    def show(*_):
        try:text.setPlainText(Path(choices.currentData()).read_text(errors='replace'))
        except OSError:text.setPlainText('Notice file unavailable in this build.')
    choices.currentIndexChanged.connect(show)
    show()
    d.exec()
