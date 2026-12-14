# SPDX-License-Identifier: GPL-3.0-or-later
"""Qt surfaces for public references and user-approved catalog workloads."""
from pathlib import Path
import threading
from theme import heading,role
from PySide6.QtCore import Signal, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QComboBox,QDialog,QHBoxLayout,QLabel,QLineEdit,QListWidget,QListWidgetItem,
    QPushButton,QVBoxLayout,QFileDialog,QPlainTextEdit,QMessageBox)
from openbench import PROFILE_ID,catalog,compatible,context_changes,context_lines,pass_details,public,xml_file
from benchmarks import bundle_dir
from preflight import check,installed,remove

class Catalog(QDialog):
    ready=Signal(object)
    checked=Signal(object)
    def __init__(self,parent,base=None):
        super().__init__(parent)
        self.setWindowTitle('Phoronix test catalog');self.resize(700,620)
        self.choice=None;self.base=base or Path.home();self.all,_=catalog(bundle_dir());self.ready.connect(self.refreshed)
        self.report=None;self.working=False;self.checked.connect(self.show_check)
        col=QVBoxLayout(self)
        heading(col,'Phoronix test catalog')
        bar=QHBoxLayout();self.filter=QLineEdit();self.filter.setPlaceholderText('Filter tests, categories, suites or IDs')
        bar.addWidget(self.filter,1); self.refresh=QPushButton('Refresh from OpenBenchmarking')
        self.refresh.clicked.connect(self.reload);bar.addWidget(self.refresh);col.addLayout(bar)
        self.status=QLabel(f'{len(self.all)} tests and suites · bundled catalog snapshot');self.status.setWordWrap(True);col.addWidget(self.status)
        self.list=QListWidget();self.list.setAlternatingRowColors(True);col.addWidget(self.list,1)
        self.desc=QLabel();self.desc.setTextFormat(Qt.PlainText);self.desc.setWordWrap(True);col.addWidget(self.desc)
        self.list.currentItemChanged.connect(self.selected);self.filter.textChanged.connect(self.populate)
        row=QHBoxLayout()
        self.check_btn=role(QPushButton('Check compatibility'));self.check_btn.clicked.connect(self.check_selected);row.addWidget(self.check_btn)
        self.run=QPushButton('Run selected…');self.run.clicked.connect(self.pick);self.run.setEnabled(False);row.addWidget(self.run)
        row.addStretch()
        close=QPushButton('Close');close.clicked.connect(self.reject);row.addWidget(close)
        col.addLayout(row);self.populate()

    def populate(self,*_):
        text=self.filter.text().casefold().split()
        self.list.clear()
        for r in self.all:
            if not all(t in ' '.join(r[:4]).casefold() for t in text):continue
            ident,title,cat,kind,_,linux=r
            item=QListWidgetItem(f'{title} · {kind} · {cat} · {ident}'+(' [not available for Linux]' if not linux else ''))
            item.setData(Qt.UserRole,r);self.list.addItem(item)
        self.list.setCurrentRow(0)

    def selected(self,item,*_):
        d=item.data(Qt.UserRole) if item else None
        self.desc.setText(d[4] or d[0] if d else 'No matching tests or suites.')
        self.report=None;self.run.setEnabled(False)
        self.check_btn.setEnabled(bool(d and d[5] and not self.working))

    def check_selected(self):
        item=self.list.currentItem()
        if self.working or not item:return
        ident,title,_,kind,_,linux=item.data(Qt.UserRole)
        if not linux:return
        self.working=True;self.report=None
        for control in (self.filter,self.list,self.refresh,self.run,self.check_btn):control.setEnabled(False)
        self.status.setText('Checking official metadata only. No workload, driver, or dependency installs.')
        def work():
            try:out=check(ident,kind,bundle_dir(),self.base,list(self.all))
            except Exception as exc:out=str(exc)
            self.checked.emit(out)
        threading.Thread(target=work,daemon=True).start()

    def show_check(self,report):
        self.working=False
        for control in (self.filter,self.list,self.refresh,self.check_btn):control.setEnabled(True)
        if isinstance(report,str):
            self.status.setText('Compatibility check failed: '+report);return
        self.report=report
        condition='No known blockers' if report.allowed else 'Not ready'
        self.status.setText(f'{condition} · {report.checked} test profiles checked')
        contents=[f'Declared workloads: {report.downloads/1048576:.2f} MiB download, {report.installed_mib:g} MiB installed (estimates).']
        if report.issues:contents+=['Blocked: '+i for i in report.issues]
        if report.unknown:contents+=['Not verified: '+i for i in sorted(set(report.unknown))]
        box=QDialog(self);box.setWindowTitle('Compatibility report');box.resize(670,410)
        col=QVBoxLayout(box);heading(col,'Compatibility report')
        text=QPlainTextEdit();text.setReadOnly(True);text.setPlainText(condition+'\n\n'+'\n'.join(contents));col.addWidget(text)
        done=QPushButton('Close report');done.clicked.connect(box.accept);col.addWidget(done,alignment=Qt.AlignRight)
        box.exec()
        self.run.setEnabled(report.allowed)

    def pick(self):
        item=self.list.currentItem()
        if not item:return
        ident,title,_,kind,_,linux=item.data(Qt.UserRole)
        if not linux or not self.report or not self.report.allowed or self.report.target!=ident:return
        details=' Some requirements could not be verified; see the preflight report.' if self.report.unknown else ''
        confirm=QMessageBox.question(self,'Download and run '+kind.lower()+'?',
          f'{title}\n{ident}\n\nPhoronix may download and run this benchmark’s published scripts and assets under your user account. '
          'It can use significant CPU, GPU, disk space or time. PulseBench will not install system packages or upload your results. '
          'Workloads with missing dependencies can be skipped or fail.'+details+' Proceed?',
          QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)
        if confirm==QMessageBox.Yes:
            self.choice=(ident,self.report);self.accept()

    def reload(self):
        self.refresh.setEnabled(False);self.status.setText('Fetching public catalog metadata…')
        def work():
            try:r=catalog(bundle_dir(),refresh=True)
            except (OSError,ValueError,TypeError) as exc:r=([],False)
            self.ready.emit(r)
        threading.Thread(target=work,daemon=True).start()
    def refreshed(self,out):
        self.refresh.setEnabled(True)
        rows,fresh=out
        if rows:self.all=rows;self.populate()
        self.status.setText(f'{len(self.all)} tests and suites · '+('online catalog loaded (snapshot used if a repository did not respond)' if fresh else 'online refresh unavailable; using bundled snapshot'))

