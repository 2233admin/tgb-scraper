"""Bounded official disclosure and policy event receipts, without inferring market impact."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urljoin
from . import current_docs, filing_docs, pdf_reader, record_store, theme_identity

DATASET = 'official-events'
SHANGHAI = timezone(timedelta(hours=8))
GOV = re.compile(r'https://www\.gov\.cn/yaowen/liebiao/(\d{6})/content_(\d+)\.htm')
RISK_TITLE = re.compile(r'行政处罚|市场禁入|风险警示|强制退市|停复牌|停牌|复牌')


def _normalized(text):
    return re.sub(r'\s+', ' ', text).strip()


def _sentences(pages):
    for page, text in enumerate(pages, 1):
        # Join PDF layout line breaks, but keep the normalized passage in the receipt.
        text = _normalized(text)
        for match in re.finditer(r'[^。！？]+[。！？]?', text):
            quote = match[0].strip()
            if quote:
                yield page, quote


def _days(quote):
    dates = []
    for year, month, day in re.findall(r'(\d{4})\s*(?:年|/)\s*(\d{1,2})\s*(?:月|/)\s*(\d{1,2})\s*日?', quote):
        try:
            value = date(int(year), int(month), int(day)).isoformat()
        except ValueError:
            continue
        if value not in dates:
            dates.append(value)
    return dates


def _facts(title, pages, legal):
    facts = []
    def add(kind, status, quote, page, **fields):
        facts.append(dict(kind=kind, status=status, quote=quote, page=page, dates=_days(quote), **fields))

    proposed = '事先告知' in title
    decided = '行政处罚决定书' in title and not proposed
    conversion = bool(re.search(r'转股(?:停牌|停复牌|复牌)|暂停转股|停止转股',title))
    for page, quote in _sentences(pages):
        compact = quote.replace(' ', '')
        if ('可能被实施重大违法强制退市' in compact or '可能触及' in compact and '重大违法' in compact and '退市' in compact):
            add('delisting_risk', 'conditional', quote, page)
        if proposed and ('涉嫌欺诈发行' in compact or '涉嫌虚增' in compact or '虚增营业收入' in compact):
            add('regulatory_finding', 'proposed', quote, page)
        if decided and ('收到' in compact and '行政处罚决定书' in compact or '作出如下处罚决定' in compact):
            add('regulatory_decision','decision_reported',quote,page,subject_scope='subsidiary' if '子公司' in title else 'see_evidence')
        if ('继续实施其他风险警示' in compact or '继续被实施其他风险警示' in compact) and '详见' not in compact:
            add('other_warning', 'continued', quote, page)
        elif '公司股票自' in compact and '起被实施其他风险警示' in compact:
            add('other_warning', 'historical_applied', quote, page)
        elif '公司股票被实施其他风险警示' in compact and ('内控' in compact or '内部控制' in compact):
            add('other_warning', 'reported_active', quote, page)
        elif '实施其他风险警示' in title and '撤销' not in compact and ('起实施其他风险警示' in compact or '实施其他风险警示的起始日' in compact or '复牌后将被实施其他风险警示' in compact):
            add('other_warning', 'scheduled_apply', quote, page)
        if '撤销退市风险警示' in compact and '起撤销' in compact and _days(quote):
            add('delisting_warning', 'scheduled_remove', quote, page)
        elif ('实施退市风险警示' in compact and ('起实施退市风险警示' in compact or '实施退市风险警示的起始日' in compact)) and '撤销' not in compact:
            add('delisting_warning', 'scheduled_apply', quote, page)
        if '非经营性资金占用' in compact and ('予以撤销' in compact or '已撤销' in compact):
            add('other_warning', 'historical_removed' if '详见' in compact else 'reported_removed', quote, page)
        if conversion and re.search(r'转股停牌|转股停复牌|暂停转股|停止转股|恢复转股',compact) and _days(quote):
            instrument=re.search(r'(?<!\d)(\d{6})\s+[^。]{1,20}?可转债转股停\s*牌',quote)
            add('conversion_status','scheduled',quote,page,instrument_code=instrument[1] if instrument else None)
        elif not conversion and re.search(r'停牌(?:一天|一日|全天|1天)|停牌日期|停牌起始日|开市起复牌|起复牌', compact) and _days(quote):
            add('trading_status','scheduled',quote,page)
        change = re.search(r'简称由\s*“([^”]+)”\s*变更为\s*“([^”]+)”', quote)
        if change and RISK_TITLE.search(title):
            before, after = (v.strip(' “”\"').replace(' ', '') for v in change.groups())
            add('name_change', 'scheduled', quote, page, before=before, after=after)

    if proposed:
        normalized_pages = [_normalized(text) for text in pages]
        joined = ' '.join(normalized_pages)
        ends = []
        for text in normalized_pages:
            ends.append((ends[-1]+1 if ends else 0)+len(text))
        def page_at(offset):
            return next(i for i,end in enumerate(ends,1) if offset<end)
        # When the source gives a combined penalty section, do not double-count the component sections.
        total = re.search(r'综合上述[^:：。]{0,20}[:：](.*?)(?=。|$)', joined)
        if total:
            penalty = re.compile(r'对\s*([^，,；;：:。]{1,45}?)\s*(?:责令改正，\s*给予警告，\s*并处以|给予警告，\s*并处以|处以)\s*([\d,]+(?:\.\d+)?)\s*(万)?元罚款')
            for match in penalty.finditer(total[1]):
                subject, amount, ten_thousand = match.groups()
                value = Decimal(amount.replace(',', '')) * (10000 if ten_thousand else 1)
                if value == value.to_integral_value():
                    add('fine', 'proposed', match[0], page_at(total.start(1)+match.start()), subject=subject.strip(), amount_cny=int(value), subject_role='issuer' if subject.strip()==legal else 'named_party')
        for match in re.finditer(r'拟决定[：:]\s*对\s*([^，。；;]{1,32}?)\s*采取\s*(\d+)\s*年证券市场禁入措施', joined):
            add('market_ban', 'proposed', match[0], page_at(match.start()), subject=match[1], years=int(match[2]))
    return list({(row['kind'],row['status'],row['quote']):row for row in facts}.values())


def _save_raw(root, raw):
    digest = sha256(raw).hexdigest()
    path = root / 'data' / 'official-events' / 'raw' / digest
    if path.resolve() != path.absolute():
        raise ValueError('official event raw path must not cross links')
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists() or sha256(path.read_bytes()).hexdigest() != digest:
        with NamedTemporaryFile(dir=path.parent, delete=False) as file:
            tmp = Path(file.name)
            file.write(raw)
        try:
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
    return digest, path.relative_to(root).as_posix()


def _save(root, row, raw):
    digest, path = _save_raw(root, raw)
    row.update(raw_sha256=digest, raw_path=path, text_sha256=sha256(row['text'].encode()).hexdigest(), observed_at=datetime.now(timezone.utc).isoformat(timespec='seconds'), extraction_status='selected' if row['events'] else 'no_explicit_event_matched')
    row['schema_version'] = 'official-events/1'
    record_store.replace(root, DATASET, row['source_id'], row['url'], [(row['source_id'],row['source_date'],row.get('code') or 'policy',row)])
    return row


def filings(root, code, since, until, *, fetch_factory=current_docs.Fetch, pdf=pdf_reader.pages, directory=None):
    if not re.fullmatch(r'[0-9]{6}', code):
        raise ValueError('expected a six-digit A-share security code')
    start, end = date.fromisoformat(since), date.fromisoformat(until)
    if not 0 <= (end-start).days <= 7:
        raise ValueError('disclosure window must be at most eight calendar days')
    if directory is None:
        directory=json.loads(fetch_factory()(theme_identity.URL,limit=4<<20))['stockList']
    matches = [r for r in directory if r.get('category')=='A股' and r.get('code')==code]
    if len(matches)!=1 or not re.fullmatch(r'[a-zA-Z0-9]+',matches[0].get('orgId','')):
        raise ValueError('security code not uniquely found in CNINFO directory')
    issuer = matches[0]
    form=dict(pageNum=1,pageSize=30,column='szse',tabName='fulltext',plate='',stock=code+','+issuer['orgId'],searchkey='',secid='',category='',trade='',seDate=f'{start}~{end}',sortName='',sortType='',isHLtitle='true')
    index_raw = fetch_factory()(filing_docs.QUERY, form=form, limit=filing_docs.INDEX_LIMIT)
    index = json.loads(index_raw)
    hits = index.get('announcements')
    if hits is None and index.get('totalAnnouncement')==0: hits=[]
    if not isinstance(hits,list) or index.get('hasMore') or index.get('totalAnnouncement',len(hits))>len(hits):
        raise ValueError('disclosure index incomplete; narrow the date range')
    index_hash,index_path = _save_raw(root,index_raw)
    results, errors = [], []
    for hit in hits:
        title = re.sub(r'</?em>', '', hit['announcementTitle'])
        if hit.get('secCode')!=code:
            raise ValueError('disclosure index returned a different security')
        stamp = datetime.fromtimestamp(hit['announcementTime']/1000,SHANGHAI)
        key = str(hit['announcementId']); path=hit['adjunctUrl']
        if not start<=stamp.date()<=end or not key.isdigit() or path.lower()!=f'finalpage/{stamp.date()}/{key}.pdf':
            raise ValueError('invalid official disclosure identity')
        if not RISK_TITLE.search(title):
            continue
        url = filing_docs.STATIC+path
        try:
            raw = fetch_factory()(url,limit=filing_docs.PDF_LIMIT)
            pages = pdf(raw)
            cover = pages[0]
            # CNINFO may prefix a short trading name to the actual PDF title.
            short = re.sub(r'^\*?ST\s*', '', issuer['zwjc'])
            expected = title.removeprefix(issuer['zwjc']).removeprefix(short)
            if not re.search(r'(?<!\d)'+code+r'(?!\d)',cover) or not expected or filing_docs._compact(expected) not in filing_docs._compact(cover):
                raise ValueError('PDF cover differs from disclosure index')
            legal = next((line.strip() for line in cover.splitlines() if '股份有限公司' in line and len(line.strip())<80),issuer['zwjc'])
            row=dict(source_id='cninfo:'+key,source='cninfo',url=url,code=code,issuer=hit.get('secName') or issuer['zwjc'],directory_name=issuer['zwjc'],title=title,source_date=stamp.date().isoformat(),published_at=None,published_precision='date',text='\n\n'.join(pages),events=_facts(title,pages,legal))
            row.update(index_sha256=index_hash,index_raw_path=index_path,index_url=filing_docs.QUERY)
            results.append(_save(root,row,raw))
        except (OSError, ValueError, RuntimeError, ImportError, IndexError) as exc:
            errors.append(dict(source_id='cninfo:'+key,title=title,url=url,error=str(exc)))
    return dict(status='partial' if errors else ('complete' if results else 'no_matching_disclosures'),code=code,since=since,until=until,index_rows=len(hits),index_sha256=index_hash,index_raw_path=index_path,documents=results,errors=errors)


def policy(root,url,*,fetch_factory=current_docs.Fetch):
    from bs4 import BeautifulSoup
    pattern = GOV.fullmatch(url)
    if not pattern:
        raise ValueError('expected an official gov.cn news detail URL')
    raw=fetch_factory()(url,limit=2<<20)
    soup=BeautifulSoup(raw,'html.parser')
    meta={m['name'].lower():m.get('content','') for m in soup.select('meta[name]')}
    title=soup.select_one('h1#ti')
    body=soup.select_one('#UCAP-CONTENT')
    if title is None or body is None or meta.get('manuscriptid')!=pattern[2]:
        raise ValueError('government release identity or body missing')
    stamp=datetime.strptime(meta['firstpublishedtime'],'%Y-%m-%d-%H:%M:%S').replace(tzinfo=SHANGHAI)
    if stamp.strftime('%Y%m')!=pattern[1]:
        raise ValueError('government release date mismatch')
    paragraphs=[_normalized(p.get_text(' ',strip=True)) for p in body.select('p')]
    paragraphs=[p for p in paragraphs if p]
    events=[]
    for n,paragraph in enumerate(paragraphs,1):
        if paragraph.startswith(('会议强调','会议指出','会议决定','会议要求')):
            for _,quote in _sentences([paragraph]):
                events.append(dict(kind='policy_statement',status='stated',quote=quote,paragraph=n,dates=_days(quote)))
    if not events:
        raise ValueError('no explicit meeting statements in this government release')
    row=dict(source_id='gov:'+pattern[2],source='gov.cn',url=url,code=None,issuer=None,title=title.get_text(' ',strip=True),source_date=stamp.date().isoformat(),published_at=stamp.isoformat(),published_precision='second',text='\n'.join(paragraphs),events=events)
    return _save(root,row,raw)


def scan_risk(root, since, until, *, limit=20, fetch_factory=current_docs.Fetch, pdf=pdf_reader.pages):
    start,end=date.fromisoformat(since),date.fromisoformat(until)
    if not 0<limit<=30 or not 0<=(end-start).days<=7:
        raise ValueError('scan requires 1..30 issuers and at most eight days')
    codes=set()
    searches=[]
    for term in ('风险警示','行政处罚','强制退市','市场禁入','停复牌','停牌','复牌'):
        form=dict(pageNum=1,pageSize=30,column='szse',tabName='fulltext',plate='',stock='',searchkey=term,secid='',category='',trade='',seDate=f'{start}~{end}',sortName='',sortType='',isHLtitle='true')
        raw=fetch_factory()(filing_docs.QUERY,form=form,limit=filing_docs.INDEX_LIMIT)
        index=json.loads(raw)
        rows=index.get('announcements')
        if rows is None and index.get('totalAnnouncement')==0: rows=[]
        count=index.get('totalAnnouncement')
        if not isinstance(rows,list) or type(count) is not int or count<len(rows):
            raise ValueError('invalid risk discovery index')
        digest,path=_save_raw(root,raw)
        matched=set()
        for row in rows:
            code=row['secCode']; title=re.sub(r'</?em>','',row['announcementTitle'])
            stamp=datetime.fromtimestamp(row['announcementTime']/1000,SHANGHAI)
            if not re.fullmatch(r'[0-9]{6}',code) or not start<=stamp.date()<=end:
                raise ValueError('source ignored risk discovery window or security identity')
            if RISK_TITLE.search(title): matched.add(code)
        codes.update(matched)
        searches.append(dict(term=term,index_rows=len(rows),total=count,complete=not index.get('hasMore') and count==len(rows),codes=sorted(matched),raw_sha256=digest,raw_path=path))
    results,errors=[],[]
    selected=sorted(codes)[:limit]
    directory=json.loads(fetch_factory()(theme_identity.URL,limit=4<<20))['stockList'] if selected else []
    for code in selected:
        try:
            results.append(filings(root,code,since,until,fetch_factory=fetch_factory,pdf=pdf,directory=directory))
        except (OSError,ValueError,RuntimeError,KeyError) as exc:
            errors.append(dict(code=code,error=str(exc)))
    complete=all(s['complete'] for s in searches) and len(selected)==len(codes) and not errors and all(r['status']=='complete' for r in results)
    return dict(status=('complete' if results else 'no_matching_disclosures') if complete else 'partial',since=since,until=until,searches=searches,discovered_codes=sorted(codes),skipped_codes=sorted(codes-set(selected)),results=results,errors=errors)


def scan_policy(root, *, fetch_factory=current_docs.Fetch):
    from bs4 import BeautifulSoup
    home='https://www.gov.cn/'
    raw=fetch_factory()(home,limit=4<<20)
    digest,path=_save_raw(root,raw)
    soup=BeautifulSoup(raw,'html.parser')
    urls=sorted({urljoin(home,a['href']) for a in soup.select('a[href]') if '国务院常务会议' in a.get_text(' ',strip=True) and GOV.fullmatch(urljoin(home,a['href']))})
    documents,errors=[],[]
    for url in urls[:8]:
        try:
            documents.append(policy(root,url,fetch_factory=fetch_factory))
        except (OSError,ValueError,KeyError) as exc:
            errors.append(dict(url=url,error=str(exc)))
    return dict(status='partial' if errors or len(urls)>8 else ('complete' if documents else 'no_meeting_on_homepage'),index_url=home,index_sha256=digest,index_raw_path=path,discovered_urls=urls,documents=documents,errors=errors)
