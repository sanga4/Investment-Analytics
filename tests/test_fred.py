import unittest
from flights.fred.main import normalize

class TestNormalize(unittest.TestCase):
    def test_missing(self):
        p={'observations':[{'date':'2020-01-01','realtime_start':'2026-12-29','realtime_end':'2026-12-29','value':'1.25'},{'date':'2020-01-02','realtime_start':'2026-12-29','realtime_end':'2026-12-29','value':'.'}]}
        r=normalize([p]); self.assertEqual(r[0][3],1.25); self.assertIsNone(r[1][3])
    def test_empty(self):
        with self.assertRaises(ValueError): normalize([{'observations':[]}])
