# SPDX-License-Identifier: GPL-3.0-or-later
import unittest
from curve_tools import template,smooth_points,learn,replay
from fan_pwm import DutyCheck,CPU,GPU,CASE,HEAT,heat_duty
from telemetry import Sample

class CurveLearning(unittest.TestCase):
    def test_shape(self):
        for anchors in ([(25,40),(40,40),(63.5,70),(80,100)],[(0,1),(110,100)],[(i,30) for i in range(64)]):
            points=smooth_points(anchors)
            self.assertLessEqual(len(points),64)
            self.assertTrue(set(anchors)<=set(points))
            self.assertTrue(all(t<u and p<=q for (t,p),(u,q) in zip(points,points[1:])))
        points=smooth_points([(20,20),(80,100)])
        self.assertLess(heat_duty(points,35),40)
        self.assertGreater(heat_duty(points,65),80)
        self.assertIn('50.0%',replay(points,{20:1,80:1}))

    def test_local_rise(self):
        base=template('Quiet',80,40,6)
        p=template('Quiet',80,40,6,{55:(14,11)})
        self.assertGreater(heat_duty(p,55),heat_duty(base,55))
        self.assertEqual(p[-1],base[-1])
        self.assertEqual(template('Quiet',80,40,6,{55:(14,9)}),base)
        rows=[(t,{'temp':55+t%20}) for t in range(300)]
        self.assertGreaterEqual(learn(rows,'temp')[2][55][1],10)

    def test_evidence(self):
        d=Sample({CPU:28,GPU:0,CASE:25})
        d.period=1
        c=DutyCheck()
        for i in range(30):c.observe(i,d)
        self.assertFalse(c.report())
        for i in range(30,50):c.observe(i,d,True)
        self.assertIn('missing',c.report())
        d[HEAT]=40
        for i in [*range(50,60),*range(80,90)]:c.observe(i,d)
        self.assertNotIn('shortfall',c.events)
        for i in range(90,110):c.observe(i,d)
        self.assertEqual(c.events['shortfall'],1)
