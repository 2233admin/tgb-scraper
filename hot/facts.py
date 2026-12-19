"""Literal mentions, not resolved identities, normalized values or event times."""
from datetime import date
import re


FACT_RULE = "literal-v2"
# Indices are quoted like securities; keep them out of code/company facts.
_INDEX_CODE = {'000001', '899001', '399001', '399005', '399006', '399016', '399300',
               '399905', '000010', '000016', '000300', '000905', '000852', '899050'}
_INDEX_NAME = re.compile(
    r"(?:[\u4e00-\u9fff]{1,6}指数|上证(?:综指|成指|指数|50)?|深证(?:成指|指数)?|创业板(?:指|指数)?|"
    r"科创(?:板|50)?|北证(?:50)?|沪深(?:300|三佰|[3三]百)?|中证[0-9一二三四五六七八九百A]{1,4}|"
    r"万得[0-9A-Za-z\u4e00-\u9fff]{1,6}|恒生(?:指数|科技)?|国企指数|纳斯达克|标普(?:500|[5五]?百)?|"
    r"道琼斯|富时中国|日经[225二]*|富时A?50)"
)
_SECURITY = re.compile(
    r"(?:^|[\s：:，。；、【])(?P<company>[\u4e00-\u9fffA-Za-z]{2,24})"
    r"(?:（(?P<cn>[03689]\d{5})）|\((?P<en>[03689]\d{5})\))"
    r"|(?:证券代码|股票代码)\s*[:：]\s*(?P<code>[03689]\d{5})(?!\d)"
)
_DATE = re.compile(r"(?<!\d)(\d{4})(?:年(\d{1,2})月(\d{1,2})日|-(\d{2})-(\d{2})(?!\d))")
_NUMBER = r"[+−-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_PREFIX_AMOUNT = re.compile(
    rf"(?<![+−-])(?P<currency>[$£€¥])(?P<number>{_NUMBER})"
    r"(?:[ \u00a0]*(?P<scale>(?i:thousand|million|billion|trillion|[KMBT])))?(?![\w%％]|[.,]\d)"
)
_QUANTITY = re.compile(
    rf"(?<![\d.,+−$£€¥\-])(?P<number>{_NUMBER})[ \u00a0]*"
    r"(?:(?P<change>个百分点|个?基点)|(?P<ratio>[%％])|(?P<amount>(?:万亿|亿|万)?(?:美元|港元|欧元|元)))"
)


def literal_facts(text, start, end):
    """Scan the full input so clipping a quote cannot change a sign, unit or name."""
    facts = []

    def add(kind, span, **fields):
        left, right = span
        if start <= left and right <= end:
            facts.append(dict(kind=kind, raw=text[left:right], start=left, end=right, **fields))

    for match in _SECURITY.finditer(text):
        if match["company"] and not _INDEX_NAME.fullmatch(match["company"]):
            add("company", match.span("company"))
        if match.lastgroup in ("cn", "en") and match[match.lastgroup] not in _INDEX_CODE:
            add("code", match.span(match.lastgroup))
        elif match.lastgroup == "code":
            add("code", match.span("code"))
    for match in _DATE.finditer(text):
        year, month, day, iso_month, iso_day = match.groups()
        try:
            date(int(year), int(month or iso_month), int(day or iso_day))
        except ValueError:
            continue
        add("date", match.span())
    for match in _PREFIX_AMOUNT.finditer(text):
        add("amount", match.span(), number=match["number"], unit=match["currency"], scale=match["scale"])
    for match in _QUANTITY.finditer(text):
        add(match.lastgroup, match.span(), number=match["number"], unit=match[match.lastgroup])
    return sorted(facts, key=lambda f: f["start"])
