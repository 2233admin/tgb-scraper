from news import parse_web_html


def test_jiuyan_requires_dated_article_link_and_does_not_treat_preview_as_body():
    source = {'id': 'cn-jiuyangongshe', 'config': {
        'url': 'https://www.jiuyangongshe.com/study_publish',
        'itemSelector': '.community-bar ul > li', 'linkSelector': '.html-text a',
        'titleSelector': '.book-title', 'publishedAtSelector': '.fs13-ash',
    }}
    page = '''<div class="community-bar"><ul>
      <li><div class="book-title">只有标题的置顶卡片</div></li>
      <li><div class="book-title">真实文章标题</div><div class="fs13-ash">2026-11-27 11:53:29</div>
        <div class="html-text"><a href="/a/3fuh18fqu1g">正文预览不是文章标题</a></div></li>
      <li><div class="book-title">日期需要核实</div><div class="fs13-ash">今天 11:25</div>
        <div class="html-text"><a href="/a/other123">只显示相对时间</a></div></li>
    </ul></div>'''
    rows = parse_web_html(source, page)
    assert [(r['url'], r['title'], r['created_at'], r['text']) for r in rows] == [
        ('https://www.jiuyangongshe.com/a/3fuh18fqu1g', '真实文章标题', '2026-11-27 11:53:29', '')]
