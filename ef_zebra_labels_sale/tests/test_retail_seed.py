# -*- coding: utf-8 -*-
# Plain unittest, no Odoo needed:  cd ef_zebra_labels_sale/tests && python3 -m unittest test_retail_seed
import os
import re
import unittest
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = [os.path.join(os.path.dirname(HERE), "data", n)
        for n in ("label_templates_retail.xml", "label_templates_kla_tam.xml")]
SIZES = {
    "ART640": (2.5, 1), "BRA540": (2, 1.5), "HER510": (2.5, 1), "JOS515": (4, 1.5),
    "KLA500-PKG": (4, 2),  "KLA500-CASE": (4, 2), "TAM500-CASE": (4, 2), "TAM500-PACK": (4, 2), "LIN525-PACK": (2.5, 1), "LIN525-CASE": (4, 2),
    "SOU540-PACK": (2.5, 1), "SOU540-CASE": (2.5, 1), "SOU540-SKID": (4, 8),
}


class TestRetailSeed(unittest.TestCase):
    def setUp(self):
        self.recs = {}
        for path in DATA:
            for rec in ET.parse(path).getroot().findall("record"):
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
            used = set(re.findall(r"\{\{\s*(\w+)\s*\}\}", body)) - {"copies", "printed_at"}
            defined = set(re.findall(r"'name': '(\w+)'", (f("variable_ids").get("eval") if f("variable_ids") is not None else "")))
            if f("input_ids") is not None:
                defined |= set(re.findall(r"'name': '(\w+)'", f("input_ids").get("eval")))
            self.assertEqual(used, defined, code)

    def test_no_wrapper_or_size_commands(self):
        for code, (f, _rec) in self.recs.items():
            body = f("zpl_body").text
            for cmd in ("^XA", "^XZ", "^LL", "^PW"):
                self.assertNotIn(cmd, body, code)
            self.assertTrue(body.rstrip().endswith("^PQ{{ copies }}"), code)

    def test_handwritten_lines_print_blank(self):
        # "Plain text" lines are filled in by hand: no placeholder, no input, just a blank to write on
        for code in ("BRA540", "HER510", "KLA500-PKG"):
            f = self.recs[code][0]
            self.assertIsNone(f("input_ids"), code)
        for code in ("BRA540", "HER510"):
            self.assertIn("^FD____________^FS", self.recs[code][0]("zpl_body").text)
        body = self.recs["KLA500-PKG"][0]("zpl_body").text
        for caption in ("Thickness: ______", "Corners: ______", "Lot: ______", "Qty: _____ Sheets Per Pack"):
            self.assertIn("^FD%s^FS" % caption, body)
        for typed in ("LEATHERETTE", "Q12015TP", "250 pcs", "15pt", "Square", "U.S.A."):
            self.assertNotIn(typed, body)
        # barcodes cannot be handwritten: they stay as printed values
        self.assertIn("^FD378328^FS", body)
        self.assertIn("^FD002798^FS", body)

    def test_variable_sources_use_known_syntax(self):
        for code, (f, _rec) in self.recs.items():
            if f("variable_ids") is None:
                continue
            for expr in re.findall(r"'expression': '([^']*)'", f("variable_ids").get("eval")):
                self.assertTrue(re.search(r"\{[a-z_.0-9]+(:[^}]*)?\}", expr), (code, expr))


if __name__ == "__main__":
    unittest.main()
