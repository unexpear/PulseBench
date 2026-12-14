# SPDX-License-Identifier: GPL-3.0-or-later
"""Display boundary. Sensor keys, thresholds, profiles and exports remain Celsius."""
fahrenheit=False

def load(db):
    global fahrenheit
    fahrenheit=db.execute("SELECT value FROM preferences WHERE key='fahrenheit'").fetchone()==(1,)

def save(db,enabled):
    global fahrenheit
    with db:db.execute("INSERT OR REPLACE INTO preferences VALUES('fahrenheit',?)",(int(enabled),))
    fahrenheit=bool(enabled)

def symbol():return '°F' if fahrenheit else '°C'
def label(text):return text.replace('°C',symbol())
def absolute(c):return c*1.8+32 if fahrenheit else c
def delta(c):return c*1.8 if fahrenheit else c
def value(key,c):return absolute(c) if key.endswith('°C') else c

def spin(difference=False):
    # The model and API use whole Celsius steps. Convert typed input on commit.
    from PySide6.QtWidgets import QSpinBox
    from PySide6.QtGui import QValidator
    class Temperature(QSpinBox):
        def textFromValue(self,n):
            return f'{(delta if difference else absolute)(n):g}'
        def valueFromText(self,text):
            try:
                x=float(text.removesuffix(self.suffix()).strip())
                return round((x-(0 if difference else 32))/1.8 if fahrenheit else x)
            except (ValueError,OverflowError):return self.value()
        def validate(self,text,pos):
            raw=text.removesuffix(self.suffix()).strip()
            if not raw or raw=='.' or raw==self.specialValueText():state=QValidator.Intermediate
            elif raw.replace('.','',1).isdecimal() and len(raw)<=7:
                v=self.valueFromText(text)
                state=QValidator.Acceptable if self.minimum()<=v<=self.maximum() else QValidator.Intermediate
            else:state=QValidator.Invalid
            return state,text,pos
        def update_units(self):
            self.setSuffix(' '+symbol())
            self.setToolTip('Stored in whole °C steps. Fahrenheit entries round to the nearest 1.8 °F.' if fahrenheit else '')
    box=Temperature()
    box.update_units()
    return box
