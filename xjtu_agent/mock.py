"""随演示日期移动的一组虚构教学数据。"""
from datetime import date, timedelta
from types import SimpleNamespace

from .exports import save_file
from .demo_actions import DEFAULT_BOOKING, state
from .core import CampusError, days, invalid, lesson
from .upstream.jwxt.campuses import CAMPUS_BUILDING_DICT


# 一帧 2×2 的 YUV4MPEG 演示视频，能以 .y4m 打开。
SAMPLE_VIDEO = b"YUV4MPEG2 W2 H2 F1:1 Ip A1:1 C420jpeg\nFRAME\n" + bytes([96] * 4 + [128, 128])


class MockCampus:
    def __init__(self, today, profile=None):
        self.profile = profile
        self.today = today
        self.monday = today + timedelta(days=7 - today.weekday())

    def schedule(self, args):
        if getattr(args, "period", None) == "term":
            term = self.terms(args)[0]
            if args.term not in (None, term["term"]):
                raise invalid("演示数据仅包含 schedule terms 列出的学期。")
            args.start, args.end = date.fromisoformat(term["start"]), date.fromisoformat(term["end"])
        weekly = {0: ("高等数学", "主楼A-101", 1, 2), 1: ("数据结构", "中2-201", 5, 6),
                  2: ("大学物理", "主楼B-202", 3, 4), 3: ("数据结构", "中2-201", 3, 4),
                  4: ("大学物理实验", "工程馆-103", 5, 6)}
        return [lesson(day, *weekly[day.weekday()]) for day in days(args.start, args.end)
                if day.weekday() in weekly]

    def terms(self, args):
        year = self.today.year
        if self.today.month >= 8:
            start, end = date(year, 8, 1), date(year + 1, 1, 31)
            name = f"{year}-{year + 1}-1"
        elif self.today.month == 1:
            start, end = date(year - 1, 8, 1), date(year, 1, 31)
            name = f"{year - 1}-{year}-1"
        else:
            start, end = date(year, 2, 1), date(year, 7, 31)
            name = f"{year - 1}-{year}-2"
        return [dict(term=name, start=start.isoformat(), end=end.isoformat())]

    def exams(self, args):
        if getattr(args, "term", None) not in (None, self.terms(args)[0]["term"]):
            return []
        return [dict(course=course, date=(self.monday + timedelta(days=offset)).isoformat(),
                     start=start, end=end, location=room)
                for course, offset, start, end, room in [
                    ("高等数学", 3, "14:00", "16:00", "主楼A-201"),
                    ("大学物理", 5, "09:00", "11:00", "主楼B-101")]]

    def courses(self, args):
        term = self.terms(args)[0]
        return [dict(id=i, course=name, term=term["term"], start_date=term["start"], end_date=term["end"])
                for i, name in [(101, "高等数学"), (102, "数据结构"), (103, "大学物理")]]

    def assignments(self, args):
        rows = [(201, 102, "二叉树遍历实验", 1, "pending"), (202, 103, "实验误差分析", 4, "pending"),
                (203, 101, "积分习题", 0, "submitted")]
        names = {r["id"]: r["course"] for r in self.courses(args)}
        return [dict(id=i, course_id=c, course=names[c], title=title,
                     due_at=f"{self.monday + timedelta(days=offset)}T20:00:00+08:00", status=state(f"assignment-{i}", status, profile=self.profile))
                for i, c, title, offset, status in rows if args.course_id in (None, c)]

    def grades(self, args):
        if getattr(args, "term", None) not in (None, self.terms(args)[0]["term"]):
            return []
        return [dict(course="线性代数（示例）", credits=3.0, score="88", gpa=3.7)]

    def attendance(self, args):
        if args.page > 1:
            return []
        return [dict(time=f"{self.today} 07:55:00", location="主楼A-101", status="valid")]

    def classrooms(self, args):
        rooms = [("兴庆校区", "主楼A", "主楼A-101", 80, {3, 4, 7, 8}),
                 ("兴庆校区", "中2", "中2-201", 52, {2, 3, 4}), ("创新港校区", "1号巨构", "1-102", 48, {3, 5})]
        if args.campus not in CAMPUS_BUILDING_DICT:
            raise invalid("未找到该校区。")
        if args.building and args.building not in CAMPUS_BUILDING_DICT[args.campus]:
            raise invalid("指定楼栋不在该校区的教务楼栋列表中。")
        return [dict(campus=c, building=b, room=r, capacity=n, date=args.date.isoformat(),
                     start_section=args.section, end_section=args.end_section)
                for c, b, r, n, free in rooms if c == args.campus and args.building in (None, b)
                and all(i in free for i in range(args.section, args.end_section + 1))]


    def records(self, args):
        if args.page != 1 or not args.start <= self.today <= args.end:
            return []
        return [dict(term=self.terms(args)[0]["term"], date=self.today.isoformat(), week=1, start_section=1,
                     end_section=2, location="主楼A-101", teacher="示例教师", status="normal")]

    def assignment(self, args):
        rows = self.assignments(SimpleNamespace(course_id=None))
        for row in rows:
            if row["id"] == args.assignment_id:
                text = "二叉树遍历练习（演示附件）"
                attachments = [dict(id=301, name="练习.txt", size=len(text.encode()), allow_download=True)]
                return dict(id=row["id"], title=row["title"], due_at=row["due_at"], status=row["status"],
                            attachments=attachments if row["id"] == 201 else [])
        raise CampusError("DATA_UNAVAILABLE", "没有这项演示作业。", 4)

    def attachment(self, args):
        files = self.assignment(args)["attachments"]
        if not any(item["id"] == args.upload_id for item in files):
            raise CampusError("ACCESS_DENIED", "作业中没有允许下载的该附件。", 5)
        return save_file(args.output, ["二叉树遍历练习（演示附件）".encode()])

    def replays(self, args):
        if args.course_id != 102:
            return []
        return [dict(id=401, course_id=102, title="树的遍历（示例）", start=f"{self.today}T08:00:00+08:00",
                     end=f"{self.today}T09:50:00+08:00")]

    def calendar(self, args):
        return [dict(year="2026-2027", url="https://example.invalid/2026-2027.jpg")]

    def availability(self, args):
        if args.campus not in (None,"east"):
            raise CampusError("CAMPUS_MISMATCH","演示数据仅提供兴庆校区。",5)
        return [dict(campus="east",floor="xingqing2floor",area="demo-east",name="演示阅览区",available=1,total=2)]

    def areas(self, args):
        return [dict(area="demo-east", name="演示阅览区")] if args.floor == "xingqing2floor" else []

    def seats(self, args):
        current = self.booking(args)
        seats = [dict(seat_id=seat, available=not current or current["seat_id"] != seat) for seat in ("A01", "A02")]
        return [r for r in seats if not args.available or r["available"]] if args.area == "demo-east" else []

    def booking(self, args):
        return state("booking", DEFAULT_BOOKING, profile=self.profile)

    def years(self, args):
        year = self.today.year if self.today.month >= 9 else self.today.year - 1
        return [dict(year_num=str(year), name=f"{year} 学年", checked=True)]

    def fitness_scores(self, args):
        if args.year != self.years(args)[0]["year_num"]:
            raise CampusError("DATA_UNAVAILABLE", "演示数据未收录该体测学年。", 4)
        return dict(year=args.year, total_score="84", total_grade="良好",
                    items=[dict(key="jump", name="立定跳远", score="85", grade="良好")])

    def balance(self, args):
        credits = state("recharges", [], profile=self.profile)
        return dict(balance_cents=credits[-1]["balance_cents"] if credits else 4500, pending_amount_cents=0, lost=False, frozen=False,
                    expire_date="2029-07-01", card_type="示例学生卡")

    def recharge(self, cents):
        def credit(rows):
            before = rows[-1]["balance_cents"] if rows else 4500
            receipt = dict(time=f"{self.today} 13:00:00", amount_cents=cents, balance_cents=before+cents, type_name="示例充值")
            return [*rows, receipt]
        return state("recharges", [], update=credit, profile=self.profile)[-1]

    def transactions(self, args):
        covered = args.start <= self.today <= args.end
        rows = [dict(time=f"{self.today} 12:30:00", amount_cents=-1250, merchant="示例食堂",
                     balance_cents=4500, type_name="消费")] if covered else []
        for receipt in state("recharges", [], profile=self.profile):
            if args.start <= date.fromisoformat(receipt["time"][:10]) <= args.end:
                rows.append(dict(**receipt, merchant="示例充值"))
        rows.sort(key=lambda row: (row["time"], row["balance_cents"]), reverse=True)
        offset = (args.page - 1) * args.page_size
        return dict(total=len(rows), records=rows[offset:offset + args.page_size])

    def tracks(self, args):
        if args.lesson_id != 401:
            raise CampusError("ACCESS_DENIED", "演示数据中没有该回放。", 5)
        return [dict(id=501, label="ENCODER", size=len(SAMPLE_VIDEO), media_type="video/x-yuv4mpeg",
                     allow_download=True)]

    def recording(self, args):
        if not any(v["id"] == args.track_id for v in self.tracks(args)):
            raise CampusError("ACCESS_DENIED", "该回放没有允许下载的指定轨道。", 5)
        return save_file(args.output, [SAMPLE_VIDEO])

    def archive_activities(self, course_id):
        args = SimpleNamespace(course_id=course_id)
        updated = "2026-12-01T10:00:00+08:00"
        tasks = [dict(type="homework", updated_at=updated, **r) for r in self.assignments(args)]
        return tasks + [dict(type="lesson", updated_at=updated, **r) for r in self.replays(args)]

    def archive_uploads(self, aid):
        return self.assignment(SimpleNamespace(assignment_id=aid))["attachments"]

    def archive_download(self, upload, path):
        return self.attachment(SimpleNamespace(assignment_id=201, upload_id=upload["id"], output=path))

    def archive(self, args):
        from .archive import make_archive
        return make_archive(self, args)
