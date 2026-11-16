from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from jumbo_helper import Checker
from jumbo_helper.profile_cache import ProfileCache


class ProfileCacheTests(unittest.TestCase):
    def test_roundtrip_and_dependency_drift(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            header = root/'input.h'
            header.write_text('inline int value(){return 1;}\n')
            source = root/'input.cpp'
            source.write_text('#include "input.h"\n')
            checker = Checker()
            checker.prepare([source])
            cache = ProfileCache(root/'cache', checker.analyzer)
            cache.save(checker.profiles[source])
            self.assertEqual(cache.load(source), checker.profiles[source])
            header.write_text('inline int value(){return 2;}\n')
            self.assertIsNone(ProfileCache(root/'cache', checker.analyzer).load(source))
            self.assertIsNone(ProfileCache(root/'cache', checker.analyzer+['-DOTHER']).load(source))

    def test_windows_sdk_environment_invalidates_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root/'input.cpp'
            source.write_text('int value;\n')
            checker = Checker()
            checker.prepare([source])
            with patch.dict('os.environ', {'INCLUDE': 'sdk-a', 'WindowsSDKVersion': '1'}):
                cache = ProfileCache(root/'cache', checker.analyzer)
                cache.save(checker.profiles[source])
                self.assertIsNotNone(cache.load(source))
            with patch.dict('os.environ', {'INCLUDE': 'sdk-b', 'WindowsSDKVersion': '2'}):
                self.assertIsNone(ProfileCache(root/'cache', checker.analyzer).load(source))
