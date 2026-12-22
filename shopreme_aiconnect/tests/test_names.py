"""The software underneath is never named in anything Claude or a person receives.

Reads this app's own words: tool texts, instructions, messages, pages, translations and record labels.
Import lines and comments are code, and are not sent anywhere. Runs without a site or a database.
"""

import ast
import csv
import json
import re
import unittest
from pathlib import Path

APP = Path(__file__).parent.parent
NAMES = re.compile(r"frappe|erpnext|erp\s?next", re.I)


def spoken(path):
    """Every text in a Python file except its explanations (docstrings)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    quiet = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef)) and ast.get_docstring(node):
            quiet.add(id(node.body[0].value))
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in quiet]


class Names(unittest.TestCase):
    def test_python(self):
        for path in APP.rglob("*.py"):
            if "tests" in path.parts:
                continue
            for text in spoken(path):
                self.assertIsNone(NAMES.search(text), f"{path.name}: {text[:80]}")

    def test_pages_translations_and_records(self):
        for path in (*APP.rglob("templates/*.html"), *APP.rglob("translations/*.csv"), *APP.rglob("doctype/**/*.json")):
            self.assertIsNone(NAMES.search(path.read_text(encoding="utf-8")), path.name)

    def test_every_text_is_translated(self):
        used = set()
        for path in (*APP.rglob("signin/*.py"), *APP.rglob("templates/*.html"), *APP.rglob("doctype/**/*.py")):
            used |= set(re.findall(r'\b_\("([^"]+)"\)', path.read_text(encoding="utf-8")))
        self.assertGreater(len(used), 15)
        for lang in ("ar", "fr"):
            with open(APP / "translations" / f"{lang}.csv", encoding="utf-8") as f:
                known = {row[0]: row[1] for row in csv.reader(f)}
            self.assertEqual(used - set(known), set(), lang)

    def test_records_keep_secrets_hidden(self):
        for path in APP.rglob("doctype/**/*.json"):
            for field in json.loads(path.read_text())["fields"]:
                if field["fieldname"] in ("fingerprint", "password_mark"):
                    self.assertEqual(field.get("hidden"), 1)


if __name__ == "__main__":
    unittest.main()
