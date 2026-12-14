# SPDX-License-Identifier: GPL-3.0-or-later
"""PulseBench's shared Qt palette, text hierarchy, chart colors and app mark."""
from PySide6.QtGui import QColor,QPalette
from PySide6.QtWidgets import QLabel

CANVAS='#141c26'
PANEL='#1c2835'
FIELD='#111923'
PLOT='#111b26'
BORDER='#35485b'
GRID='#2c3d4e'
TEXT='#ecf4fb'
MUTED='#adc0d1'
DISABLED='#8395a6'
ACCENT='#72e4c4'
SELECTED='#244b50'
WARN='#f5bc77'
DANGER='#f7a4a4'
SERIES=('#72e4c4','#83b8ff','#f4b777','#d9a5ff','#f48ca2','#f4d776')
PULSE_SVG='''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
 <rect x="3" y="3" width="58" height="58" rx="13" fill="#141c26" stroke="#35485b" stroke-width="2"/>
 <path d="M12 36h11l5-14 9 23 6-13h9" fill="none" stroke="#72e4c4" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
</svg>'''

def apply(app):
    # Replacing the same Qt stylesheet repolishes even closed dialogs.
    if getattr(app,"_pulse_theme",None)==app.styleSheet():return
    app.setStyle('Fusion')
    palette=QPalette()
    for role,color in {
        QPalette.Window:CANVAS,QPalette.WindowText:TEXT,
        QPalette.Base:FIELD,QPalette.AlternateBase:PANEL,QPalette.Text:TEXT,
        QPalette.Button:PANEL,QPalette.ButtonText:TEXT,QPalette.Mid:BORDER,
        QPalette.Dark:FIELD,QPalette.Light:'#51647a',QPalette.Shadow:'#0d141e',
        QPalette.BrightText:DANGER,QPalette.Highlight:SELECTED,QPalette.HighlightedText:TEXT,
        QPalette.Link:ACCENT,QPalette.LinkVisited:'#d9a5ff',QPalette.PlaceholderText:MUTED,
        QPalette.ToolTipBase:PANEL,QPalette.ToolTipText:TEXT,
    }.items():
        palette.setColor(role,QColor(color))
    for role in (QPalette.Text,QPalette.ButtonText,QPalette.WindowText):
        palette.setColor(QPalette.Disabled,role,QColor(DISABLED))
    app.setPalette(palette)
    app.setStyleSheet(f'''
    QWidget {{ color: {TEXT}; font-size: 13px; }}
    QWidget:disabled {{ color: {DISABLED}; }}
    QMainWindow, QDialog, QTabWidget::pane {{ background: {CANVAS}; }}
    QToolTip {{ color: {TEXT}; background: {PANEL}; border: 1px solid {BORDER}; padding: 6px; }}
    QLabel#brand {{ font-size: 25px; font-weight: 700; }}
    QLabel#dialogHeading {{ font-size: 22px; font-weight: 700; }}
    QLabel#sub {{ color: {MUTED}; font-size: 12px; }}
    QLabel#eyebrow {{ color: {MUTED}; font-size: 11px; font-weight: 600; }}
    QLabel#section {{ color: {MUTED}; font-size: 11px; font-weight: 700; }}
    QLabel#details {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 8px; padding: 9px; }}
    QLabel#badge {{ border: 1px solid {BORDER}; background: {PANEL}; border-radius: 8px;
                    color: {ACCENT}; padding: 5px 9px; font-size: 11px; font-weight: 700; }}
    QLabel#badge[pbState="warning"] {{ color: {WARN}; }}
    QLabel#badge[pbState="error"] {{ color: {DANGER}; }}
    QPushButton {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 7px; padding: 7px 8px; font-weight: 500; }}
    QPushButton:hover {{ background: #273849; border-color: #698398; }}
    QPushButton:pressed {{ background: #172531; }}
    QPushButton:focus {{ border-color: {ACCENT}; }}
    QPushButton[pbRole="primary"] {{ color: #0c2423; background: #80dfc7; border-color: #80dfc7; font-weight: 700; }}
    QPushButton[pbRole="primary"]:hover {{ background: #a1edd9; }}
    QPushButton[pbRole="primary"]:focus {{ border: 1px solid #f1fffb; }}
    QPushButton[pbRole="primary"]:pressed {{ background: #60c9b2; }}
    QPushButton[pbRole="danger"] {{ color: {DANGER}; }}
    QPushButton:disabled, QPushButton[pbRole="primary"]:disabled {{
        color: {DISABLED}; background: #202c38; border-color: #344454; }}
    QLineEdit, QPlainTextEdit, QTextEdit, QTableView, QListView, QTreeView {{
        background: {FIELD}; border: 1px solid {BORDER}; border-radius: 6px;
        selection-background-color: {SELECTED}; selection-color: {TEXT}; }}
    QLineEdit {{ padding: 6px 8px; }}
    QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus,
    QTableView:focus, QListView:focus, QTreeView:focus {{ border-color: #609384; }}
    QPlainTextEdit, QTextEdit {{ padding: 6px; }}
    QComboBox {{ min-height: 28px; padding-left: 6px; }}
    QSpinBox, QDateTimeEdit {{ min-height: 28px; }}
    QCheckBox {{ spacing: 8px; }}
    QCheckBox::indicator {{ width: 14px; height: 14px; border: 1px solid #8096aa;
        background: {FIELD}; border-radius: 3px; }}
    QCheckBox::indicator:checked {{ border: 1px solid {ACCENT};
        background: {ACCENT}; image: none; }}
    QCheckBox::indicator:disabled {{ border-color: #546478; background: #283642; }}
    QCheckBox::indicator:checked:disabled {{ border-color: {ACCENT}; background: #408f80; }}
    QCheckBox:focus {{ color: {ACCENT}; }}
    QHeaderView::section {{ background: {PANEL}; color: {MUTED}; font-weight: 600;
        border: none; border-bottom: 1px solid {BORDER}; padding: 8px 7px; }}
    QTableView {{ alternate-background-color: #192533; gridline-color: {BORDER}; }}
    QTabWidget::pane {{ border-top: 1px solid {BORDER}; }}
    QTabBar::tab {{ padding: 9px 16px; margin-right: 3px; color: {MUTED}; background: {PANEL};
        border: 1px solid transparent; border-bottom: 2px solid transparent; border-radius: 6px; }}
    QTabBar::tab:selected {{ color: {TEXT}; background: #253b47; border-bottom-color: {ACCENT}; font-weight: 700; }}
    QTabBar::tab:hover {{ color: {TEXT}; background: #253848; }}
    QTabBar::tab:focus {{ border-color: #609384; }}
    QMenu {{ background: {PANEL}; border: 1px solid {BORDER}; padding: 4px; }}
    QMenu::item {{ padding: 6px 18px; }}
    QMenu::item:selected {{ background: {SELECTED}; }}
    QMenu::separator {{ height: 1px; background: {BORDER}; margin: 3px 7px; }}
    QProgressBar {{ background: {FIELD}; border: 1px solid {BORDER}; border-radius: 6px; text-align:center; min-height: 15px; }}
    QProgressBar::chunk {{ background: #369986; border-radius: 4px; }}
    ''')
    app._pulse_theme=app.styleSheet()

def role(button,value='primary'):
    button.setProperty('pbRole',value)
    return button

def heading(layout,title):
    layout.setContentsMargins(22,19,22,18)
    layout.setSpacing(10)
    label=QLabel(title);label.setObjectName('dialogHeading');label.setWordWrap(True)
    layout.addWidget(label)
    return label

def table(widget):
    widget.setAlternatingRowColors(True)
    widget.setShowGrid(False)
    widget.verticalHeader().setDefaultSectionSize(32)
