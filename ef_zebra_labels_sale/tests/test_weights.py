import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from weights import unit_weight_text


class TestWeights(unittest.TestCase):
    def test_text(self):
        self.assertEqual(unit_weight_text(100, 5, 4), "5.00 lb / 2.27 kg")

    def test_guards(self):
        for args in ((0, 5, 4), (10, 0, 4), (10, 5, 0), (None, 1, 1)):
            self.assertEqual(unit_weight_text(*args), "")


if __name__ == "__main__":
    unittest.main()
