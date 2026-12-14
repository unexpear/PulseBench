# SPDX-License-Identifier: GPL-3.0-or-later
"""Passive Wi-Fi observations from kernel attributes. No active probes."""
import re
import time
from pathlib import Path

# Linux net names can contain punctuation; only surface safe printable names.
IFACE = re.compile(r'^[A-Za-z0-9_.-]{1,15}$')
LEVEL = re.compile(r'^(-\d{1,3})\.?$')


def _read(path):
    try:
        return path.read_text(encoding='ascii').strip()
    except (OSError, UnicodeError):
        return ''


def _uint(path):
    value = _read(path)
    if re.fullmatch(r'[0-9]{1,20}', value):
        integer = int(value)
        if integer < 2**64:
            return integer
    return None


def _proc_wireless(path):
    signals = {}
    for line in _read(path).splitlines():
        name, colon, fields = line.partition(':')
        name = name.strip()
        values = fields.split()
        if not colon or not IFACE.fullmatch(name) or len(values) < 4:
            continue
        # wext-proc.c emits a signed negative level only for IW_QUAL_DBM,
        # not a unitless link quality percentage. Skip common sentinels.
        match = LEVEL.fullmatch(values[2])
        value = int(match[1]) if match else None
        signals[name] = value if value is not None and -126 <= value < 0 else None
    return signals


def _link(node):
    carrier = _read(node / 'carrier')
    if carrier in ('0', '1'):
        return int(carrier)
    state = _read(node / 'operstate')
    if state == 'up':
        return 1
    if state in ('down', 'lowerlayerdown'):
        return 0
    # unknown, dormant, testing, notpresent and permission errors are not a down event.
    return None


class WifiSensors:
    def __init__(self, root=Path('/'), *, period=20, wall=time.time):
        self.root = Path(root)
        self.period = period
        self.wall = wall
        self.last = {}

    def sample(self, mono):
        sys = self.root / 'sys'
        net = sys / 'class/net'
        wireless = _proc_wireless(self.root / 'proc/net/wireless')
        now = self.wall()
        previous = self.last
        self.last = {}
        out = {}
        for interface in sorted(net.glob('*')):
            name = interface.name
            if not IFACE.fullmatch(name):
                continue
            try:
                node = interface.resolve(strict=True)
                node.relative_to(sys.resolve())
            except (OSError, ValueError, RuntimeError):
                continue
            if name in wireless or (node/'phy80211').exists() or (node/'wireless').is_dir():
                base=f'Wi-Fi [{name}]'
            elif (node/'device').exists() and _read(node/'type')=='1':
                base=f'Ethernet [{name}]'
            else:
                continue
            state = _link(node)
            if state is not None:
                out[f'{base} link state'] = state
            dbm = wireless.get(name)
            if dbm is not None and state != 0:
                out[f'{base} signal dBm'] = dbm

            index = _uint(node / 'ifindex')
            if not index or state == 0:
                continue
            rx = _uint(node / 'statistics/rx_bytes')
            tx = _uint(node / 'statistics/tx_bytes')
            if rx is None or tx is None:
                continue
            key = (name, index, node)
            self.last[key] = (mono, now, state, rx, tx)
            if key not in previous:
                continue
            before, wall_before, old_state, rx_before, tx_before = previous[key]
            dt = mono - before
            wall_dt = now - wall_before
            # Rebaseline after a disconnect, counter reset, suspend, or sample gap.
            if (not (0 < dt <= self.period * 2)
                or not (0 <= wall_dt <= self.period * 2)
                or wall_dt - dt > max(1.0, self.period / 2)
                or state != old_state or rx < rx_before or tx < tx_before):
                continue
            out[f'{base} RX MiB/s'] = round((rx - rx_before) / 1048576 / dt, 3)
            out[f'{base} TX MiB/s'] = round((tx - tx_before) / 1048576 / dt, 3)
        return out
