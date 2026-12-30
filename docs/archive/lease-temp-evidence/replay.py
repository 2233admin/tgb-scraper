import sqlite3, sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import nmd_runtime.worker as worker
for mutant in (False,True):
    db=sqlite3.connect(f'case-{mutant}.sqlite')
    with patch.object(worker.time,'time',return_value=1000): a=worker.claim(db,'test')
    with patch.object(worker.time,'time',return_value=1900): b=worker.claim(db,'test')
    assert a.page==b.page and a.token!=b.token
    row=lambda: db.execute('select token,retry_after from page_claims where board=? and page=?',('test',a.page)).fetchone()
    before=row(); assert before==(b.token,2800)
    if mutant:
        with db: db.execute('update page_claims set retry_after=0 where board=? and page=?',('test',a.page))
    else: worker.give_back(db,'test',a)
    after=row(); assert after==(b.token,0 if mutant else 2800)
    print(f'mutant={mutant} page={a.page} owner=B before={before[1]} after={after[1]} eligible={after[1]<=1900}')
    db.close()
