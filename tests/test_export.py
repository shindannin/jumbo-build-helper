import json
from pathlib import Path
import tempfile
import unittest
from jumbo_helper.export import export_partition


class ExportTests(unittest.TestCase):
    def test_preserves_group_order_and_refuses_to_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);a=root/'a.cpp';b=root/'b.cpp'
            a.write_text('int a;');b.write_text('int b;')
            result={'verified':True,'best_groups':[[str(b),str(a)]]}
            files=export_partition(result,root/'output',['compiler','{source}'])
            self.assertEqual(files[0].read_text(),f'#include "{b.as_posix()}"\n#include "{a.as_posix()}"\n')
            manifest=json.loads((root/'output/manifest.json').read_text())
            self.assertEqual(manifest['groups'],result['best_groups'])
            with self.assertRaises(FileExistsError):export_partition(result,root/'output')

    def test_rejects_unverified_or_duplicate_sources_before_writing(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);a=root/'a.cpp';a.write_text('int a;')
            for result in [{'verified':False,'best_groups':[[str(a)]]},
                           {'verified':True,'best_groups':[[str(a)],[str(a)]]}]:
                with self.assertRaises(ValueError):export_partition(result,root/'output')
                self.assertFalse((root/'output').exists())
