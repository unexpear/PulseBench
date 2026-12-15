# SPDX-License-Identifier: GPL-3.0-or-later
"""Protect a game, its frame owners and concurrent sensor/traffic samples."""

GAP=120


def automatic(db):
    row=db.execute("SELECT value FROM preferences WHERE key='protect_games'").fetchone()
    return bool(row and row[0]==1)


def install(db):
    # Run before the very first prune, including when upgrading an existing DB.
    from auto_frames import sessions
    db.execute('''CREATE TABLE IF NOT EXISTS game_pins(
        game INTEGER, start INTEGER, stop INTEGER, first REAL, last REAL,
        PRIMARY KEY(game,start))''')
    db.execute('CREATE INDEX IF NOT EXISTS frames_game_time ON game_frames(game,bucket)')
    if db.execute("SELECT 1 FROM preferences WHERE key='protect_games'").fetchone():return
    # Respect an explicit choice to expire old history on pre-upgrade PCs.
    days=db.execute("SELECT value FROM preferences WHERE key='retention_days'").fetchone()
    enabled=not (days and days[0])
    db.execute("INSERT INTO preferences VALUES('protect_games',?)",(int(enabled),))
    if enabled:
        for session in sessions(db):
            pin(db,session)


def pinned(db,session):
    game,a,b=session
    return bool(db.execute('SELECT 1 FROM game_pins WHERE game=? AND start<=? AND stop>=?',
                           (game,a,b)).fetchone())


def pin(db,session):
    game,a,b=session
    first,last=db.execute('''SELECT min(sample),max(sample) FROM game_frames
        WHERE game=? AND bucket>=? AND bucket<?''',(game,a,b)).fetchone()
    if first is None:raise ValueError('Session expired. Refresh the game list.')
    db.execute('INSERT OR REPLACE INTO game_pins VALUES(?,?,?,?,?)',
               (game,a,b,min(a,first),max(b,last)))


def change(db,session,protect):
    """Validate the displayed span under the writer lock before changing it."""
    from auto_frames import sessions
    with db:
        db.execute('BEGIN IMMEDIATE')
        game,a,b=session
        current=next((s for s in sessions(db) if s[0]==game and s[1]==a and s[2]>=b),None)
        if current is None:raise ValueError('Session changed. Refresh the game list.')
        db.execute('DELETE FROM game_pins WHERE game=? AND start<? AND stop>?',(game,current[2],a))
        if protect:pin(db,current)


def extend(db,stamp,batches):
    """Called before frame upserts, in the same transaction as the sample."""
    auto=automatic(db)
    recheck=set()
    for game,bucket in sorted(batches):
        pins=db.execute('''SELECT start,stop,first,last FROM game_pins
            WHERE game=? AND start<=? AND stop>?''',(game,bucket+GAP,bucket-GAP)).fetchall()
        if not pins:
            if not auto:continue
            # Never re-pin a session the user released, including split writes.
            if db.execute('SELECT 1 FROM game_frames WHERE game=? AND bucket BETWEEN ? AND ?',
                          (game,bucket-GAP,bucket+GAP)).fetchone():continue
        a,b,lo,hi=bucket,bucket+1,min(bucket,stamp),max(bucket+1,stamp)
        for start,stop,first,last in pins:
            a,b,lo,hi=min(a,start),max(b,stop),min(lo,first),max(hi,last)
            if start!=a:db.execute('DELETE FROM game_pins WHERE game=? AND start=?',(game,start))
        # A late frame can join a previously separate, unprotected game.
        # Only rebuild the affected span when a neighbour exists outside it.
        if pins and (db.execute('SELECT 1 FROM game_frames WHERE game=? AND bucket BETWEEN ? AND ?',
                                (game,a-GAP,a-1)).fetchone() or
                     db.execute('SELECT 1 FROM game_frames WHERE game=? AND bucket BETWEEN ? AND ?',
                                (game,b,b+GAP-1)).fetchone()):
            recheck.add(game)
        db.execute('INSERT OR REPLACE INTO game_pins VALUES(?,?,?,?,?)',(game,a,b,lo,hi))
    return recheck


def reconcile(db,games):
    from auto_frames import sessions
    for item in sessions(db):
        game,a,b=item
        if game not in games:continue
        changed=db.execute('DELETE FROM game_pins WHERE game=? AND start<? AND stop>?',(game,b,a))
        if changed.rowcount:pin(db,item)


def impact(db,cutoff=None):
    """Counts for exactly the same eligibility predicate used by cleanup."""
    from telemetry import background_filter
    guard,args=background_filter(db)
    if cutoff is not None:
        guard+=' AND samples.ts<?'
        args.append(cutoff)
    prior={}
    affected=set()
    frames=seconds=0
    sql=f'''SELECT game,bucket,count,({guard}) FROM game_frames
            JOIN samples ON samples.ts=game_frames.sample ORDER BY bucket'''
    for game,t,n,eligible in db.execute(sql,args):
        a,last=prior.get(game,(t,t))
        if t-last>GAP:a=t
        prior[game]=(a,t)
        if eligible:
            affected.add((game,a))
            frames+=n
            seconds+=1
    return len(affected),seconds,frames


def warning(db,cutoff=None):
    count,seconds,frames=impact(db,cutoff)
    return (f'Eligible game history · {count:,} sessions · {seconds:,} recorded seconds · {frames:,} frames. '
            'Deleting a reading also removes its frame summaries and app history. '
            'To keep a game, cancel and select Protect session in Gaming. '
            'Protected games, captures and benchmark traces stay.')
