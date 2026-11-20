import json
from pathlib import Path
import unittest
from jumbo_helper.diagnostics import compile_codes, link_code


class DiagnosticCodesTests(unittest.TestCase):
    def test_classifies_reported_errors_only(self):
        self.assertEqual(compile_codes('a.cpp(4): error C4005: x\nb.cpp:3: error: redefinition of f', 2), ['JBH-C101', 'JBH-C102'])
        self.assertEqual(compile_codes('a.cpp:4: error: reference to x is ambiguous', 2), ['JBH-C103'])
        self.assertEqual(compile_codes('a.cpp:4: note: redefinition of f', 2), ['JBH-C199'])
        self.assertEqual(compile_codes('a.cpp(4): error C4005: x', 1), ['JBH-C000'])

    def test_original_clang_corpus_matches_documented_codes(self):
        root = Path(__file__).resolve().parents[1]
        rows = json.loads((root / 'reports/synthetic-improved-results.json').read_text(encoding='utf-8'))['cases']
        table = (root / 'tests/DIAGNOSTIC_CODES.md').read_text(encoding='utf-8')
        expected = {parts[1]: parts[2].split(' / ') for line in table.splitlines()
                    if line.startswith('|') and ' / ' in line for parts in [line.split('|')]}
        for row in rows:
            compiler = row['compiler']
            label = '✓' if compiler['status']=='pass' else '+'.join(
                c.removeprefix('JBH-C') for c in compile_codes(compiler['diagnostics'],2))
            self.assertEqual(label,expected[row['name']][int(row['direction']=='reverse')],row['name'])

    def test_macro_leak_symptoms_and_native_codes(self):
        self.assertEqual(compile_codes('b.cpp:2: error: arbitrary text\n  2 | #error custom',2),['JBH-C113'])
        self.assertEqual(compile_codes('b.cpp(5): error C2572: メッセージ',2),['JBH-C104'])
        self.assertEqual(compile_codes("t.s:23: Error: symbol `f' is already defined",2),['JBH-C102'])
        self.assertEqual(compile_codes('b.cpp:2: error: arbitrary text',2),['JBH-C199'])

    def test_distinguishes_object_evidence(self):
        self.assertEqual(link_code('jumbo_0030.obj : error LNK2005: x は既に jumbo_0038.obj で定義されています'), 'JBH-L201')
        self.assertEqual(link_code('m.lib(jumbo_0038.obj) : warning LNK4006: x already defined in helper.obj'), 'JBH-L200')
        self.assertEqual(link_code('ld: jumbo_0038.o: multiple definition of x; jumbo_0030.o: first defined here'), 'JBH-L201')
        self.assertIsNone(link_code('LINK : fatal error LNK1120: 1 unresolved externals'))
