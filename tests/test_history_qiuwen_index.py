import hashlib
import json
import unittest

import httpx
import history.qiuwen as q
from history.qiuwen_index import discover


def issue(label, entries, number='第1期'):
    return f'<tr><td>{number}</td><td>{label}</td><td><ul>{entries}</ul></td><td>notes</td><td>PDF</td></tr>'


def link(href, title):
    return f'<li><a href="{href}">{title}</a></li>'


class TestIndex(unittest.TestCase):
    def fetch(self, rows, grant=q.GRANT):
        calls = []
        def serve(req):
            calls.append((req.method, str(req.url)))
            html = f'<div class="mw-parser-output">{grant}<table class="wikitable">{rows}</table></div>'
            return httpx.Response(200, headers={'content-type': 'text/html'}, text=html)
        with httpx.Client(transport=httpx.MockTransport(serve)) as client:
            result = discover(client)
        self.assertEqual(calls, [('GET', q.ARCHIVE)])
        return result

    def test_identity_exact_match_order_and_minimization(self):
        first, second = q.EDITIONS['2019-02']
        path = first.url.removeprefix(q.HOST)
        label = '2019年2月'
        items = [link(path, first.title), link(path, second.title), link(path, 'private-title'),
                 link(q.ARCHIVE + '/private-url', first.title), link('https://other.invalid/', second.title),
                 link(path, '专题关注：' + second.title), link(path + '?ref=x', 'query'), link(path, first.title)]
        result = self.fetch(issue(label, ''.join(items)))
        self.assertEqual(result, self.fetch(issue(label, ''.join(reversed(items)))))
        group = result['editions'][label]
        self.assertEqual(group['edition_month'], '2019-02')
        candidates = group['candidates']
        self.assertEqual(len(candidates), 5)
        self.assertEqual({c['approved_key'] for c in candidates}, {None, first.key('2019-02'), second.key('2019-02')})
        expected = hashlib.sha256(f'["{label}","{first.url}","{first.title}"]'.encode()).hexdigest()
        self.assertIn({'id': expected, 'approved_key': first.key('2019-02')}, candidates)
        for c in candidates:
            self.assertEqual(set(c), {'id', 'approved_key'})
        saved = json.dumps(result, ensure_ascii=False)
        for secret in ('private-title', 'private-url', 'other.invalid', 'notes', '专题关注：', 'ref=x'):
            self.assertNotIn(secret, saved)

    def test_nested_issue_and_ambiguous_precision(self):
        s, = q.EDITIONS['2019-01']
        children = f'<li>{s.title}</li>' + link('https://other.invalid/', s.title) + link(q.ARCHIVE + '/unapproved', s.title)
        group = f'<li><a href="{s.url}">Section</a><ul>{children}</ul></li>'
        result = self.fetch(issue('2019年1月', group) + issue('2019年7-8月', group) + issue('2019年2月', group, '试刊号'))
        jan, combined = result['editions'].values()
        self.assertEqual(len(jan['candidates']), 2)
        self.assertEqual({c['approved_key'] for c in jan['candidates']}, {None, s.key('2019-01')})
        self.assertIsNone(combined['edition_month'])
        self.assertTrue(all(c['approved_key'] is None for c in combined['candidates']))
        self.assertFalse({c['id'] for c in combined['candidates']} & {c['id'] for c in jan['candidates']})

    def test_no_grant_or_no_contents(self):
        with self.assertRaises(PermissionError):
            self.fetch('', grant='CC BY-SA 3.0')
        with self.assertRaises(ValueError):
            self.fetch(issue('2019年2月', '（略）'))
