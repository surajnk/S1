# -*- coding: utf-8 -*-
# Plain unittest, no Odoo needed:  cd ef_zebra_labels_sale/tests && python3 -m unittest test_retail_seed
import os
import re
import unittest
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(os.path.dirname(HERE), "data", "label_templates_retail.xml")
SIZES = {
    "ART640": (2.5, 1), "BRA540": (2, 1.5), "HER510": (2.5, 1), "JOS515": (4, 1.5),
    "KLA500-PKG": (4, 2), "LIN525-PACK": (2.5, 1), "LIN525-CASE": (4, 2),
    "SOU540-PACK": (2.5, 1), "SOU540-CASE": (2.5, 1), "SOU540-SKID": (4, 8),
}


class TestRetailSeed(unittest.TestCase):
    def setUp(self):
        self.recs = {}
        for rec in ET.parse(DATA).getroot().findall("record"):
            f = (lambda r: lambda n: r.find("field[@name='%s']" % n))(rec)
            self.recs[f("code").text] = (f, rec)

    def test_codes_and_sizes(self):
        self.assertEqual(sorted(self.recs), sorted(SIZES))
        for code, (w, h) in SIZES.items():
            f = self.recs[code][0]
            self.assertEqual((float(f("label_width_in").text), float(f("label_height_in").text)), (w, h), code)

    def test_every_placeholder_has_a_variable(self):
        for code, (f, _rec) in self.recs.items():
            body = f("zpl_body").text
            used = set(re.findall(r"\{\{\s*(\w+)\s*\}\}", body)) - {"copies"}
            defined = set(re.findall(r"'name': '(\w+)'", f("variable_ids").get("eval")))
            if f("input_ids") is not None:
                defined |= set(re.findall(r"'name': '(\w+)'", f("input_ids").get("eval")))
            self.assertEqual(used, defined, code)

    def test_no_wrapper_or_size_commands(self):
        for code, (f, _rec) in self.recs.items():
            body = f("zpl_body").text
            for cmd in ("^XA", "^XZ", "^LL", "^PW"):
                self.assertNotIn(cmd, body, code)
            self.assertTrue(body.rstrip().endswith("^PQ{{ copies }}"), code)

    def test_plain_text_lines_are_prefilled_inputs(self):
        expected = {"BRA540": 1, "HER510": 1, "KLA500-PKG": 9}
        for code, count in expected.items():
            ev = self.recs[code][0]("input_ids").get("eval")
            self.assertEqual(len(re.findall(r"'default_value': '[^']+'", ev)), count, code)
        self.assertIn("'default_value': 'Lot: Q12015TP'", self.recs["KLA500-PKG"][0]("input_ids").get("eval"))
        for fixed in ("LEATHERETTE", "Q12015TP", "250 pcs", "378328", "002798"):
            self.assertNotIn(fixed, self.recs["KLA500-PKG"][0]("zpl_body").text)

    def test_variable_sources_use_known_syntax(self):
        for code, (f, _rec) in self.recs.items():
            for expr in re.findall(r"'expression': '([^']*)'", f("variable_ids").get("eval")):
                self.assertTrue(re.search(r"\{[a-z_.0-9]+(:[^}]*)?\}", expr), (code, expr))


if __name__ == "__main__":
    unittest.main()
