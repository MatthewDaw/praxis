"""Opt-in two-worker read-only batches, bound to a reviewed fixture and exact source.

No custom/mutating test is inferred safe. A coordinator first seals a project-specific
fixture closure review; the conservative AST recognizer then admits visit-only files.
"""
from pathlib import Path
import hashlib,json,os,subprocess

HERE=Path(__file__).resolve().parent
def need(value,message):
 if not value:raise ValueError(message)
def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def ref(path):return {'path':str(Path(path).resolve()),'sha256':digest(path)}
def artifact(root,value):
 p=Path(value['path']).resolve();need(p.is_relative_to(root),'foreign read-only artifact');need(digest(p)==value['sha256'],'read-only artifact changed');return json.loads(p.read_text())
def git(tree,*args):
 r=subprocess.run(['git','-C',str(tree),*args],capture_output=True,text=True,timeout=30);need(r.returncode==0,'read-only source unavailable');return r.stdout.strip()
def source(tree,sha):
 need(git(tree,'rev-parse','HEAD')==sha and not git(tree,'status','--porcelain'),'read-only source dirty or drifted')
def files_match(tree,files):
 for name,value in files.items():
  p=(tree/name).resolve();need(p.is_relative_to(tree) and digest(p)==value,'reviewed read-only file changed')
def prepare_manifest(root,tree,sha,specs):
 root=Path(root).resolve();tree=Path(tree).resolve();source(tree,sha)
 approval_path=root/'shared/readonly-parallel-approvals'/(sha+'.json');approval=json.loads(approval_path.read_text())
 need(approval.get('schema')==1 and approval.get('approved') is True and approval.get('approved_by')=='coordinator' and approval.get('sha')==sha,'explicit source-specific fixture review absent')
 need(approval.get('workers')==2 and approval.get('readonly_helpers') and approval.get('review') and approval.get('fixture') in approval['readonly_helpers'],'read-only fixture semantics review absent')
 files_match(tree,approval['readonly_helpers'])
 need(os.environ.get(approval.get('baseline_update_env','BROWSER_UPDATE_BASELINE'))!='1','baseline update cannot run concurrently')
 compiler=(tree/approval['typescript_module']).resolve();need(compiler.is_relative_to(tree),'foreign TypeScript dependency')
 tool=HERE/'readonly_specs.cjs';r=subprocess.run(['node',str(tool),'--typescript',str(compiler),'--tree',str(tree),'--fixture',approval['fixture'],'--keys',','.join(approval.get('argument_keys',['id','role','path','variant'])),'--call',approval.get('fixture_call','visit'),*specs],capture_output=True,text=True,timeout=60)
 need(r.returncode==0,'read-only syntax collection failed');selected=json.loads(r.stdout)['selected'];need(len(selected)==len(set(selected)) and set(selected)<=set(specs),'read-only collection differs')
 source(tree,sha)
 return {'schema':1,'approved':True,'approved_by':'coordinator','sha':sha,'workers':2,'approval':ref(approval_path),'classifier':ref(tool),'files':{f:digest(tree/f) for f in selected},'readonly_helpers':approval['readonly_helpers'],'fixture':approval['fixture'],'update_baseline':False}
def authorized(root,tree,sha,files,authority_ref):
 try:
  root=Path(root).resolve();tree=Path(tree).resolve();source(tree,sha);m=artifact(root,authority_ref);approval=artifact(root,m['approval'])
  need(m.get('schema')==1 and m.get('approved') is True and m.get('approved_by')=='coordinator' and m.get('workers')==2 and m.get('sha')==sha and m.get('update_baseline') is False,'read-only authority differs')
  need(approval.get('approved') is True and approval.get('approved_by')=='coordinator' and approval.get('sha')==sha and approval.get('workers')==2 and approval.get('readonly_helpers')==m['readonly_helpers'] and approval.get('fixture') in m['readonly_helpers'] and approval.get('fixture')==m['fixture'] and approval.get('review'),'read-only review differs')
  need(Path(m['classifier']['path']).resolve()==HERE/'readonly_specs.cjs' and digest(HERE/'readonly_specs.cjs')==m['classifier']['sha256'],'read-only classifier changed')
  need(isinstance(files,list) and files and len(files)==len(set(files)) and all(f in m['files'] for f in files),'mixed, empty or unclassified batch')
  need(os.environ.get(approval.get('baseline_update_env','BROWSER_UPDATE_BASELINE'))!='1','baseline update cannot run concurrently')
  files_match(tree,{f:m['files'][f] for f in files});files_match(tree,m['readonly_helpers']);return True
 except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError):return False
