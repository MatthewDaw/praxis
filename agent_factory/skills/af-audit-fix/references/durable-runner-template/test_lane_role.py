import unittest
from lane_role import audit_cleanup_allowed

class CurrentRole(unittest.TestCase):
 def test_only_original_audit_cleanup_is_allowed(self):
  for role in (None,'audit'):self.assertTrue(audit_cleanup_allowed(role))
  for role in ('recheck','repair','','unknown',False,1,{},[]):self.assertFalse(audit_cleanup_allowed(role))
 def test_retained_audit_membership_cannot_override_current_role(self):
  retained_audit_lanes=[1,4,8];current={1:'recheck',4:'repair',8:'audit'}
  self.assertEqual([n for n in retained_audit_lanes if audit_cleanup_allowed(current[n])],[8])
if __name__=='__main__':unittest.main()
