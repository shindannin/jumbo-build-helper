import unittest
from jumbo_helper.diagnostics import compile_codes, link_code


class DiagnosticCodesTests(unittest.TestCase):
    def test_classifies_reported_errors_only(self):
        self.assertEqual(compile_codes('a.cpp(4): error C4005: x\nb.cpp:3: error: redefinition of f', 2), ['JBH-C101', 'JBH-C102'])
        self.assertEqual(compile_codes('a.cpp:4: error: reference to x is ambiguous', 2), ['JBH-C103'])
        self.assertEqual(compile_codes('a.cpp:4: note: redefinition of f', 2), ['JBH-C199'])
        self.assertEqual(compile_codes('a.cpp(4): error C4005: x', 1), ['JBH-C000'])

    def test_distinguishes_object_evidence(self):
        self.assertEqual(link_code('jumbo_0030.obj : error LNK2005: x は既に jumbo_0038.obj で定義されています'), 'JBH-L201')
        self.assertEqual(link_code('m.lib(jumbo_0038.obj) : warning LNK4006: x already defined in helper.obj'), 'JBH-L200')
        self.assertEqual(link_code('ld: jumbo_0038.o: multiple definition of x; jumbo_0030.o: first defined here'), 'JBH-L201')
        self.assertIsNone(link_code('LINK : fatal error LNK1120: 1 unresolved externals'))
