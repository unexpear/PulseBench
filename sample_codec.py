# SPDX-License-Identifier: GPL-3.0-or-later
"""Lossless sensor history. SQLite retains one independently seekable row per timestamp."""
from functools import lru_cache
import hashlib
import json
import math
import struct
import zlib

MAGIC = b'PB1'
PREFIX = 15  # version and 96-bit digest of the shared reference
WIDTHS = (*range(11), 12, 14, 16, 24, 64)
CODES = tuple(next(i for i, w in enumerate(WIDTHS) if w >= n) for n in range(65))


def install(db):
    db.execute('''CREATE TABLE IF NOT EXISTS sample_bases(
        prefix BLOB PRIMARY KEY, body BLOB NOT NULL) WITHOUT ROWID''')
    db.execute(f"""CREATE INDEX IF NOT EXISTS sample_base_use
        ON samples(substr(payload,1,{PREFIX})) WHERE typeof(payload)='blob'""")
    for name, event in [('delete','DELETE'), ('update','UPDATE OF payload')]:
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS release_base_{name}
            AFTER {event} ON samples WHEN typeof(old.payload)='blob'
            BEGIN
              DELETE FROM sample_bases WHERE prefix=substr(old.payload,1,{PREFIX})
                AND NOT EXISTS (SELECT 1 FROM samples WHERE typeof(payload)='blob'
                    AND substr(payload,1,{PREFIX})=substr(old.payload,1,{PREFIX}));
            END""")


def _prefix(body):
    return MAGIC + hashlib.blake2s(body, digest_size=12).digest()


@lru_cache(maxsize=128)
def _parse(prefix, body):
    if _prefix(body) != prefix:
        raise ValueError('Damaged sensor reference')
    keys, kinds, values = json.loads(zlib.decompress(body))
    if not len(keys) == len(kinds) == len(values):
        raise ValueError('Invalid sensor reference')
    return tuple(keys), kinds, values


def _base(db, prefix):
    row = db.execute('SELECT body FROM sample_bases WHERE prefix=?', (prefix,)).fetchone()
    if not row:
        raise ValueError('Missing sensor reference')
    return _parse(prefix, row[0])


def encode(db, stamp, data):
    def legacy():
        return json.dumps(data, allow_nan=False, separators=(',', ':'))

    if len(data) < 8 or not all(isinstance(k, str) for k in data):
        return legacy()
    keys = tuple(data)
    values = []
    for v in data.values():
        if type(v) not in (int, float) or not abs(v) < 2**51:
            return legacy()
        n = round(v * 1000)
        if (type(v) is float and (n / 1000 != v or (v == 0 and math.copysign(1,v) < 0))):
            return legacy()
        values.append(n)
    kinds = ''.join('i' if type(v) is int else 'f' for v in data.values())
    # Bound reference age, with no replay chain across gaps or deleted samples.
    row = db.execute('''SELECT substr(payload,1,?) FROM samples
        WHERE ts>=? AND ts<? ORDER BY ts DESC LIMIT 1''',
        (PREFIX, stamp // 128 * 128, stamp)).fetchone()
    prefix = row[0] if row else None
    if isinstance(prefix, bytes) and prefix.startswith(MAGIC):
        names, types, base = _base(db, prefix)
        if (names, types) != (keys, kinds):
            prefix = None
    else:
        prefix = None
    if prefix is None:
        # Coarse reference stores no original timestamp.
        base = [(v // 256) * 256 for v in values]
        body = zlib.compress(json.dumps([keys, kinds, base], separators=(',', ':')).encode())
        prefix = _prefix(body)
        db.execute('INSERT OR IGNORE INTO sample_bases VALUES (?,?)', (prefix, body))
        if _base(db, prefix) != (keys, kinds, base):
            raise ValueError('Sensor reference collision')

    # Each nibble chooses a bit width. Zigzag places small signed changes near zero.
    header = bytearray((len(keys)+1)//2)
    bits = offset = 0
    for i, (value, ref) in enumerate(zip(values, base)):
        delta = value - ref
        unsigned = (delta << 1) ^ (delta >> 63)
        code = CODES[unsigned.bit_length()]
        header[i//2] |= code << (4*(i%2))
        bits |= unsigned << offset
        offset += WIDTHS[code]
    frame = prefix + header + bits.to_bytes((offset+7)//8, 'little')
    return frame + struct.pack('<I', zlib.crc32(frame))


def decode(db, raw):
    if isinstance(raw, str):
        return json.loads(raw)
    if not raw.startswith(MAGIC) or len(raw) < PREFIX+4:
        raise ValueError('Unknown sensor format')
    if zlib.crc32(raw[:-4]) != struct.unpack('<I', raw[-4:])[0]:
        raise ValueError('Damaged sensor reading')
    keys, kinds, base = _base(db, raw[:PREFIX])
    start = PREFIX + (len(keys)+1)//2
    bits = int.from_bytes(raw[start:-4], 'little')
    result = {}
    offset = 0
    for i, key in enumerate(keys):
        width = WIDTHS[(raw[PREFIX+i//2] >> (4*(i%2))) & 15]
        unsigned = bits & ((1 << width)-1)
        n = base[i] + ((unsigned >> 1) ^ -(unsigned & 1))
        result[key] = n // 1000 if kinds[i] == 'i' else n / 1000
        bits >>= width
        offset += width
    if bits or start + (offset+7)//8 != len(raw)-4:
        raise ValueError('Invalid sensor bit count')
    return result


def compress_history(db):
    """Offline conversion in caller's transaction. Preserve timestamps and related data."""
    install(db)
    count = 0
    after = float('-inf')
    while True:
        rows = db.execute("""SELECT ts,payload FROM samples WHERE ts>?
            AND typeof(payload)='text' ORDER BY ts LIMIT 256""", (after,)).fetchall()
        if not rows:
            return count
        for after, raw in rows:
            data = json.loads(raw)
            packed = encode(db, after, data)
            if isinstance(packed, bytes):
                if decode(db, packed) != data:
                    raise ValueError('History verification failed')
                db.execute('UPDATE samples SET payload=? WHERE ts=?', (packed, after))
                count += 1
