from datetime import datetime
import pyarrow as pa
import pyarrow.parquet as pq
from scripts.feed_pit import CN, rebuild


def test_future_jump_cannot_change_previous_scores(tmp_path):
    def add(day, heat):
        folder = tmp_path / 'douyin' / day
        folder.mkdir(parents=True)
        pq.write_table(pa.Table.from_pylist([dict(tag_id=k, name=t, hot_value=n, taken_at=day+' 10:00') for k,t,n in [('1','A股',heat),('2','旅游',10)]]), folder/'part-100001.parquet')
    for d,v in [('01',10),('02',20),('03',30)]:
        add('2026-12-'+d,v)
    cutoff=datetime(2026,12,4,10,0,59,tzinfo=CN)
    before=rebuild(tmp_path,cutoff)
    add('2026-12-04',999999)
    assert rebuild(tmp_path,cutoff)==before
    after=rebuild(tmp_path,cutoff.replace(minute=1))
    assert after['daily'][:-1]==before['daily']
    assert after['daily'][-1]['engagement_total']==1000009
    assert before['daily'][-1]['relative_engagement_z'] is not None
