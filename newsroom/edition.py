"""Build an 08:00 Beijing edition from immutable local news observations. No network."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import re
from urllib.parse import quote

import nmd_runtime.acquisition_cache as acquisition_cache
from newsroom.temporal import _interval

RULE = 'local-news-desk/1'
BJ = timezone(timedelta(hours=8))
NEWS, AGENDA = '昨日今晨', '今日看点'
# The matching word is retained as a reason, never as a fact or independent vote.
SIGNALS = (
    ('公共安全', 8, r'紧急疏散|撤离令|发生.{0,12}级.{0,4}地震|启动.{0,6}应急响应|(?:发布|解除|更正|更新).{0,10}预警|发布.{0,6}警报|停水通知|停课通知|紧急召回'),
    ('公共事务', 7, r'立案调查|接受.{0,8}调查|审查调查|通报.{0,6}(?:案件|事故|调查结果|典型案例)|施行|正式实施|表决通过|签署.{0,12}(?:法案|协议)|批准.{0,10}(?:协定|法案)|公布.{0,12}(?:办法|条例|数据)'),
    ('民生交通', 6, r'开通(?![一二三四五六七八九十百\d]+[周年])|恢复通行|复航|通车|恢复供电|恢复供水|投入运营'),
    ('科技健康', 6, r'获批上市|完成.{0,10}试验|成功发射|首次实现|实现.{0,8}突破|成功研制|首飞成功'),
    ('国际事务', 7, r'达成.{0,10}协议|宣布.{0,6}停火|恢复外交关系|宣布辞职|组成.{0,8}新政府'),
    ('文体', 5, r'夺冠|夺得.{0,12}冠军|卫冕|打破.{0,8}纪录|破世界纪录|入选.{0,8}遗产'),
    ('经济产业', 5, r'同比增长|同比下降|完成收购|披露.{0,8}财报|正式投产|开工建设'),
)
PLAN = re.compile(r'将于|定于|拟于|将.{0,5}(?:举行|召开|公布|开幕|发布|实施)|预定于')
OPINION = re.compile(r'有望|或将|题材挖掘|投资策略|概念股|值得关注|深度解读|网友热议|行情分析|要闻汇总|要闻汇编|今日早报|新闻早报|一周前瞻')


def _aware(value):
    try:
        dt = datetime.fromisoformat(value)
        return dt if dt.utcoffset() is not None else None
    except (ValueError, TypeError):
        return None


def _signal(row, day):
    title = row['title'] or ''
    if not row['url']:
        return '无单条原链'
    if not 8 <= len(title) <= 160 or not re.search(r'[\u3400-\u9fff]', title):
        return '非中文标题或标题不足以单列'
    if OPINION.search(title) or '？' in title or '?' in title:
        return '观点、汇编或疑问标题'
    if '最终结果以' in (row['text'] or title):
        return '初步通报，自述待正式结果'
    plan = PLAN.search(title)
    if plan:
        pubday = _aware(row['pub_lo']).astimezone(BJ).date()
        target = rf'(?<![\d月])(?:{day.year}年)?0?{day.month}月0?{day.day}日'
        dates = [target]
        if pubday == day:
            dates.append('今天|今日')
        if pubday + timedelta(days=1) == day:
            dates.append('明天|明日')
        # Match the date next to the scheduled action, not a wire dateline.
        if re.search(r'(?:将于|定于|拟于|预定于)(?:'+'|'.join(dates)+')|(?:'+'|'.join(dates)+r')将.{0,5}(?:举行|召开|公布|开幕|实施)', title):
            kind = re.search(r'停牌|复牌|开幕|举行|公布|实施|开放|开通', title)
            row.update(section=AGENDA, category=kind[0] if kind else '日程', score=5, signal=plan[0])
            return None
        return '预告未定位到本版日期'
    for category, score, pattern in SIGNALS:
        if hit := re.search(pattern, title):
            row.update(section=NEWS, category=category, score=score, signal=hit[0])
            return None
    return '无明确事件信号'


def _load(path, lo, hi):
    sql = '''SELECT b.source,b.captured_at,b.batch_id,b.stage,o.ordinal,o.observed_at,o.metadata,
               v.version_id,v.article_key,v.title,v.text,v.material
             FROM news_organized_batches b JOIN news_occurrences o USING(batch_id)
             JOIN news_article_versions v USING(version_id)
             WHERE b.captured_at>=? AND b.captured_at<? ORDER BY b.captured_at,b.batch_id,o.ordinal'''
    # acquisition_cache.capture stores a fixed-width UTC microsecond clock.
    bounds = [dt.astimezone(timezone.utc).isoformat(timespec='microseconds') for dt in (lo, hi)]
    versions, latest, rejected = {}, {}, Counter()
    n = 0
    with closing(acquisition_cache._reader(path)) as db:
        for item in db.execute(sql, bounds):
            r = dict(item)
            meta = json.loads(r.pop('metadata'))
            interval = _interval(meta['published_at'], meta['published_at_precision'], meta['published_timezone'])
            if not interval or not lo <= interval[0] < interval[1] <= hi:
                rejected['publication_unknown_or_outside'] += 1
                continue
            seen = _aware(r['observed_at'])
            if r['observed_at'] is not None and (not seen or seen >= hi):
                rejected['observation_unknown_or_late'] += 1
                continue
            n += 1
            vid = r['version_id']
            latest[(r['source'],r['article_key'])] = vid
            if vid in versions:
                continue
            versions[vid] = r | {k:meta[k] for k in ('url','listed_url','published_at','published_at_precision','published_timezone','credit','issuer')} | {'pub_lo':interval[0].isoformat()}
    return versions, set(latest.values()), n, rejected


def _excerpt(r):
    text = r['text'] or ''
    text = re.sub(r'^【[^】]{1,160}】\s*', '', text)
    if not text or text == r['title'] or '<' in text:
        return ''
    # Print only complete source sentences, including their attribution/qualifiers.
    hit = re.match(r'.{12,200}?[。！？](?:[”」])?', text)
    return hit[0] if hit and hit[0].rstrip('。！？') != r['title'].rstrip('。！？') else ''


def build(path, day):
    hi = datetime.combine(day, time(8), BJ)
    lo = datetime.combine(day-timedelta(days=1), time.min, BJ)
    versions, latest, observations, rejected = _load(path, lo, hi)
    candidates, copies = [], {}
    for vid, r in versions.items():
        if vid not in latest:
            r.update(decision='superseded', reason='同一入口同一条目的后续采集版本')
            continue
        if reason := _signal(r, day):
            r.update(decision='held', reason=reason)
            continue
        key = (r['title'], r['text'] or r['title'])
        if key in copies:
            r.update(decision='duplicate', reason='标题及已采文本相同，仅折叠展示', representative=copies[key])
            continue
        copies[key] = vid
        r.update(decision='held', reason='版面排序未入选')
        candidates.append(r)
    selected = []
    for section, limit in ((NEWS,6),(AGENDA,2)):
        pool = [r for r in candidates if r['section'] == section]
        cats, shown = Counter(), set()
        while pool and len(shown) < limit:
            # Diversity is a bounded tie/near-tie preference, never a mandatory quota.
            r = min(pool, key=lambda v:(-v['score']+min(2,cats[v['category']]),
                        -_aware(v['pub_lo']).timestamp(), v['captured_at'], v['version_id']))
            pool.remove(r)
            if section == AGENDA and cats[r['category']]:
                r['reason'] = '本版已有同类日程，未合并原始记录'
                continue
            if r['title'] in shown:
                r['reason'] = '本版已有同标题，不认定稿件或证据同源'
                continue
            shown.add(r['title'])
            cats[r['category']] += 1
            r.update(decision='selected', reason=r['category']+'：'+r['signal'])
            selected.append({k:v for k,v in r.items() if k != 'text'} | {'excerpt':_excerpt(r)})
    decisions = [{k:v for k,v in r.items() if k not in ('text','pub_lo')} for _,r in sorted(versions.items())]
    return dict(rule=RULE, day=day.isoformat(), start=lo.isoformat(), cutoff_exclusive=hi.isoformat(),
                eligible_observations=observations, eligible_versions=len(versions),
                eligible_sources=len({r['source'] for r in versions.values()}), rejected_observations=dict(rejected),
                version_set_sha256=sha256('\n'.join(sorted(versions)).encode()).hexdigest(),
                selected=selected, decisions=decisions)


def _plain(value):
    return re.sub(r'([\\`*_{}\[\]()#!|])', r'\\\1', escape(value, quote=False))


def markdown(edition):
    lines = [f"# 昨日今晨新闻 · {edition['day']} 08:00", '', '北京时间截稿；标题与摘句取自截稿前的本地采集版本。', '']
    for section in (NEWS,AGENDA):
        lines.extend(['## '+section, ''])
        rows = [r for r in edition['selected'] if r['section'] == section]
        for r in rows:
            url = quote(r['url'],safe=':/?=%&+#,;@~$!-._')
            lines.extend([f"- [{_plain(r['title'])}]({url})（采集入口：{_plain(r['source'])}）" +
                          (' '+_plain(r['excerpt']) if r['excerpt'] else ''), ''])
        if not rows:
            lines.extend(['本版没有符合规则的条目。',''])
    return '\n'.join(lines)


def publish(edition, root):
    base = Path(root)/('auto-news-'+edition['day']+'-0800')
    base.mkdir(parents=True, exist_ok=True)
    for name, data in [('receipt.json', json.dumps(edition, ensure_ascii=False, indent=2)+'\n'), ('edition.md', markdown(edition))]:
        path = base/name
        raw = data.encode('utf-8')
        try:
            with path.open('xb') as f:
                f.write(raw)
        except FileExistsError:
            if path.read_bytes() != raw:
                raise FileExistsError(f'不同的存档已存在：{path}；另选 --out')
    return base


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--day', type=date.fromisoformat, default=(datetime.now(BJ)-timedelta(hours=8)).date(),
                        help='Beijing edition date (YYYY-MM-DD); defaults to the latest elapsed 08:00 cutoff')
    parser.add_argument('--db', type=Path, default=acquisition_cache.DEFAULT)
    parser.add_argument('--out', type=Path, default=acquisition_cache.DEFAULT.parent/'daily')
    args = parser.parse_args()
    result = build(args.db, args.day)
    print(publish(result, args.out))
    print(f"{result['eligible_observations']} observations, {result['eligible_versions']} versions, {result['eligible_sources']} sources, {len(result['selected'])} selected")
