# -*- coding: utf-8 -*-
# Plain unittest, no Odoo needed:  cd ef_zebra_labels_stock/tests && python3 -m unittest test_stock_seed
import os
import re
import unittest
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(os.path.dirname(HERE), "data", "label_templates.xml")


class TestStockSeed(unittest.TestCase):
    def setUp(self):
        self.recs = {}
        for rec in ET.parse(DATA).getroot().findall("record"):
            f = (lambda r: lambda n: r.find("field[@name='%s']" % n))(rec)
            self.recs[f("code").text] = f

    def test_codes_and_sizes(self):
        self.assertEqual(sorted(self.recs), ["FREEFORM", "LOCATION"])
        self.assertEqual((self.recs["LOCATION"]("label_width_in").text, self.recs["LOCATION"]("label_height_in").text), ("4", "6"))
        self.assertEqual((self.recs["FREEFORM"]("label_width_in").text, self.recs["FREEFORM"]("label_height_in").text), ("4", "8"))

    def test_placeholders_are_defined(self):
        for code, f in self.recs.items():
            used = set(re.findall(r"\{\{\s*(\w+)\s*\}\}", f("zpl_body").text)) - {"copies"}
            defined = set()
            for field in ("variable_ids", "input_ids"):
                node = f(field)
                if node is not None:
                    defined |= set(re.findall(r"'name': '(\w+)'", node.get("eval")))
            self.assertEqual(used, defined, code)

    def test_freeform_lines_limited_to_20(self):
        ev = self.recs["FREEFORM"]("input_ids").get("eval")
        self.assertEqual(re.findall(r"'max_length': (\d+)", ev), ["20"] * 4)
        self.assertEqual(self.recs["FREEFORM"]("single_print").get("eval"), "True")

    def test_no_wrapper_or_size_commands(self):
        for code, f in self.recs.items():
            body = f("zpl_body").text
            for cmd in ("^XA", "^XZ", "^LL", "^PW"):
                self.assertNotIn(cmd, body, code)
            self.assertTrue(body.rstrip().endswith("^PQ{{ copies }}"), code)


if __name__ == "__main__":
    unittest.main()
