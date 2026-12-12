"""读校园服务的上游模型，仅输出命令约定的字段。"""
from dataclasses import asdict

import requests

from .core import CampusError, invalid
from .upstream.attendance.attendance import Attendance
from .upstream.card.campus_card import CampusCard
from .upstream.fitness.score import Fitness
from .upstream.jwxt.calendar import SchoolCalendar
from .upstream.library.seats import CAMPUS_FLOORS, Library


def snapshot_rooms(session, args):
    day = args.date.isoformat()
    response = session.get("https://gh-release.xjtutoolbox.com/",
                           params={"file": f"static/empty_room/{day}.json"}, timeout=20)
    if response.status_code == 404:
        raise CampusError("DATA_UNAVAILABLE", f"暂无 {day} 的公开排课文件，无法判断是否有空教室。本科生可改用 --source jwxt 查教务系统。", 4)
    response.raise_for_status()
    campus = response.json().get(args.campus)
    if campus is None or (args.building and args.building not in campus):
        raise CampusError("DATA_UNAVAILABLE", "公开排课文件未收录该校区或楼栋。本科生可改用 --source jwxt 查教务系统。", 4)
    rows = []
    for building, rooms in campus.items():
        if args.building and args.building != building:
            continue
        for room, record in rooms.items():
            states = record["status"]
            if not isinstance(states, list) or len(states) < args.end_section:
                raise ValueError("节次数据不完整")
            available = states[args.section - 1:args.end_section]
            if not all(type(state) is int and state in (0, 1) for state in available):
                raise ValueError("未知教室状态")
            if all(state == 0 for state in available):
                size = record.get("size")
                rows.append(dict(campus=args.campus, building=building, room=room, capacity=int(size) if size is not None else None,
                                 date=day, start_section=args.section, end_section=args.end_section))
    return rows


def public_query(op, args):
    with requests.Session() as session:
        if op == "calendar":
            images = SchoolCalendar(session).get_calendar_images()
            if not images:
                raise CampusError("DATA_UNAVAILABLE", "教务处页面未包含可识别的校历图片。", 4)
            return [asdict(image) for image in images]
        return snapshot_rooms(session, args)


class CampusServices:
    def records(self, args):
        api = Attendance(self.session, self.graduate)
        records = api.attendanceDetailByTime(args.start.isoformat(), args.end.isoformat(), args.page, args.page_size)
        return [dict(**({"course":r.course} if getattr(r,"course",None) else {}),term=r.term_string, date=r.date.isoformat(), week=r.week, start_section=r.start_time,
                     end_section=r.end_time, location=r.location, teacher=r.teacher, status=r.status.name.lower())
                for r in records]

    def terms(self, args):
        api = Attendance(self.session, self.graduate)
        return [dict(term=api._term_name(row), start=row["startDate"][:10], end=row["endDate"][:10])
                for row in api.semesters]

    def availability(self, args):
        api = Library(self.session)
        campus = api.campus()["campus"]
        if args.campus and campus != args.campus:
            raise CampusError("CAMPUS_MISMATCH","图书馆当前校区不匹配，请核对 library campus。",5)
        rows = []
        for floor in CAMPUS_FLOORS[campus]:
            for area, name in api.get_area_names(floor).items():
                stats = api.area_stats.get(area)
                if not stats:
                    seats,_ = api.get_seats(area)
                    available,total = sum(s.available for s in seats), len(seats)
                else:
                    available,total = stats.available,stats.total
                rows.append(dict(campus=campus,floor=floor,area=area,name=name,available=available,total=total))
        return sorted(rows,key=lambda r:-r["available"])

    def areas(self, args):
        if args.floor not in {floor for floors in CAMPUS_FLOORS.values() for floor in floors}:
            raise invalid("楼层码不在上游楼层表中，请运行 library floors。")
        return [dict(area=key, name=name) for key, name in Library(self.session).get_area_names(args.floor).items()]

    def seats(self, args):
        rows, _ = Library(self.session).get_seats(args.area)
        return [asdict(row) for row in rows if not args.available or row.available]

    def booking(self, args):
        return Library(self.session).get_my_booking()

    def years(self, args):
        return [asdict(row) for row in Fitness(self.session).get_years()]

    def fitness_scores(self, args):
        report = Fitness(self.session).get_score(args.year)
        if report is None:
            return None
        return dict(year=args.year, total_score=report.total_score, total_grade=report.total_grade,
                    items=[dict(key=i.key, name=i.name, score=i.score, grade=i.grade) for i in report.items])

    def balance(self, args):
        info = CampusCard(self.session).get_card_info()
        return dict(balance_cents=info.balance_cents, pending_amount_cents=info.pending_amount_cents,
                    lost=info.lost, frozen=info.frozen, expire_date=info.expire_date, card_type=info.card_type)

    def transactions(self, args):
        total, rows = CampusCard(self.session).get_transactions(args.start, args.end, args.page, args.page_size)
        return dict(total=total, records=[dict(time=r.time, amount_cents=r.amount_cents, merchant=r.merchant,
                                               balance_cents=r.balance_cents, type_name=r.type_name) for r in rows])
