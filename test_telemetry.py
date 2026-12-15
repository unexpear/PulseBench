# SPDX-License-Identifier: GPL-3.0-or-later
import os, tempfile, time, unittest
from pathlib import Path
from telemetry import PERIOD, RETENTION, Sensors, connect, history, prepare, record
from pulsebench import Collector

class Telemetry(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
    def write(self, name, content):
        p=self.root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(str(content))

    def test_socket_power_fallback_per_package(self):
        hw='sys/class/hwmon/hwmon7/'
        rapl='sys/class/powercap/intel-rapl:0/'
        self.write(hw+'name','zenergy')
        self.write(rapl+'name','package-0')
        self.write('sys/class/powercap/intel-rapl:1/name','package-1')
        s=Sensors(self.root,period=1)
        def sample(t):
            # The second package has no readable RAPL counter. It has two
            # labels for the same socket and a much larger per-core reading.
            for i,label in enumerate(['Ecore000','Esocket0','Esocket01','Esocket1'],1):
                self.write(hw+f'energy{i}_label',label)
                self.write(hw+f'energy{i}_input',int(t*1_000_000*(400 if i==1 else 65)))
            self.write(rapl+'energy_uj',int(t*42_000_000))
            return s.sample(t)
        self.assertFalse(sample(1))
        power=sample(1.5)
        self.assertEqual(len(power),2)
        self.assertEqual(power['CPU package-1 [zenergy] average W'],65)
        self.assertEqual(next(v for k,v in power.items() if k.startswith('CPU package-0 [')),42)
        self.assertNotIn('CPU package-0 [zenergy] average W',power)
        # Losing RAPL must not subtract one driver's baseline from another.
        (self.root/(rapl+'energy_uj')).unlink()
        self.assertEqual(s.sample(2),{'CPU package-1 [zenergy] average W':0})
        self.write(hw+'energy2_input',162_500_000)
        self.assertEqual(s.sample(3)['CPU package-0 [zenergy] average W'],65)

    def test_socket_energy_gaps_resets_and_bad_units(self):
        hw='sys/class/hwmon/hwmon0/'
        self.write(hw+'name','zenergy')
        self.write(hw+'energy1_label','Esocket0')
        s=Sensors(self.root,period=1)
        def sample(t,value):
            self.write(hw+'energy1_input',value)
            out={}
            s.power(out,t)
            return list(out.values())
        self.assertEqual(sample(10,8_000_000),[])
        self.assertEqual(sample(11,130_000_000),[122])
        self.assertEqual(sample(12,1_000_000),[])  # reset
        self.assertEqual(sample(13,31_000_000),[30])
        self.assertEqual(sample(13,32_000_000),[])
        self.assertEqual(sample(12,33_000_000),[])
        self.assertEqual(sample(18,36_000_000),[])
        for invalid in ('NaN','1.2','1 J',-1,2**64):
            self.assertEqual(sample(19,invalid),[])
            self.assertEqual(sample(20,50_000_000),[])
        self.write(hw+'name','other')
        self.assertEqual(sample(21,60_000_000),[])

    def test_powercap_counter_wrap_and_reset(self):
        hw='sys/class/powercap/intel-rapl:0/'
        self.write(hw+'name','package-0')
        self.write(hw+'max_energy_range_uj',1_000_000_000)
        s=Sensors(self.root,period=1)
        def sample(t,energy):
            self.write(hw+'energy_uj',energy)
            out={}
            s.power(out,t)
            return list(out.values())
        self.assertEqual(sample(1,990_000_000),[])
        self.assertEqual(sample(2,15_000_000),[25])
        self.assertEqual(sample(3,1_000_000),[])

    def test_complete_fixture(self):
        self.write('proc/stat','cpu 100 0 50 850 0 0 0 0')
        self.write('proc/meminfo','MemTotal: 33554432 kB\nMemAvailable: 25165824 kB')
        self.write('proc/diskstats','259 0 nvme0n1 1 0 2048 1 1 0 4096 1 0 0 0')
        self.write('sys/class/hwmon/hwmon0/name','k10temp')
        self.write('sys/class/hwmon/hwmon0/temp1_input','41250')
        self.write('sys/class/hwmon/hwmon1/name','it87952')
        self.write('sys/class/hwmon/hwmon1/fan1_input','1250')
        self.write('sys/class/hwmon/hwmon1/fan1_label','Case')
        self.write('sys/class/hwmon/hwmon2/name','spd5118')
        self.write('sys/class/hwmon/hwmon2/temp1_input','38000')
        self.write('sys/class/hwmon/hwmon3/name','nvme')
        self.write('sys/class/hwmon/hwmon3/temp1_input','32000')
        for index,vram in [(0,512*1024**2),(1,16*1024**3)]:
            p=f'sys/class/drm/card{index}/device/'
            self.write(p+'vendor','0x1002')
            self.write(p+'device','0x7550' if index else '0x13c0')
            self.write(p+'mem_info_vram_total',vram)
            self.write(p+'mem_info_vram_used',vram//2)
            self.write(p+'gpu_busy_percent',71 if index else 42)
            self.write(p+'hwmon/hwmon1/name','amdgpu')
            self.write(p+'hwmon/hwmon1/temp1_input',41000)
            self.write(p+'hwmon/hwmon1/temp2_label','junction')
            self.write(p+'hwmon/hwmon1/temp2_input',62000)
            self.write(p+'hwmon/hwmon1/power1_average',177000000)
        self.write('sys/class/powercap/intel-rapl:0/name','package-0')
        self.write('sys/class/powercap/intel-rapl:0/energy_uj',1000000)
        s=Sensors(self.root)
        first=s.sample(100)
        self.assertEqual(first['GPU [card1] AMD 1002:7550 usage %'],71)
        self.assertEqual(first['GPU [card0] AMD 1002:13c0 usage %'],42)
        self.assertEqual(next(v for k,v in first.items() if k.startswith('GPU [card1]') and k.endswith('(junction) °C')),62)
        self.assertEqual(first['GPU [card1] AMD 1002:7550 VRAM used GiB'],8)
        self.assertEqual(first['GPU [card1] AMD 1002:7550 VRAM used %'],50)
        self.assertEqual(first['GPU [card1] AMD 1002:7550 VRAM total GiB'],16)
        self.assertEqual(next(v for k,v in first.items() if k.startswith('GPU [card1]') and k.endswith('power1 average W')),177)
        self.assertEqual(first['CPU k10temp [hwmon0] temp1 °C'],41.25)
        self.assertEqual(first['it87952 [hwmon1] fan1 (Case) RPM'],1250)
        self.assertEqual(first['RAM used GiB'],8)
        self.assertEqual(first['RAM spd5118 [hwmon2] temp1 °C'],38)
        self.assertEqual(first['nvme [hwmon3] temp1 drive °C'],32)
        self.assertNotIn('CPU usage %',first)
        self.write('proc/stat','cpu 130 0 70 900 0 0 0 0')
        self.write('proc/diskstats','259 0 nvme0n1 2 0 43008 1 2 0 86016 1 0 0 0')
        self.write('sys/class/powercap/intel-rapl:0/energy_uj',421000000)
        second=s.sample(120)
        self.assertEqual(second['CPU usage %'],50)
        self.assertEqual(second['nvme0n1 read MiB/s'],1)
        self.assertEqual(second['nvme0n1 write MiB/s'],2)
        self.assertEqual(next(v for k,v in second.items() if k.startswith('CPU package-0 [') and k.endswith(' average W')),21)
        self.write('sys/class/drm/card1/device/power/runtime_status','suspended')
        third=s.sample(200)
        self.assertFalse(any(k.startswith('GPU [card1]') for k in third))
        self.assertEqual(third['GPU [card0] AMD 1002:13c0 usage %'],42)
        self.assertNotIn('nvme0n1 read MiB/s',third)
    def test_separate_dimms_and_ssds_with_real_hwmon_layout(self):
        for n,(path,name,label,temp) in enumerate([
            ('pci/nvme/nvme0','nvme','nvme0 drive °C',31),
            ('pci/nvme/nvme1','nvme','nvme1 drive °C',42),
            ('i2c-0/0-0050','spd5118','RAM sensor 0-0050 °C',38),
            ('i2c-0/0-0051','spd5118','RAM sensor 0-0051 °C',40),
        ]):
            rel=f'sys/devices/{path}/hwmon/hwmon{n}'
            self.write(rel+'/name',name)
            self.write(rel+'/temp1_input',temp*1000)
            link=self.root/f'sys/class/hwmon/hwmon{n}'
            link.parent.mkdir(parents=True,exist_ok=True)
            link.symlink_to(self.root/rel,target_is_directory=True)
        out=Sensors(self.root).sample()
        self.assertEqual(len(out),4)
        for label,value in [('nvme0',31),('nvme1',42),('0-0050',38),('0-0051',40)]:
            self.assertEqual(next(v for k,v in out.items() if f'[{label}/' in k),value)
    def test_cpu_load_does_not_average_across_sleep(self):
        self.write('proc/stat','cpu 100 0 50 850 0 0 0 0')
        s=Sensors(self.root)
        s.sample(100)
        self.write('proc/stat','cpu 180 0 70 900 0 0 0 0')
        self.assertNotIn('CPU usage %',s.sample(200))

    def test_missing_readings_not_zero(self):
        self.write('proc/stat','cpu 1 2 3 INVALID')
        self.write('sys/class/hwmon/hwmon0/name','k10temp')
        self.write('sys/class/hwmon/hwmon0/temp1_input','NaN')
        self.assertEqual(Sensors(self.root).sample(),{})
    def test_retention_and_exact_values(self):
        now=time.time();p=self.root/'data';prepare(p)
        with connect(p) as db:
            db.execute("INSERT OR REPLACE INTO preferences VALUES('retention_days',7)")
            record(db,now-RETENTION-1,{'CPU °C':99})
            record(db,now,{'CPU °C':41.125});record(db,now+20,{'CPU °C':39})
        prepare(p)
        with connect(p) as db:self.assertEqual(history(db,0,now+21),[(now,{'CPU °C':41.125}),(now+20,{'CPU °C':39})])
    def test_pause_and_resume(self):
        p=self.root/'data';prepare(p); worker=Collector(p)
        worker.start()
        try:
            time.sleep(.25);worker.set_paused(True);time.sleep(.18)
            with connect(p) as db:self.assertEqual(len(history(db,0,time.time())),1)
            worker.set_paused(False);time.sleep(.25)
            with connect(p) as db:self.assertEqual(len(history(db,0,time.time())),2)
            self.assertFalse(worker.error)
            self.assertEqual(PERIOD,20)
        finally:worker.close();worker.join(3)

    def test_cadence_survives_mixed_history_and_pause(self):
        from capture_ui import jumps
        from telemetry import set_recording_period
        p=self.root/'history';prepare(p)
        with connect(p) as db:
            for t,v,period in [(0,10,20),(20,20,20),(40,30,1),(41,40,1),(47,50,1)]:
                record(db,t,{'CPU °C':v},period)
            set_recording_period(db,2)
            rows=history(db,0,47)
            self.assertEqual([v.period for _,v in rows],[20,20,1,1,1])
            self.assertEqual(list(jumps(rows,'CPU °C')),[(20,20),(41,40)])
            self.assertEqual(history(db,41,47)[0][1].period,1)
        worker=Collector(p)
        worker.set_paused(True)
        worker.start()
        try:
            time.sleep(.12)
            self.assertIsNone(worker.last_saved)
            self.assertEqual(worker.period,2)
            worker.set_period(1)
            self.assertTrue(worker.paused)
            worker.set_paused(False)
            time.sleep(.25)
            self.assertIsNotNone(worker.last_saved)
            self.assertFalse(worker.error)
        finally:worker.close();worker.join(3)

if __name__=='__main__': unittest.main(verbosity=2)
