"""公开教学通知、订阅和增量投递。"""
from contextlib import closing
from functools import cache
from importlib.resources import files
import json
import os
import sqlite3
import sys
import time
from urllib.parse import urljoin, urlsplit

from . import store, discovery
from .core import CampusError, invalid

URLS = {"teaching": "https://dean.xjtu.edu.cn/jxxx/jxtz2.htm",
        "courses": "https://dean.xjtu.edu.cn/jxxx/jxtz2/kcap.htm"}
CHANGE_WORDS = ("调课", "停课", "调停课", "补课", "停开", "调休", "放假", "教学安排", "课程调整", "上课时间调整")


@cache
def channels():
    content = files("xjtu_agent.upstream").joinpath("notice_channels.json").read_text("utf-8")
    data=json.loads(content)
    for key,name,url in (("hq/tzgg","后勤保障部 · 通知公告","https://hq.xjtu.edu.cn/tzgg.htm"),
                         ("nic/weekly","网信中心 · 服务运维通报","https://nic.xjtu.edu.cn/xwzx/wxfwywtb.htm")):
        data[key]=dict(name=name,url=url,selectors={},tags=[])
    return data


def read_channel(response, config, source, session):
    from .upstream.notice_parser import (SourceDescriptor, extract_html_notification_candidates,
                                         _extract_detail_date, _find_next_url, _same_origin)
    selectors = config["selectors"]
    parser = SourceDescriptor(selectors, config["tags"])
    body = response.content.decode("utf-8-sig", errors="replace")
    rows = []
    quota = selectors.get("detail_date_max", 30)
    for item in extract_html_notification_candidates(body, parser, response.url):
        if urlsplit(item.link).scheme not in ("http", "https"):
            continue
        published = item.date
        if published is None and quota and selectors.get("detail_date_xpath") and _same_origin(response.url, item.link):
            quota -= 1
            detail = session.get(item.link, timeout=20)
            detail.raise_for_status()
            published = _extract_detail_date(detail.content, detail.url, selectors["detail_date_xpath"])
        rows.append(dict(title=item.title, url=item.link, date=published.isoformat() if published else None, source=source))
    if not rows:
        raise CampusError("DATA_UNAVAILABLE", "栏目暂未返回可识别的公告，可通过 notices sources 查看官网入口。", 4)
    return rows, _find_next_url(body, response.url, selectors)


def school_url(base, href):
    url = urljoin(base, href)
    parsed = urlsplit(url)
    if parsed.scheme == "https" and parsed.netloc == "dean.xjtu.edu.cn":
        return url
    return None


def read_page(body, url, source):
    from lxml import html
    tree = html.fromstring(body.decode("utf-8-sig"))
    rows = []
    for li in tree.xpath('//*[@id="ny-main"]//li[a and span]'):
        link = li.find("a")
        href = school_url(url, link.get("href", ""))
        if not href or not li.xpath("./span/text()"):
            continue
        title = (link.get("title") or "".join(link.xpath("./text()"))).strip()
        date = li.xpath("./span/text()")[0].strip()
        if title and date and href:
            rows.append(dict(title=title, date=date, url=href, source=source))
    if not rows:
        raise CampusError("UPSTREAM_FORMAT", "教务处未返回可识别的通知列表，可在浏览器打开教务处教学通知查看。", 4)
    following = tree.xpath('//a[normalize-space(.)="下页" or normalize-space(.)="下一页"]/@href')
    return rows, school_url(url, following[0]) if following else None


def fetch_feed(source, pages, mock, today):
    if source in discovery.FEEDS:
        return [row for page in range(1,pages+1) for row in discovery.query(source,today,page=page,mock=mock)]
    if mock:
        return [dict(title="本科课程临时调课通知（示例）", date=today.isoformat(),
                     url="https://example.invalid/course-change", source=source)]
    import requests
    config = channels().get(source)
    url = config["url"] if config else URLS[source]
    rows = {}
    visited = set()
    try:
        with requests.Session() as session:
            for _ in range(pages):
                if not url or url in visited:
                    break
                visited.add(url)
                response = session.get(url, timeout=20)
                response.raise_for_status()
                if config:
                    items, url = read_channel(response, config, source, session)
                else:
                    items, url = read_page(response.content, response.url, source)
                for row in items:
                    rows.setdefault(row["url"], row)
    except requests.RequestException:
        raise CampusError("NETWORK_ERROR", "读取学校通知栏目失败，请稍后重试。", 4) from None
    return list(rows.values())


