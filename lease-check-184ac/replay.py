import ast,sqlite3
from pathlib import Path
from dataclasses import dataclass
from uuid import uuid4
from types import SimpleNamespace
root=Path(__file__).resolve().parent
source=ast.parse((root.parent/'nmd_runtime'/'worker.py').read_text(encoding='utf8'))
source.body=[n for n in source.body if getattr(n,'name','') in ('Claim','claim','give_back') or isinstance(n,ast.Assign) and any(getattr(t,'id','')=='LEASE_SECONDS' for t in n.targets)]
exec(compile(source,'worker.py','exec'))
for variant in ('Lease','Mutant'):
 db=sqlite3.connect(root/(variant+'.sqlite')); time=SimpleNamespace(time=lambda:1000); a=claim(db,'test'); time.time=lambda:1900; b=claim(db,'test'); assert a.page==b.page and a.token!=b.token
 def state(): return db.execute('select token=?,retry_after,retry_after<=1900 from page_claims where board=? and page=?',(b.token,'test',a.page)).fetchone()
 before=state(); assert before==(1,2800,0); count=db.total_changes
 if variant=='Lease': give_back(db,'test',a)
 else:
  with db: db.execute('update page_claims set retry_after=0 where board=? and page=?',('test',a.page))
 after=state(); print(variant,'page',a.page,'before',before,'after',after,'rows',db.total_changes-count); assert after==(before if variant=='Lease' else (1,0,1)); db.close()
