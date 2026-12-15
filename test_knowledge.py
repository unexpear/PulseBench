# SPDX-License-Identifier: GPL-3.0-or-later
import unittest,tempfile
from pathlib import Path
import knowledge as k
import fan_pwm as f
from telemetry import Sample
import temp_units as tu

class KnowledgeTests(unittest.TestCase):
    def test_coverage(self):
        model=k.Knowledge()
        model.devices=model.ranges=[]
        model.groups[('CPU',1,2,0)][5].extend([(1100,55,56,40)]*8)
        model.groups[('GPU',2,6,8)][6].extend([(1300,65,68,55)]*4)
        text=' '.join(k.report(model,80))
        self.assertIn('4 of 12 stable',text)
        self.assertIn('No matched fan speeds',text)

    def test_pci(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'pci.ids'
            self.assertFalse(k.pci_names(path,set()))
            path.write_text('1234  Vendor\n\tabcd  Card\n\t\tabcd 1234  Subsystem\nC 01  Class\n\tabcd  Other\n')
            self.assertEqual(k.pci_names(path,{('1234','abcd')}),{('1234','abcd'):'Card'})

    def test_holdout(self):
        before={'CPU temp °C':(82,61),'CPU policy mean MHz':(85,4300),'Case RPM':(82,1200)}
        after={'CPU temp °C':(83,74),'CPU policy mean MHz':(85,3100),'Case RPM':(82,1220)}
        lines=k.baseline([before]*15+[after]*5)
        self.assertEqual(sorted(x.split(' · ')[0] for x in lines),['Above usual','Below usual','Typical'])
        self.assertFalse(k.baseline([before]*15+[{'CPU temp °C':(22,41)}]*5))
        self.assertFalse(k.baseline([before]*8+[after]*3))

    def test_screen(self):
        bands={4:[(900,69,72,40)]*6,5:[(1100,67,72,50)]*6,6:[(1300,66.5,71,60)]*6}
        groups={('CPU',2,8,10):bands}
        result=' '.join(k.cooling(groups,80))
        self.assertIn('diminishing',result)
        self.assertIn('→ 50%',result)
        self.assertNotIn('Quieter trial',str(k.cooling(groups,73)))
        self.assertNotIn('Quieter trial',str(k.cooling({('GPU',1,2,5):{3:bands[4]}},80)))
        old=tu.fahrenheit
        try:
            tu.fahrenheit=True
            self.assertIn('°F',str(k.cooling(groups,80)))
        finally:tu.fahrenheit=old

    def test_sensors(self):
        model=k.Knowledge()
        cfg={'roles':{'Header':'Case'},'binding':'abc','cpu':'CPU t °C','gpu':'GPU [a] t °C'}
        sample=Sample({'Header RPM':1000,'GPU [a] usage %':90,'GPU [b] usage %':0,
            'CPU usage %':24,'GPU [a] power W':153,'GPU [b] power W':3,
            'CPU t °C':56,'GPU [a] t °C':65,f.CASE:50,f.GPU:38,f.CPU:25,f.HEAT:50})
        sample.period=1
        for t in range(30):model.observe(t,sample,cfg)
        self.assertIn(('GPU',2,9,7),model.groups)
        self.assertIn('Header RPM',model.blocks[0])
        broken=Sample(sample)
        broken.period=1
        del broken[f.HEAT]
        for t in range(30,60):model.observe(t,broken,cfg)
        self.assertNotIn('Header RPM',model.blocks[-1])
        for t in (*range(60,76),*range(200,216)):model.observe(t,sample,cfg)
        self.assertEqual(len(model.blocks),2)
        auto=Sample(sample)
        auto.period=1
        auto[f.CPU_START]=auto.pop(f.CPU)
        for t in range(300,330):model.observe(t,auto,cfg)
        self.assertIn('Header RPM',model.blocks[-1])
        for t in range(330,360):model.observe(t,auto if t<345 else sample,cfg)
        self.assertNotIn('Header RPM',model.blocks[-1])
