import os, re, unittest
import xml.etree.ElementTree as ET
DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "label_templates.xml")


class T(unittest.TestCase):
    def test_placeholders_match_variables(self):
        rec = ET.parse(DATA).getroot().find("record")
        f = lambda n: rec.find("field[@name='%s']" % n)
        used = set(re.findall(r"\{\{\s*(\w+)\s*\}\}", f("zpl_body").text)) - {"copies", "printed_at"}
        self.assertEqual(used, set(re.findall(r"'name': '(\w+)'", f("variable_ids").get("eval"))))
        for c in ("^XA", "^XZ", "^LL", "^PW"):
            self.assertNotIn(c, f("zpl_body").text)
