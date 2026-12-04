import collections,unittest
import sweep_units as S
class Units(unittest.TestCase):
 def test_related_eleven_stays_whole_in_twenty_cap(self):
  cases=[f'A{i}'for i in range(12)]+[f'B{i}'for i in range(11)]+['C'];mapping={c:c[0]for c in cases}
  windows=S.partition(cases,mapping,20,20)
  self.assertEqual(windows[0],cases[:12]+['C']);self.assertEqual(windows[1],[f'B{i}'for i in range(11)])
 def test_large_whole_unit_exceeds_share_not_hard_cap(self):
  cases=[f'A{i}'for i in range(11)]+[f'B{i}'for i in range(8)];mapping={c:c[0]for c in cases}
  self.assertEqual(S.take(cases,mapping,6,20),cases[:11])
 def test_oversized_unit_retains_order_and_all_remainder(self):
  cases=[f'A{i}'for i in range(25)]+['B'];mapping={c:c[0]for c in cases};windows=S.partition(cases,mapping,6,20)
  self.assertEqual(windows[0],cases[:20]);self.assertEqual(windows[1],cases[20:]);self.assertTrue(all(len(w)<=20 for w in windows))
 def test_all95_ids_preserved_disjoint_under_every_normal_share(self):
  cases=[f'C{i}'for i in range(95)];mapping={c:'U'+str(i//11)for i,c in enumerate(cases)}
  for goal in range(6,21):
   windows=S.partition(cases,mapping,goal,20);flattened=[c for w in windows for c in w]
   self.assertEqual(collections.Counter(flattened),collections.Counter(cases));self.assertEqual(len(set(flattened)),95);self.assertTrue(all(0<len(w)<=20 for w in windows))
   self.assertTrue(all(sum(any(c in w for c in group)for w in windows)==1 for group in [[c for c in cases if mapping[c]==unit]for unit in set(mapping.values())]))
 def test_unknown_units_remain_independent(self):self.assertEqual(S.partition(['A','B','C'],{},2,20),[['A','B'],['C']])
 def test_bad_selection_and_bounds_refuse(self):
  for cases,mapping,goal,cap in [(['A','A'],{},2,20),([''],{},1,20),(['A'],{},0,20),(['A'],{},21,20),(['A'],{},True,20),(['A'],{'A':1},1,20)]:
   with self.assertRaises(ValueError):S.take(cases,mapping,goal,cap)
if __name__=='__main__':unittest.main()
