import unittest
from run_external import groups, summarize


class ExternalReportTests(unittest.TestCase):
    def test_unknown_is_never_counted_as_agreement(self):
        def row(predicted, actual):
            return {'prediction': {'status': predicted, 'elapsed_seconds': 0},
                    'compiler': {'status': actual, 'seconds': 0}}
        result = summarize([row('pass', 'pass'), row('fail', 'fail'),
                            row('unknown', 'pass'), row('unknown', 'fail'),
                            row('pass', 'fail'), row('fail', 'pass'), row('unknown', 'timeout')])
        self.assertEqual((result['matches'], result['wrong'], result['unknown']), (2, 2, 2))
        self.assertEqual(result['infrastructure_errors'], 1)
        self.assertEqual(result['actual']['pass']['unknown'], 1)
        self.assertEqual(result['actual']['fail']['unknown'], 1)

    def test_groups_preserve_order_without_duplicate_or_repeated_sources(self):
        result = groups(['a.cpp', 'b.cpp', 'c.cpp', 'd.cpp'])
        self.assertEqual(len(result), 22)
        self.assertEqual(len({tuple(r) for r in result}), 22)
        self.assertTrue(all(len(set(r)) == len(r) for r in result))
        for row in result:
            self.assertIn(list(reversed(row)), result)
        self.assertEqual(groups(['a.cpp', 'b.cpp']), [['a.cpp', 'b.cpp'], ['b.cpp', 'a.cpp']])
