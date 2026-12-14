# SPDX-License-Identifier: GPL-3.0-or-later
"""Verify driver-reported hardware only, with canonical Linux-style paths."""
import os
import tempfile
import unittest
from pathlib import Path
from telemetry import Sensors, hardware_report
from pulsebench import belongs

class HardwareDetection(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.root=Path(d.name)
        self.addCleanup(d.cleanup)

    def write(self,name,value):
        p=self.root/name
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(str(value),encoding='utf-8')
        return p

    def link(self,name,destination):
        p=self.root/name
        p.parent.mkdir(parents=True,exist_ok=True)
        p.symlink_to(os.path.relpath(self.root/destination,p.parent))

    def gpu(self,index,address,vendor,device,driver):
        path=f'sys/devices/pci0000:00/{address}'
        self.write(f'{path}/vendor',vendor)
        self.write(f'{path}/device',device)
        self.write(f'{path}/class','0x030000')
        (self.root/f'sys/bus/pci/drivers/{driver}').mkdir(parents=True,exist_ok=True)
        self.link(f'{path}/driver',f'sys/bus/pci/drivers/{driver}')
        self.link(f'sys/class/drm/card{index}/device',path)
        return path

    def chip(self,base,index,name,label,value,kind='fan1'):
        p=f'{base}/hwmon/hwmon{index}'
        self.write(p+'/name',name)
        self.write(p+f'/{kind}_input',value)
        self.write(p+f'/{kind}_label',label)
        self.link(f'sys/class/hwmon/hwmon{index}',p)
        return p

    def test_three_distinct_gpus_no_model_guess_no_duplicate_capture(self):
        amd=self.gpu(4,'0000:03:00.0','0x1002','0x7550','amdgpu')
        intel=self.gpu(1,'0000:00:02.0','0x8086','0x1234','i915')
        self.gpu(8,'0000:01:00.0','0x10de','0x5555','nvidia')
        self.link('sys/class/drm/card5/device',amd)
        self.write(amd+'/gpu_busy_percent',23)
        self.write(amd+'/mem_info_vram_used',1<<30)
        self.chip(amd,9,'amdgpu','edge',45000,'temp1')
        self.chip(intel,3,'i915','edge',39000,'temp1')
        found=Sensors(self.root).sample()
        self.assertEqual(len(found),4)
        self.assertEqual({v for k,v in found.items() if k.endswith('°C')},{45,39})
        self.assertTrue(all(belongs(2,k) for k in found))
        self.assertFalse(any('NVIDIA' in k for k in found))
        report=hardware_report(self.root)
        self.assertEqual(report.count('PCI ID:'),3)
        for part in ('driver: nvidia','driver: i915','driver: amdgpu','1002:7550'):
            self.assertIn(part,report)
        self.assertNotIn('9070',report)
        (self.root/'sys/class/drm/card4/device').unlink()
        self.assertEqual(found,Sensors(self.root).sample())
        self.write(amd+'/power/runtime_status','suspended')
        self.assertEqual(set(Sensors(self.root).sample().values()),{39})

    def test_unbound_pci_display_card_is_inventory_only(self):
        path='sys/devices/pci0000:00/0000:09:00.0'
        self.write(path+'/class','0x030200')
        self.write(path+'/vendor','0x10de')
        self.write(path+'/device','0x1234')
        self.link('sys/bus/pci/devices/0000:09:00.0',path)
        report=hardware_report(self.root)
        self.assertIn('NVIDIA 10de:1234',report)
        self.assertIn('driver: not reported · DRM: not exposed',report)
        self.assertEqual(Sensors(self.root).sample(),{})

    def test_identical_labels_same_and_different_devices_remain_distinct(self):
        a='sys/devices/platform/ite.1';b='sys/devices/platform/ite.2'
        path=self.chip(a,1,'it87952','Case Fan',850)
        self.write(path+'/fan2_input',0)
        self.write(path+'/fan2_label','Case Fan')
        second=self.chip(b,2,'it87952','Case Fan',1450)
        reading=Sensors(self.root).sample()
        self.assertEqual(set(reading.values()),{850,0,1450})
        self.assertTrue(all(belongs(3,k) for k in reading))
        # Renumber the hwmon class entry and endpoint, not the physical device.
        (self.root/'sys/class/hwmon/hwmon2').unlink()
        moved=f'{b}/hwmon/hwmon22'
        (self.root/second).rename(self.root/moved)
        self.link('sys/class/hwmon/hwmon22',moved)
        self.assertEqual(Sensors(self.root).sample(),reading)
        self.write(moved+'/fan1_fault',1)
        self.assertEqual(set(Sensors(self.root).sample().values()),{850,0})

    def test_distinct_packages_and_drive_channels(self):
        self.chip('sys/devices/platform/coretemp.0',1,'coretemp','Package',42500,'temp1')
        self.chip('sys/devices/platform/coretemp.1',2,'coretemp','Package',52500,'temp1')
        self.chip('sys/devices/pci0000:00/sda',5,'drivetemp','disk',34500,'temp1')
        found=Sensors(self.root).sample()
        self.assertEqual({v for k,v in found.items() if belongs(0,k)},{42.5,52.5})
        self.assertEqual({v for k,v in found.items() if belongs(4,k)},{34.5})
        self.assertTrue(belongs(0,'CPU °C'))
        self.assertTrue(belongs(2,'GPU usage %'))

    def test_report_uses_real_attributes_and_excludes_serials_and_partitions(self):
        self.write('proc/cpuinfo','model name : Example CPU\nmodel name : Example CPU\n')
        self.write('proc/meminfo','MemTotal: 2097152 kB\n')
        self.write('sys/class/dmi/id/board_name','Test board')
        self.write('sys/class/dmi/id/board_serial','TEST-SECRET')
        self.write('sys/class/block/nvme0n1/device/model','Example SSD')
        self.write('sys/class/block/nvme0n1/device/serial','TEST-SECRET')
        self.write('sys/class/block/nvme0n1p1/partition',1)
        self.write('sys/class/block/loop0/size',15)
        report=hardware_report(self.root)
        for observed in ('Example CPU','Test board','2.00 GiB','Example SSD','No graphics devices reported','No hwmon sensor devices exposed'):
            self.assertIn(observed,report)
        for not_observed in ('TEST-SECRET','nvme0n1p1','loop0','9070'):
            self.assertNotIn(not_observed,report)
        self.assertEqual(report.count('Example CPU'),1)
        self.assertEqual(Sensors(self.root).sample(),{}) # no actual sensor readings

    def test_detected_block_device_rate_not_limited_to_known_names(self):
        self.write('sys/class/block/dm-0/size',100)
        self.write('proc/diskstats','253 0 dm-0 1 0 100 1 1 0 200 1 0 0 0')
        sensor=Sensors(self.root)
        self.assertEqual(sensor.sample(100),{})
        self.write('proc/diskstats','253 0 dm-0 2 0 41060 1 2 0 82120 1 0 0 0')
        values=sensor.sample(120)
        self.assertEqual(len(values),3)
        self.assertEqual(next(v for k,v in values.items() if k.endswith(" busy %")),0)
        self.assertEqual(set(values.values()),{0,1,2})
        self.assertTrue(all(k.startswith('dm-0 [') and belongs(4,k) for k in values))

    def test_broken_or_out_of_sys_links_not_detected(self):
        self.write('outside/name','outside')
        self.write('outside/fan1_input',1234)
        self.link('sys/class/hwmon/hwmon1','outside')
        self.link('sys/class/hwmon/hwmon2','sys/missing')
        self.assertEqual(Sensors(self.root).sample(),{})
        self.assertNotIn('outside',hardware_report(self.root))

    def test_memory(self):
        self.write('proc/meminfo','MemTotal: 8388608 kB\nMemAvailable: 6291456 kB')
        self.write('run/udev/data/+dmi:id','''E:MEMORY_ARRAY_NUM_DEVICES=2
E:MEMORY_DEVICE_0_PRESENT=0
E:MEMORY_DEVICE_1_SIZE=17179869184
E:MEMORY_DEVICE_1_TYPE=DDR5
E:MEMORY_DEVICE_1_SERIAL_NUMBER=SECRET
E:MEMORY_DEVICE_1_CONFIGURED_SPEED_MTS=6000''')
        report=hardware_report(self.root)
        self.assertIn('Installed RAM: 16 GiB',report)
        self.assertIn('DDR5 · 6000 MT/s',report)
        self.assertNotIn('SECRET',report)
        data=Sensors(self.root).sample()
        self.assertEqual({k:v for k,v in data.items() if belongs(9,k)},
            {'RAM used %':25,'RAM available GiB':6,'RAM usable GiB':8,'RAM used GiB':2})
        self.assertFalse(belongs(9,'GPU VRAM used GiB'))

    def test_incomplete_memory(self):
        self.write('proc/meminfo','MemTotal: 900 kB\nMemAvailable: 901 kB')
        self.write('run/udev/data/+dmi:id','E:MEMORY_ARRAY_NUM_DEVICES=4\nE:MEMORY_DEVICE_1_SIZE=17179869184')
        self.assertIn('Installed RAM: Not reported',hardware_report(self.root))
        self.assertNotIn('RAM used %',Sensors(self.root).sample())

if __name__=='__main__': unittest.main()
