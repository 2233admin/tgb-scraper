"""Literal mentions, not resolved identities, normalized values or event times."""
from datetime import date
import re


FACT_RULE = "literal-v1"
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
        if match["company"]:
            add("company", match.span("company"))
        add("code", match.span(match.lastgroup))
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
