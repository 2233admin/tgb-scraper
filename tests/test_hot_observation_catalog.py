import json
import sqlite3
from hot_observation_catalog import inventory


def test_scope_and_missing(tmp_path):
    config = tmp_path / "jobs.json"
    config.write_text(json.dumps({"jobs": [{"id": "search", "keywords": ["a", "b", "c"]}]}))
    db = tmp_path / "cache.sqlite"
    assert all(r["state"] == "registered_unobserved" for r in inventory(config, db))
    assert not db.exists()
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE batches(id,source,scope,stage,captured_at,outcome,count,sha256)")
        conn.executemany("INSERT INTO batches VALUES (?,?,?,?,?,?,?,?)", [
            ("1","hot:search","a","opencli_records","2026-01-01","captured",2,"hash"),
            ("2","hot:search","a","opencli_records","2026-01-02","error",None,None),
            ("3","hot:search","b","opencli_records","2026-01-02","empty",0,"empty"),
            ("4","hot:search","c","other","2026-01-02","captured",1,"hash"),
        ])
    a,b,c = inventory(config, db)
    assert a["state"] == "attempt_failed"
    assert a["last_nonempty"]["id"] == "1"
    assert b["state"] == "observed_empty"
    assert c["state"] == "registered_unobserved"
    assert all(r["historical_coverage"] == "unknown" for r in (a,b,c))
