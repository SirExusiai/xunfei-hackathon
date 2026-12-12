"""Anonymous school directories, recruitment calendar and academic lectures."""

from datetime import datetime, timedelta
import re
from urllib.parse import urljoin, urlsplit

from .core import CampusError, CST, invalid

JOB = "https://job.xjtu.edu.cn"
MEETING = "https://meeting.xjtu.edu.cn"
NIC = "https://nic.xjtu.edu.cn"
PUBLIC = {"jobs", "fairs", "lectures", "lecture", "services"}
FEEDS = {
    "jobs": ("就业网 · 招聘信息", JOB),
    "fairs": ("就业网 · 招聘日历", JOB),
    "lectures": ("学术资源平台 · 讲座预告", MEETING),
}


def register(sub, commands, top):
    jobs = commands(sub(top, "jobs", "校园招聘信息与日历"), "就业")
    lectures = commands(sub(top, "lectures", "学术讲座预告"), "讲座")
    services = commands(sub(top, "services", "网信中心学生办事指南"), "指南")
    sub(services, "search", "检索办理流程和官方指南", "services").add_argument("keyword")
    sub(lectures, "show", "查看讲座详情", "lecture").add_argument("id", type=int)
    for group, name, op, label in [
        (jobs, "list", "jobs", "招聘岗位"),
        (jobs, "fairs", "fairs", "宣讲会、双选会"),
        (lectures, "list", "lectures", "讲座预告"),
    ]:
        node = sub(group, name, label, op)
        node.add_argument("--keyword", default="", help="筛选标题关键词")
        node.add_argument("--page", type=int, default=1, help="官网页码，从 1 开始")
        if op == "jobs":
            node.add_argument("--city", default="", help="在返回页中筛选工作城市")
        else:
            node.add_argument("--next", type=int, help="从今天起的天数")
            node.add_argument("--campus", default="", help="校区名称")


def link(base, path):
    url = urljoin(base, path)
    parsed = urlsplit(url)
    if not parsed.hostname or parsed.scheme not in {"http", "https"} or parsed.username:
        raise ValueError
    return url


def stamp(value):
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, CST).strftime("%Y-%m-%d %H:%M")
    return str(value or "")[:16].replace("T", " ")


def recruitment(session, op, page, keyword, start, end):
    fairs = op == "fairs"
    route = "/f/recruitmentFair/ajax_timeline" if fairs else "/f/recruitmentinfo/ajax_frontRecruitinfo"
    form = dict(pageNo=page, pageSize=15, title=keyword)
    if fairs:
        form.update(fairDate=start, endTime=end)
    else:
        form.update({"city": "", "positionType": "", "corporationNature": "", "corporationinfo.industry": ""})
    response = session.post(JOB + route, data=form, timeout=12)
    response.raise_for_status()
    payload = response.json()
    if payload["state"] != 1:
        raise ValueError
    entries = payload["data" if fairs else "object"]["list"]
    if not isinstance(entries, list):
        raise ValueError
    rows = []
    for item in entries:
        when = stamp(item.get("startTime"))
        until = stamp(item.get("endTime"))
        row = dict(title=item["title"], date=when[:10] or None, url=link(JOB, item["url"]), source=op)
        if fairs:
            row.update(
                kind=item.get("type"),
                start=when[11:] or None,
                end=until[11:] or None,
                end_date=until[:10] or None,
                location=item.get("holdPlace"),
                campus=item.get("campusLabel"),
            )
        else:
            row.update(
                company=item.get("corporationName"),
                city=item.get("cityName"),
                major=item.get("majorName"),
                end_date=until[:10] or None,
            )
        rows.append(row)
    return rows


def page_tree(session, url):
    from lxml import html

    response = session.get(url, timeout=12)
    response.raise_for_status()
    try:
        body = response.content.decode("utf-8-sig")
    except UnicodeDecodeError:
        body = response.content.decode("gb18030")
    return html.fromstring(body)


def lecture(session, identifier):
    url = MEETING + "/wxlecturecontent/" + str(identifier)
    tree = page_tree(session, url)
    fields = [v.text_content().strip() for v in tree.xpath('//div[@class="content"]/span[@class="inner"]')]
    title, when, speaker, mode, campus = fields[:5]
    place = tree.xpath(
        '//p[contains(normalize-space(.),"讲座地点") or contains(normalize-space(.),"报告地点")]/following::p[1]'
    )
    return dict(
        id=identifier,
        title=title,
        date=when[:10],
        start=when[11:16],
        speaker=speaker,
        campus=campus,
        mode=mode,
        location=place[0].text_content().strip() if place else None,
        source="lectures",
        url=url,
    )