class ManageTests(QDialog):
    def __init__(self,parent,root):
        super().__init__(parent);self.root=root
        self.setWindowTitle('Manage downloaded benchmark files');self.resize(575,390)
        col=QVBoxLayout(self)
        heading(col,'Manage downloaded tests')
        note=QLabel('Remove a test’s installed files from PulseBench. Saved scores, recordings, logs, shared caches, drivers and system packages are kept.')
        note.setWordWrap(True);col.addWidget(note)
        self.list=QListWidget();col.addWidget(self.list)
        self.empty=QLabel('No downloaded benchmark tests to remove.');self.empty.setObjectName('sub');col.addWidget(self.empty)
        classic=QHBoxLayout()
        self.delete=role(QPushButton('Uninstall selected test…'),'danger');self.delete.clicked.connect(self.uninstall);classic.addWidget(self.delete)
        close=QPushButton('Close');close.clicked.connect(self.reject);classic.addWidget(close);col.addLayout(classic)
        self.list.currentItemChanged.connect(lambda item,*_:self.delete.setEnabled(bool(item)))
        self.refresh()

    def refresh(self):
        self.list.clear()
        try:self.list.addItems(installed(self.root))
        except (OSError,ValueError) as exc:QMessageBox.warning(self,'Cannot list installed tests',str(exc))
        self.list.setCurrentRow(0)
        self.delete.setEnabled(bool(self.list.currentItem()))
        self.empty.setVisible(not self.list.count())

    def uninstall(self):
        item=self.list.currentItem()
        if not item:return
        ident=item.text()
        approval=QMessageBox.question(self,'Uninstall this test?',f'Remove only the installed files for {ident}? Saved scores and recordings stay.',
                        QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)
        if approval!=QMessageBox.Yes:return
        try:remove(self.root,ident)
        except (OSError,ValueError,RuntimeError) as exc:QMessageBox.warning(self,'Could not uninstall test',str(exc))
        self.refresh()

