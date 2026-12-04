"""Sparse exact-source worktree and lock-matched hardlinked installed dependencies.
Never silently fall back to a full dependency copy. No source edits or package installs.
"""
import argparse,os,re,subprocess
from pathlib import Path

def git(tree,*args):return subprocess.check_output(['git','-C',str(tree),*args],text=True).strip()
def checkout(repo,target,sha,project):
    repo=Path(repo).resolve();target=Path(target).resolve();part=Path(project)
    if not re.fullmatch('[a-f0-9]{40}',sha) or part.is_absolute() or not part.parts or any(p in ('.','..') for p in part.parts):raise ValueError('exact source and relative project required')
    if target.exists():
        if git(target,'rev-parse','HEAD')!=sha or git(target,'status','--porcelain') or git(target,'config','--bool','core.sparseCheckout')!='true' or git(target,'sparse-checkout','list').splitlines()!=[project]:raise ValueError('existing worktree is not clean exact sparse source')
        return
    target.parent.mkdir(parents=True,exist_ok=True)
    subprocess.run(['git','-C',str(repo),'worktree','add','--no-checkout','--detach',str(target),sha],check=True,capture_output=True)
    subprocess.run(['git','-C',str(target),'sparse-checkout','init','--cone'],check=True,capture_output=True)
    subprocess.run(['git','-C',str(target),'sparse-checkout','set','--',project],check=True,capture_output=True)
    subprocess.run(['git','-C',str(target),'read-tree','-mu','HEAD'],check=True,capture_output=True)
    if git(target,'rev-parse','HEAD')!=sha or git(target,'status','--porcelain'):raise ValueError('prepared source drifted: '+git(target,'status','--porcelain'))

def link_dependencies(source,target):
    source=Path(source).resolve();target=Path(target).resolve()
    want=git(target,'hash-object','package-lock.json')
    stamp_names=('.audit-deps-lock','.debt-canon-lock')
    stamps=[(source/'node_modules'/name).read_text().strip() for name in stamp_names if (source/'node_modules'/name).is_file()]
    if not want or git(source,'hash-object','package-lock.json')!=want or not stamps or any(value!=want for value in stamps):raise ValueError('installed dependency lock provenance differs')
    nodes=[]
    for here,dirs,files in os.walk(source):
        relative=Path(here).relative_to(source)
        if 'node_modules' in dirs:
            node=Path(here)/'node_modules';dirs.remove('node_modules');nodes.append(node)
        if len(relative.parts)>=3:dirs[:]=[]
        else:dirs[:]=[d for d in dirs if not d.startswith('.')]
    if source/'node_modules' not in nodes:raise ValueError('root installed dependency tree missing')
    for node in nodes:
        dest=target/node.relative_to(source)
        if dest.exists() or dest.is_symlink():raise ValueError('dependency destination already exists; retain partial setup for review')
        dest.parent.mkdir(parents=True,exist_ok=True)
        if node.stat().st_dev!=dest.parent.stat().st_dev:raise ValueError('hardlink requires same filesystem; full copy forbidden')
    for node in nodes:
        dest=target/node.relative_to(source)
        subprocess.run(['cp','-al','--',str(node),str(dest)],check=True,capture_output=True)
    if not any((target/'node_modules'/name).is_file() and (target/'node_modules'/name).read_text().strip()==want for name in stamp_names):raise ValueError('linked dependency proof missing')
    return len(nodes)

def main():
    p=argparse.ArgumentParser();s=p.add_subparsers(dest='cmd',required=True)
    c=s.add_parser('checkout');c.add_argument('repo');c.add_argument('target');c.add_argument('sha');c.add_argument('project')
    c=s.add_parser('deps');c.add_argument('source');c.add_argument('target');a=p.parse_args()
    if a.cmd=='checkout':checkout(a.repo,a.target,a.sha,a.project)
    else:print('hardlinked dependency trees:',link_dependencies(a.source,a.target))
if __name__=='__main__':main()
