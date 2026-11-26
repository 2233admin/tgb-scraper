from browser_fetch import fetch_json

for url in [
    "https://www.xueqiu.com/statuses/hot/listV2.json?since_id=-1&max_id=-1&size=20",
    "https://www.xueqiu.com/statuses/hot/listV2.json?since_id=-1&max_id=-1&size=20&t=1",
]:
    body = fetch_json(url, "xueqiu.com")
    print(url[-40:], "len", len(body), "json", body.lstrip().startswith("{"))
    print("   head:", body[:160].replace("\n", " "))