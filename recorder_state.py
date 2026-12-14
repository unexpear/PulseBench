# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep recent interruption reasons without recording unrelated activity."""
import time,sqlite3

def note(db,event):
    try:
        with db:
            db.execute('CREATE TABLE IF NOT EXISTS recorder_events(ts REAL PRIMARY KEY,event TEXT)')
            db.execute('INSERT INTO recorder_events VALUES(?,?)',(time.time(),event))
            db.execute('DELETE FROM recorder_events WHERE ts<(SELECT min(ts) FROM samples) OR ts<?',(time.time()-30*86400,))
    except sqlite3.Error:pass

def reason(db,last,after):
    try:
        row=db.execute('SELECT event FROM recorder_events WHERE ts BETWEEN ? AND ? ORDER BY ts DESC LIMIT 1',(last,after)).fetchone()
        if row:return row[0]
    except sqlite3.Error:pass
    return 'No recorded cause · possible sleep, interruption or profile change'