def connect(mock):
    root = store.directory()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(root / ("demo-notices.sqlite3" if mock else "notices.sqlite3"), timeout=30)
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("CREATE TABLE IF NOT EXISTS subscriptions (id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT, keyword TEXT, hook TEXT, UNIQUE(source,keyword,hook))")
    db.execute("CREATE TABLE IF NOT EXISTS delivered (sub INTEGER REFERENCES subscriptions ON DELETE CASCADE, url TEXT, PRIMARY KEY(sub,url))")
    return db


def send_hook(name, row):
    import requests
    url = os.environ.get(name, "")
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username:
        raise invalid("Webhook 环境变量须包含有效的 HTTPS 地址。")
    try:
        response = requests.post(url, json={"text": row["title"], "notice": row}, timeout=12, allow_redirects=False)
        if not 200 <= response.status_code < 300:
            raise requests.RequestException
    except requests.RequestException:
        raise CampusError("DELIVERY_FAILED", "Webhook 未确认接收，稍后可重新投递。", 4) from None


def poll(db, args, mock, today):
    result = []
    feeds = {}
    rules = list(db.execute("SELECT id,source,keyword,hook FROM subscriptions ORDER BY id"))
    for key, source, keyword, hook in rules:
        if source not in feeds:
            try:
                feeds[source] = fetch_feed(source, args.pages, mock, today)
            except CampusError as exc:
                feeds[source] = []
                args.failed_sources = [*getattr(args,"failed_sources",[]),dict(source=source,code=exc.code)]
        for row in reversed(feeds[source]):
            if keyword.casefold() not in row["title"].casefold():
                continue
            with db:
                db.execute("BEGIN IMMEDIATE")
                if not db.execute("SELECT 1 FROM subscriptions WHERE id=?", (key,)).fetchone():
                    continue
                inserted = db.execute("INSERT OR IGNORE INTO delivered VALUES (?,?)", (key, row["url"])).rowcount
                if inserted:
                    if hook and not mock:
                        send_hook(hook, row)
                    result.append(dict(subscription=key, **row))
                    print(f'{row["date"]}  {row["title"]}  {row["url"]}', file=sys.stderr, flush=True)
    return result


def run(args, mock, today):
    op = args.operation
    if op == "sources":
        rows = [dict(id=k, name=v["name"], url=v["url"]) for k, v in channels().items()]
        rows.extend(dict(id=k,name=n,url=u) for k,(n,u) in discovery.FEEDS.items())
        rows.append(dict(id="teaching",name="教务处 · 教学通知（默认）",url=URLS["teaching"]))
        rows.append(dict(id="courses", name="教务处 · 课程安排", url=URLS["courses"]))
        return [r for r in rows if args.keyword.casefold() in (r["name"] + r["id"]).casefold()]
    if hasattr(args, "source") and args.source not in discovery.FEEDS and args.source not in URLS and args.source not in channels():
        raise invalid("未知通知栏目，请用 notices sources 查询编号。")
    if not 1 <= getattr(args, "pages", 1) <= 30:
        raise invalid("可读取 1–30 页通知。")
    if op in {"news", "changes"}:
        rows = fetch_feed(args.source, args.pages, mock, today)
        return [r for r in rows if args.keyword.casefold() in r["title"].casefold()
                and (op != "changes" or any(w in r["title"] for w in CHANGE_WORDS))]
    with closing(connect(mock)) as db:
        if op == "subscribe":
            with db:
                db.execute("INSERT OR IGNORE INTO subscriptions(source,keyword,hook) VALUES(?,?,?)",
                           (args.source, args.keyword, args.webhook_env))
        if op == "unsubscribe":
            with db:
                removed = db.execute("DELETE FROM subscriptions WHERE id=?", (args.id,)).rowcount
            return dict(id=args.id, removed=bool(removed))
        if op in {"subscribe", "subscriptions"}:
            return [dict(id=i, source=s, keyword=k, webhook_env=h or None)
                    for i, s, k, h in db.execute("SELECT id,source,keyword,hook FROM subscriptions ORDER BY id")]
        if op == "poll":
            return poll(db, args, mock, today)
        if args.interval < 30 or (args.count is not None and args.count < 1):
            raise invalid("检查间隔至少 30 秒，轮数须为正整数。")
        checks = delivered = 0
        while args.count is None or checks < args.count:
            try:
                delivered += len(poll(db, args, mock, today))
            except CampusError as exc:
                if exc.code not in {"NETWORK_ERROR", "DELIVERY_FAILED"} or checks + 1 == args.count:
                    raise
                print(str(exc), file=sys.stderr, flush=True)
            checks += 1
            if checks != args.count:
                time.sleep(args.interval)
        return dict(checks=checks, delivered=delivered)
