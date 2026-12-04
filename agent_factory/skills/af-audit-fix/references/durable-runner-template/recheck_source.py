"""A configured recheck run owns source identity ahead of an old staged audit pin."""
import re

def select_build(configured,*,recheck,staged=None):
 if type(recheck) is not bool:raise ValueError('explicit lane role required')
 if recheck:
  if not isinstance(configured,str) or not re.fullmatch('[a-f0-9]{40}',configured):raise ValueError('exact configured recheck source required')
  return configured
 return staged if staged is not None else configured
