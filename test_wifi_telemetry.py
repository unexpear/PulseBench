# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile
import unittest
from pathlib import Path

from telemetry import Sensors
from wifi_telemetry import WifiSensors


class WifiTelemetryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.now = 100
        self.wifi = WifiSensors(self.root, wall=lambda: self.now)

    def write(self, path, value):
        path = self.root / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(value))

    def interface(self, name, *, marked=False, carrier=None, state=None, index=4, rx=20, tx=30):
        node = f'sys/devices/mock/net/{name}'
        self.write(f'{node}/ifindex', index)
        net = self.root / 'sys/class/net'
        net.mkdir(parents=True, exist_ok=True)
        alias = net / name
        if not alias.exists():
            alias.symlink_to(self.root / node)
        if marked:
            (self.root / node / 'wireless').mkdir(exist_ok=True)
        if carrier is not None:
            self.write(f'{node}/carrier', carrier)
        if state is not None:
            self.write(f'{node}/operstate', state)
        self.write(f'{node}/statistics/rx_bytes', rx)
        self.write(f'{node}/statistics/tx_bytes', tx)

    def test_detected_only_and_signed_dbm(self):
        self.interface('eth0', carrier=1)
        self.interface('wlan0', carrier=1)
        self.interface('wlp1s0', marked=True, carrier=1)
        self.interface('wlp2s0', marked=True, carrier=0)
        self.write('proc/net/wireless', 'header\n wlan0: 0000 70. -49. -95. 0\n wlp1s0: 0000 60 47 3 0\n wlp2s0: 0000 60 -30 -90 0')
        expected = {'Wi-Fi [wlan0] signal dBm': -49, 'Wi-Fi [wlan0] link state': 1,
                    'Wi-Fi [wlp1s0] link state': 1, 'Wi-Fi [wlp2s0] link state': 0}
        self.assertEqual(self.wifi.sample(100), expected)
        self.assertEqual(Sensors(self.root).sample(100), expected)
        self.assertEqual(Sensors(self.root).temperatures(), {})

    def test_rates_disconnect_and_rebaseline(self):
        def point(ts, rx, tx, carrier=1, index=4):
            self.now = ts
            self.interface('wlan0', marked=True, carrier=carrier, index=index, rx=rx, tx=tx)
            return self.wifi.sample(ts)
        MiB = 1048576
        self.assertEqual(point(100, 20, 30), {'Wi-Fi [wlan0] link state': 1})
        actual = point(120, 20+20*MiB, 30+10*MiB)
        self.assertEqual(actual['Wi-Fi [wlan0] RX MiB/s'], 1)
        self.assertEqual(actual['Wi-Fi [wlan0] TX MiB/s'], .5)
        self.assertEqual(point(140, 1, 2, carrier=0), {'Wi-Fi [wlan0] link state': 0})
        self.assertEqual(point(160, 1, 2), {'Wi-Fi [wlan0] link state': 1})
        self.assertEqual(point(180, 4, 5, index=5), {'Wi-Fi [wlan0] link state': 1})
        self.assertEqual(point(200, 1, 2, index=5), {'Wi-Fi [wlan0] link state': 1})
        self.assertEqual(point(260, 1, 2, index=5), {'Wi-Fi [wlan0] link state': 1})

    def test_sleep_and_unsupported_are_not_zero(self):
        self.interface('wlan0', marked=True, state='dormant')
        self.assertEqual(self.wifi.sample(100), {})
        self.now = 995
        self.interface('wlan0', marked=True, state='dormant', rx=50, tx=60)
        self.assertEqual(self.wifi.sample(120), {})
        self.now += 20
        actual = self.wifi.sample(140)
        self.assertNotIn('Wi-Fi [wlan0] link state', actual)
        self.assertEqual(actual['Wi-Fi [wlan0] RX MiB/s'], 0)

    def test_state_no_guessed_carrier_and_escape_rejected(self):
        self.interface('wlan0', marked=True, state='lowerlayerdown')
        self.interface('wlan1', marked=True, state='up')
        self.interface('wlan2', marked=True, state='unknown')
        outside = self.root / 'outside'
        outside.mkdir()
        (outside / 'wireless').mkdir()
        self.write('outside/carrier', 1)
        (self.root / 'sys/class/net/fake').symlink_to(outside)
        self.assertEqual(self.wifi.sample(100),
                         {'Wi-Fi [wlan0] link state': 0, 'Wi-Fi [wlan1] link state': 1})

if __name__ == '__main__':
    unittest.main()