def lecture_list(session, page, campus):
    base = MEETING + f"/wxlecturenotices/list/15/0/{page}/0/0"
    tree = page_tree(session, base)
    if campus:
        paths = [n.get("href") for n in tree.xpath('//p[@class="schooltype"]') if campus in n.text_content()]
        if not paths or not re.fullmatch(r"/wxlecturenotices/list/15/0/1/\d/0", paths[0]):
            raise invalid("无法匹配讲座校区。")
        tree = page_tree(session, MEETING + paths[0].replace("/0/1/", f"/0/{page}/", 1))
    rows = []
    for a in tree.xpath('//a[starts-with(@href,"/wxlecturecontent/")]'):
        when = re.search(r"\d{4}-\d\d-\d\d \d\d:\d\d", a.text_content())
        if not when:
            raise ValueError
        rows.append(
            dict(
                id=int(a.get("href").split("/")[-1]),
                title=a.xpath(".//h4")[0].text_content().strip(),
                date=when[0][:10],
                start=when[0][11:],
                speaker=a.xpath(".//p/span[2]")[0].text_content().strip(),
                url=link(MEETING, a.get("href")),
                source="lectures",
            )
        )
    if not rows and "讲座预告" not in tree.text_content():
        raise ValueError
    return rows


def guides(session):
    root = page_tree(session, NIC + "/xsfw.htm")
    rows = {}
    for a in root.xpath('//a[starts-with(@href, "xsfw/")]'):
        path = a.get("href")
        if not re.fullmatch(r"xsfw/[A-Za-z]+\.htm", path):
            continue
        url = NIC + "/" + path
        for item in page_tree(session, url).xpath('//a[starts-with(@href,"../info/")]'):
            href = link(url, item.get("href"))
            rows[href] = dict(category=a.text_content().strip(), title=item.text_content().strip(), url=href)
    if not rows:
        raise ValueError
    for category, title, url in [
        ("教务", "本科培养方案、指导性教学计划及选课学分查询", "https://jwxt.xjtu.edu.cn/"),
        ("校务", "一网通办服务大厅", "https://ywtb.xjtu.edu.cn/"),
        ("图书馆", "图书借阅与馆藏检索", "https://www.lib.xjtu.edu.cn/"),
        ("后勤", "兴庆校区水电报修及售电服务", "https://hq.xjtu.edu.cn/fwdh/nyfwzx.htm"),
    ]:
        rows[url] = dict(category=category, title=title, url=url)
    return list(rows.values())


def query(op, today, *, mock=False, page=1, keyword="", campus="", city="", count=None, identifier=None):
    if (
        not 1 <= page <= 500
        or count is not None
        and not 1 <= count <= 366
        or identifier is not None
        and identifier < 1
    ):
        raise invalid("页码 1–500，天数 1–366，讲座编号须为正整数。")
    start = today.isoformat() if count else ""
    end = (today + timedelta(days=count - 1)).isoformat() if count else ""
    if mock:
        title = dict(
            lecture="机器人讲座",
            lectures="机器人讲座",
            jobs="人工智能工程师",
            fairs="校园宣讲会",
            services="校园网邮箱报修指南",
        )[op]
        row = dict(
            id=identifier or 1,
            title=title,
            source=op,
            date=today.isoformat(),
            start="15:00",
            city="西安",
            campus="兴庆校区",
            url="https://example.invalid/" + op,
        )
        if op == "lecture":
            return row
        rows = [row] if page == 1 else []
    else:
        import requests
        from lxml.etree import ParserError

        try:
            with requests.Session() as session:
                if op == "lecture":
                    return lecture(session, identifier)
                if op == "services":
                    rows = guides(session)
                elif op == "lectures":
                    rows = lecture_list(session, page, campus)
                else:
                    rows = recruitment(session, op, page, keyword, start, end)
        except (
            KeyError,
            IndexError,
            ValueError,
            TypeError,
            AttributeError,
            ParserError,
            requests.exceptions.JSONDecodeError,
        ):
            raise CampusError("UPSTREAM_FORMAT", "学校页面结构已变化，无法可靠解析。", 4) from None
        except requests.RequestException:
            raise CampusError("NETWORK_ERROR", "无法读取学校公开栏目。", 4) from None
    return [
        r
        for r in rows
        if (not count or start <= (r.get("date") or "") <= end)
        and city in str(r.get("city") or "")
        and (op == "lectures" or campus in str(r.get("campus") or ""))
        and keyword.casefold() in " ".join(str(v) for v in r.values()).casefold()
    ]
