"""Keep the desktop and browser English catalog aligned with UI sources."""
import json
from pathlib import Path
import re
import unittest
from xml.etree import ElementTree

from launch_config import SCHEMA


ROOT = Path(__file__).resolve().parents[1]


class LanguageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.en = json.loads((ROOT / 'web/en.json').read_text(encoding='utf-8'))

    def test_launch_schema(self):
        labels = {SCHEMA['note']}
        for field in SCHEMA['fields']:
            labels.update(field[k] for k in ('group', 'label', 'hint') if field.get(k))
            labels.update(field.get('choice_labels', {}).values())
        self.assertFalse(labels.difference(self.en))

    def test_static_card_labels(self):
        root = ElementTree.parse(ROOT / 'desktop/Card.xaml')
        for element in root.iter():
            for value in [*element.attrib.values(), (element.text or '').strip()]:
                if re.search('[一-鿿]', value) and value != '简体中文':
                    self.assertIn(value, self.en)

    def test_translation_calls(self):
        for filename in ('web/app.js', 'web/launch-editor.js'):
            code = (ROOT / filename).read_text(encoding='utf-8')
            for key in re.findall(r"\btr\('([^']*)'\)", code):
                self.assertIn(key, self.en)
        code = (ROOT / 'desktop/Desktop.cs').read_text(encoding='utf-8')
        for literal in re.findall(r'\bT\(("(?:[^"\\]|\\.)*")\)', code):
            self.assertIn(json.loads(literal), self.en)

    def test_message_placeholders(self):
        for key, value in self.en.items():
            self.assertEqual(key.count('{0}'), value.count('{0}'), key)
