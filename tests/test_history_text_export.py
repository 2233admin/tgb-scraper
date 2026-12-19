from datetime import date
import hashlib
import json
from pathlib import Path

import history.text_export as ex
from history.job import run


def test_only_admitted_text_with_attribution_is_exported(tmp_path):
    day=date(2019,2,28)
    r=dict(key='101',date=str(day),title='文章',text='核准保留的段落。',material='excerpt',body_complete=False,
           url='https://zht.globalvoices.org/2019/02/28/101/',use_status='CC-BY-3.0',attribution='作者及译者',
           rights_scope='Retained editorial text only',rights_url='https://creativecommons.org/licenses/by/3.0/',
           original_url='https://globalvoices.org/2019/02/28/story/',changes='quotes omitted')
    path=tmp_path/ex.SUPPLEMENT
    run(path,(day,day,day),{'globalvoices-china':lambda c,d:[r],'wire':lambda c,d:[r|{'text':'参考专用'}]},None)
    out=tmp_path/'licensed.jsonl'; receipt=ex.export(tmp_path,day,day,out); record=json.loads(out.read_text(encoding='utf8'))
    assert record['input']=={'title':'文章','text':'核准保留的段落。'} and record['material']=='excerpt'
    assert record['origins'][0]['changes']=='quotes omitted' and '#batch=' in record['origins'][0]['locator']
    assert receipt['sha256']==hashlib.sha256(out.read_bytes()).hexdigest() and receipt['samples']==1