class Compare(QDialog):
    ready=Signal(object)
    def __init__(self,parent,rows,source,candidates=(),context=None):
        super().__init__(parent)
        self.rows=rows;self.source=source;self.context=context or {};self.ready.connect(self.loaded)
        self.setWindowTitle('Compare benchmark results');self.resize(730,580)
        col=QVBoxLayout(self)
        heading(col,'Compare benchmark results')
        help=QLabel('Pick a saved run, paste a public OpenBenchmarking result, or open another local Phoronix result. '
                    'Comparison uses the exact same test revision, options and units. No local score is sent.')
        help.setWordWrap(True);col.addWidget(help)
        bar=QHBoxLayout();self.link=QLineEdit();self.link.setPlaceholderText('https://openbenchmarking.org/result/…')
        self.link.returnPressed.connect(self.fetch);bar.addWidget(self.link,1)
        self.get=QPushButton('Fetch public result');self.get.clicked.connect(self.fetch);bar.addWidget(self.get)
        self.file=QPushButton('Open local result…');self.file.clicked.connect(self.import_file);bar.addWidget(self.file)
        col.addLayout(bar)
        pick=QHBoxLayout()
        self.previous=QComboBox()
        self.previous.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.previous.setMinimumContentsLength(24)
        self.previous.addItem('Choose a saved run…' if candidates else 'No other completed runs with results')
        for label,path,metadata in candidates:self.previous.addItem(label,(path,metadata))
        self.previous.currentIndexChanged.connect(self.choose_saved)
        pick.addWidget(self.previous,1);col.addLayout(pick)
        self.out=QPlainTextEdit();self.out.setReadOnly(True);col.addWidget(self.out)
        self.out.setPlainText('Selected local run\n'+context_lines(self.context)+'\n\n'+'\n'.join(
            f'{s.profile} · {s.description} · {s.value:g} {s.units}\n{pass_details(s)}' for s in rows))
        links=QHBoxLayout()
        browse=QPushButton('Find public runs for this test…');browse.clicked.connect(self.browse)
        browse.setEnabled(any(PROFILE_ID.fullmatch(s.profile) for s in rows));links.addWidget(browse)
        links.addStretch()
        self.close_btn=QPushButton('Close');self.close_btn.clicked.connect(self.reject);links.addWidget(self.close_btn)
        col.addLayout(links)

    def browse(self):
        ident=next((s.profile for s in self.rows if PROFILE_ID.fullmatch(s.profile)),None)
        if ident:QDesktopServices.openUrl(QUrl('https://openbenchmarking.org/test/'+ident))

    def fetch(self):
        if not self.get.isEnabled():return
        self.get.setEnabled(False); self.file.setEnabled(False); self.previous.setEnabled(False)
        self.out.setPlainText('Fetching public result…')
        value=self.link.text()
        def work():
            try:out=(public(value),'')
            except Exception as e:out=([],str(e))
            self.ready.emit(out)
        threading.Thread(target=work,daemon=True).start()

    def choose_saved(self):
        chosen=self.previous.currentData()
        if not chosen:return
        path,context=chosen
        try:self.loaded((xml_file(path), ''),context)
        except (OSError,ValueError,SyntaxError) as e:self.loaded(([],str(e)))

    def import_file(self):
        file,_=QFileDialog.getOpenFileName(self,'Open another Phoronix result',str(self.source.parent),'Phoronix result (*.xml)')
        if not file:return
        try:self.loaded((xml_file(Path(file)), ''))
        except Exception as e:self.loaded(([],str(e)))

    def loaded(self,out,context=None):
        self.get.setEnabled(True); self.file.setEnabled(True); self.previous.setEnabled(True)
        rows,error=out
        if error:self.out.setPlainText('Comparison unavailable.\n'+error+'\n\nYou can still open a Phoronix composite.xml file.');return
        matches=compatible(self.rows,rows)
        if not matches:self.out.setPlainText('No exact matches. Tests, versions, presets, units and scoring direction must match.');return
        lines=['Selected run: '+context_lines(self.context), 'Reference run: '+context_lines(context or {})]
        changed=context_changes(self.context,context or {})
        if changed:lines.append('Environment differs: '+', '.join(changed)+'. The difference is not proof of the cause.')
        if not self.context or not context:lines.append('Environment match unverified. Missing context does not imply identical conditions.')
        a=self.context.get('Fan curve')
        b=(context or {}).get('Fan curve')
        if a or b:
            lines += ['Local fan curve (user-reported): '+(a or 'Not recorded'),
                      'Reference fan curve (user-reported): '+(b or 'Not recorded')]
            if a and b and a!=b:lines.append('Fan curve differs; the comparison does not prove it caused the score change.')
        lines.append('')
        for s,r in matches:
            delta=(s.value-r.value)/abs(r.value)*100 if r.value else None
            shift=f' · {abs(delta):.1f}% '+('higher' if delta>0 else 'lower' if delta<0 else 'difference') if delta is not None else ''
            better='Lower is better.' if s.direction=='LIB' else 'Higher is better.' if s.direction=='HIB' else ''
            lines.extend([f'{s.profile} · {s.description}',f'Local: {s.value:g} {s.units}  |  Reference: {r.value:g} {r.units}{shift}',better,
                'Local passes: '+pass_details(s),'Reference passes: '+pass_details(r),
                'Local system: '+' · '.join(filter(None,(s.system,s.hardware,s.software))),
                'Reference system: '+' · '.join(filter(None,(r.system,r.hardware,r.software))),''])
        self.out.setPlainText('\n'.join(lines).rstrip())
