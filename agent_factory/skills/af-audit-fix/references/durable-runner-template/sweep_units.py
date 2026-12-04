"""Keep related unit checks together inside the existing bounded sweep window."""
def take(cases,unit_by_case,goal,max_cases):
 if not isinstance(cases,list) or len(cases)!=len(set(cases)) or any(not isinstance(x,str) or not x for x in cases):raise ValueError('unique explicit case selection required')
 if type(goal) is not int or type(max_cases) is not int or not 1<=goal<=max_cases:raise ValueError('positive bounded window required')
 if not isinstance(unit_by_case,dict):raise ValueError('explicit unit map required')
 groups={}
 for case in cases:
  unit=unit_by_case.get(case)
  if unit is not None and (not isinstance(unit,str) or not unit):raise ValueError('invalid unit identity')
  groups.setdefault(('unit',unit) if unit else ('case',case),[]).append(case)
 selected=[]
 for group in groups.values():
  if not selected:
   if len(group)>max_cases:return group[:max_cases] # oversized unit retains its existing case order
   selected.extend(group) # one whole unit may exceed the target share, never the hard window cap
  elif len(selected)+len(group)<=goal:
   selected.extend(group)
  if len(selected)>=goal:break
 return selected

def partition(cases,unit_by_case,goal,max_cases):
 pending=list(cases);windows=[]
 while pending:
  selected=take(pending,unit_by_case,goal,max_cases)
  if not selected:raise ValueError('nonempty sweep selection made no progress')
  windows.append(selected);chosen=set(selected);pending=[x for x in pending if x not in chosen]
 return windows
