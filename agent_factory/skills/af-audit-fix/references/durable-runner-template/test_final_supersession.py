import unittest
import final_supersession as S
class Supersession(unittest.TestCase):
 def test_every_identity_retained(self):
  d=S.classify({'a':'passed','b':'skipped','c':'passed','d':'passed','e':'passed','f':'skipped'},{'a':'failed','b':'skipped','c':'skipped','e':'passed'})
  self.assertEqual(d['expected_ids'],list('abcdef'));self.assertEqual(d['observed_ids'],list('abce'));self.assertEqual(d['unreported_ids'],list('df'))
  self.assertEqual(set(d['positive_required_test_ids']),set('acd'));self.assertEqual(d['positive_required_test_ids']['a']['reason'],'native failure');self.assertEqual(d['positive_required_test_ids']['c']['reason'],'unexpected positive skip');self.assertEqual(d['positive_required_test_ids']['d']['native_status'],'unreported')
 def test_foreign_identity_rejected(self):
  with self.assertRaisesRegex(ValueError,'foreign'):S.classify({'a':'passed'},{'b':'passed'})
 def test_unknown_status_rejected(self):
  with self.assertRaisesRegex(ValueError,'unknown'):S.classify({'a':'passed'},{'a':'unknown'})
 def test_bad_expected_skip_requires_positive(self):
  self.assertIn('a',S.classify({'a':'skipped'},{'a':'failed'})['positive_required_test_ids'])
 def test_unreported_expected_skip_stays_census(self):
  d=S.classify({'a':'skipped'},{});self.assertEqual(d['unreported_ids'],['a']);self.assertEqual(d['positive_required_test_ids'],{})
if __name__=='__main__':unittest.main()
