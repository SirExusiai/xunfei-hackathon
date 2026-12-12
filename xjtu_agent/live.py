"""校园端适配。网络请求由 upstream 中的服务模块负责。"""
from contextlib import ExitStack
from datetime import date, time
import re
import unicodedata
from urllib.parse import urlsplit

from lxml.etree import ParserError
import requests

from . import auth, learning, store, session_state as state
from .campus_services import CampusServices, public_query
from .exports import save_file
from .service_actions import ServiceActions
from .action_cli import WRITES_AND_HANDOFFS
from .upstream.qms import QMSError
from .upstream.venue import VenueAPIError, VenueBookingTimeError
from .core import CampusError, clock, days, expired, invalid, lesson, local_timestamp, unavailable
from .upstream.attendance.attendance import Attendance
from .upstream.auth.util import ServerError
from .upstream.fitness.score import Fitness
from .upstream.gmis.score import GraduateScore
from .upstream.jwxt.campuses import CAMPUS_BUILDING_DICT
from .upstream.jwxt.empty_room import EmptyRoom
from .upstream.jwxt.schedule import Schedule
from .upstream.jwxt.score import Score
from .upstream.lms.lms import LMSUtil


def exam_row(row):
    raw = unicodedata.normalize("NFKC", row.get("KSSJMS") or "").strip()
    result = dict(course=row["KCM"], date=None, start=None, end=None, location=row.get("JASMC"))
    if not raw:
        if row.get("KSRQ"):
            result["date"] = date.fromisoformat(row["KSRQ"][:10]).isoformat()
        return result
    matched = re.fullmatch(
        r"(\d{4}-\d{2}-\d{2})\s+(\d{1,2}):\s*(\d{2})\s*[-—–~至]\s*(\d{1,2}):\s*(\d{2})(?:\s*\([^)]*\))?", raw)
    if not matched:
        raise ValueError("考试时间格式未知")
    day, h, m, h2, m2 = matched.groups()
    start, end = time(int(h), int(m)), time(int(h2), int(m2))
    if end <= start:
        raise ValueError("考试时段无效")
    result.update(date=date.fromisoformat(day).isoformat(), start=start.strftime("%H:%M"), end=end.strftime("%H:%M"))
    return result


def timetable(rows, term_start, start, end):
    result = []
    for day in days(start, end):
        week = (day - term_start).days // 7
        for row in rows:
            mask = row["SKZC"]
            if not isinstance(mask, str) or not re.fullmatch("[01]+", mask):
                raise ValueError("教学周格式异常")
            if 0 <= week < len(mask) and mask[week] == "1" and int(row["SKXQ"]) == day.isoweekday():
                result.append(lesson(day, row["KCM"], row.get("JASMC"), int(row["KSJC"]), int(row["JSJC"])))
    return sorted(result, key=lambda item: (item["date"], item["start_section"]))


def submission_status(lms, detail):
    if detail["submit_by_group"]:
        group = detail.get("group_id")
        if group is None:
            return "unknown"
        submissions = lms.get_group_submissions(detail["id"], int(group))
        if not submissions:
            return "pending"
        return "submitted" if any(s.get("submitted_at") for s in submissions) else "unknown"
    count = detail.get("user_submit_count")
    if type(count) is not int or count < 0:
        return "unknown"
    return "submitted" if count else "pending"


class LiveCampus(CampusServices, ServiceActions):
    def __init__(self, session):
        self.session = session
        self.graduate = session.role == "graduate"

    def schedule(self, args):
        if args.source == "jwxt":
            api = Schedule(self.session)
            term = api.termString
            start = api.getStartOfTerm(term)
            rows = api.getSchedule(term)
        else:
            api = Attendance(self.session, self.graduate)
            term = api.getNearTerm()
            self.session.academic_term = term["name"]
            if getattr(args, "term", None):
                matches = [row for row in api.semesters if api._term_name(row) == args.term]
                if not matches:
                    raise invalid("该学期未出现在考勤站点的学期列表。")
                term = {**matches[0], "name": args.term}
            if getattr(args, "period", None) == "term":
                args.start = date.fromisoformat(term["startDate"][:10])
                args.end = date.fromisoformat(term["endDate"][:10])
                if not 0 <= (args.end - args.start).days <= 366:
                    raise ValueError("学期范围异常")
            start = date.fromisoformat(term["startDate"][:10])
            if args.start < start or args.end > date.fromisoformat(term["endDate"][:10]):
                raise unavailable("所选日期超出考勤系统当前学期覆盖范围。")
            rows = api.getScheduleLessons(term["name"])
        if args.start < start:
            raise unavailable("所选日期早于当前学期开学日期。")
        return timetable(rows, start, args.start, args.end)

    def exams(self, args):
        return [exam_row(row) for row in Schedule(self.session).getExamSchedule(getattr(args, "term", None))]

    def grades(self, args):
        if self.graduate:
            if getattr(args, "term", None):
                raise unavailable("研究生成绩接口未提供学期代码筛选。")
            rows = GraduateScore(self.session).grade()
        else:
            # Use raw scores so a missing component percentage cannot hide a valid total.
            rows = [dict(courseName=r["KCM"], coursePoint=r.get("XF"), score=r.get("ZCJ"), gpa=r.get("XFJD"))
                    for r in Score(self.session).grade(term=getattr(args, "term", None), jwapp_format=False)]
        return [dict(course=r["courseName"], credits=float(r["coursePoint"]) if r.get("coursePoint") not in (None, "") else None,
                     score=str(r["score"]) if r.get("score") is not None else None,
                     gpa=float(r["gpa"]) if r.get("gpa") not in (None, "") else None) for r in rows]

    def attendance(self, args):
        data = Attendance(self.session, self.graduate).getFlowRecordWithPage(args.page, args.page_size)
        return [dict(time=r.water_time, location=r.place, status=r.type_.name.lower()) for r in data["data"]]

    def classrooms(self, args):
        api = EmptyRoom(self.session)
        campuses, buildings = api.getCampusCode(), api.getBuildingCode()
        if args.campus not in campuses or args.campus not in CAMPUS_BUILDING_DICT:
            raise invalid("未找到该校区。")
        names = CAMPUS_BUILDING_DICT[args.campus]
        if args.building:
            if args.building not in buildings or args.building not in names:
                raise invalid("指定楼栋不在该校区的教务楼栋列表中。")
            names = [args.building]
        result = []
        for name in names:
            if name not in buildings:
                continue
            rows = api.getEmptyRoom(campuses[args.campus], buildings[name], args.date.isoformat(),
                                    args.section, args.end_section)
            for row in rows:
                result.append(dict(campus=row["campusName"], building=row["buildingName"], room=row["name"],
                                   capacity=int(row["capacity"]) if row["capacity"] is not None else None,
                                   date=args.date.isoformat(), start_section=args.section, end_section=args.end_section))
        return result

    def courses(self, args):
        return learning.courses(self.session, args, LMSUtil(self.session))

    def assignments(self, args):
        lms = LMSUtil(self.session)
        def detail_rows(course):
            rows = []
            for item in lms.get_course_activities(course["id"]):
                if item["type"] != "homework" or item["published"] is False:
                    continue
                detail = lms.get_homework_detail(int(item["id"]))
                if not detail["published"]:
                    continue
                rows.append(dict(id=detail["id"], course_id=course["id"], course=course["course"],
                                 title=detail["title"], due_at=local_timestamp(detail.get("end_time")),
                                 status=submission_status(lms, detail)))
            return rows
        return learning.assignments(self.session, args, lms, detail_rows)

    def archive_activities(self, course_id):
        return [r for r in LMSUtil(self.session).get_course_activities(course_id) if r.get("published") is True]

    def archive_uploads(self, activity_id):
        lms = LMSUtil(self.session)
        detail = lms._get_json(f"{lms.BASE_URL}/api/activities/{activity_id}")
        if detail.get("published") is not True:
            raise CampusError("ACCESS_DENIED", "该活动已撤回发布。", 5)
        return [dict(id=int(u["id"]), name=u["name"], size=u.get("size"), allow_download=u.get("allow_download") is True)
                for u in detail.get("uploads", []) if u.get("deleted") is False]

    def archive_download(self, upload, path):
        if not upload["allow_download"]:
            raise CampusError("ACCESS_DENIED", "附件未获准下载。", 5)
        with self.session.get(f"{LMSUtil.BASE_URL}/api/uploads/{int(upload['id'])}/blob", stream=True) as response:
            response.raise_for_status()
            return save_file(path, response.iter_content(65536), expected_size=upload["size"],
                             max_bytes=upload.get("max_bytes"))

    def archive(self, args):
        from .archive import make_archive
        return make_archive(self, args)

    def assignment(self, args):
        lms = LMSUtil(self.session)
        detail = lms.get_homework_detail(args.assignment_id)
        if detail.get("published") is not True:
            raise CampusError("ACCESS_DENIED", "作业尚未发布。", 5)
        return dict(id=detail["id"], title=detail["title"], due_at=local_timestamp(detail.get("end_time")),
                    status=submission_status(lms, detail),
                    attachments=[dict(id=int(u["id"]), name=u["name"], size=u.get("size"),
                                      allow_download=u.get("allow_download") is True)
                                 for u in detail.get("uploads", []) if u.get("deleted") is False])

    def attachment(self, args):
        detail = self.assignment(args)
        attachment = next((a for a in detail["attachments"] if a["id"] == args.upload_id and a["allow_download"]), None)
        if attachment is None:
            raise CampusError("ACCESS_DENIED", "作业中没有允许下载的该附件。", 5)
        return self.archive_download(attachment, args.output)

    def replays(self, args):
        rows = LMSUtil(self.session).get_course_activities(args.course_id)
        return [dict(id=r["id"], course_id=args.course_id, title=r["title"],
                     start=local_timestamp(r.get("start_time")), end=local_timestamp(r.get("end_time")))
                for r in rows if r["type"] == "lesson" and r["published"] is True]

    def _tracks(self, args):
        videos = LMSUtil(self.session).get_recordings(args.lesson_id)
        if videos is None:
            raise CampusError("ACCESS_DENIED", "该活动未发布或并非课程回放。", 5)
        return videos

    def tracks(self, args):
        return [dict(id=int(v["id"]), label=v["label"], size=v["size"], media_type=v["play_type"],
                     allow_download=bool(v["download_url"])) for v in self._tracks(args)]

    def recording(self, args):
        for track in self._tracks(args):
            if int(track["id"]) == args.track_id and track["download_url"]:
                url = track["download_url"]
                parsed = urlsplit(url)
                if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None:
                    raise CampusError("UPSTREAM_FORMAT", "回放站点未提供有效的 HTTPS 下载地址。", 4)
                with self.session.get(url, stream=True) as response:
                    response.raise_for_status()
                    return save_file(args.output, response.iter_content(65536), expected_size=track["size"],
                                     max_bytes=getattr(args, "max_bytes", None))
        raise CampusError("ACCESS_DENIED", "该回放没有允许下载的指定轨道。", 5)


FITNESS_STAGES = {
    urlsplit(auth.FITNESS_LOGIN_URL).path: "登录入口",
    urlsplit(auth.FitnessLaunch.USER_INFO_URL).path: "会话初始化",
    urlsplit(Fitness.YEARS_URL).path: "学年查询",
    urlsplit(Fitness.SCORE_URL).path: "成绩查询",
}


def fetch(operation, args, saved):
    site = "academic"
    if operation in {"assignments", "courses", "assignment", "attachment", "replays", "tracks", "recording", "archive", "homework_submit"}:
        site = "lms"
    elif operation in {"attendance", "terms", "records"} or (operation == "schedule" and args.source == "attendance"):
        site = "attendance"
    elif operation in {"balance", "transactions", "recharge"}:
        site = "card"
    elif operation in {"years", "fitness_scores"}:
        site = "fitness"
    elif operation in {"availability", "areas", "seats", "booking", "reserve", "cancel_seat", "library_manage", "campus", "set_campus", "layout"}:
        site = "library"
    elif operation in {"evaluations", "evaluate", "preview"}:
        site = "qms"
    elif operation in {"venues", "slots", "orders", "venue_book", "venue_pay", "venue_cancel"}:
        site = "venue"
    elif operation == "check":
        site = args.service

    # 只在业务请求前决定使用哪一份会话。明确指定网络时绝不跨网络回退。
    profile = getattr(args, "profile", None)
    auto = profile is not None and getattr(args, "network", None) is None
    network = saved[2].get("network", "direct")
    if site in auth.DIRECT_ONLY and network == "webvpn":
        saved = store.read(profile=profile, network="direct") if auto else None
        if not saved:
            raise unavailable("此站点仅支持直连，请使用 --network direct 登录。")
    if site == "library" and network == "direct" and not auth.can_reach_campus_network():
        saved = store.read(profile=profile, network="webvpn") if auto else None
        if not saved:
            raise auth.webvpn_required(profile)
    version, role, payload = saved
    if role == "graduate" and (operation in {"exams", "classrooms"} or
                               (operation == "schedule" and args.source == "jwxt")):
        raise unavailable("此命令依赖本科教务系统，当前研究生身份缺少已核实的对应接口。")

    def query(session):
        if operation in WRITES_AND_HANDOFFS or operation == "preview":
            args.action_network = session.network
            args.action_identity = (role, payload.get("identity"), payload.get("generation", version))
            args.action_version = version
        if profile and payload.get("scoped"):
            session.cache_context = (profile, session.network, version)
        session.identity = payload.get("identity") or profile
        if payload.get("term_date") == clock().date().isoformat():
            session.academic_term = payload.get("term")
        if operation == "check":
            if not auth._verified(session, site):
                raise expired()
            return dict(session="saved", role=role, verified=True, service=site, network=session.network)
        try:
            if operation == "homework_submit":
                try:
                    return LiveCampus(session).homework_submit(args)
                finally:
                    if getattr(args, "write_started", False):
                        store.clear_learning(profile, session.network)
            return getattr(LiveCampus(session), operation)(args)
        except ServerError as exc:
            if str(exc.code) == "401":
                raise expired() from None
            raise

    def latest():
        current = store.read(profile=profile, network=session.network)
        if (not current or current[1] != role or
                current[2].get("generation", current[0]) != payload.get("generation", version) or
                (payload.get("identity") and current[2].get("identity") != payload["identity"]) or
                site in current[2].get("blocked", [])):
            state.changed()
        return current

    if site in payload.get("blocked", []):
        raise CampusError("AUTH_REQUIRED", f"已退出该站点，请运行 xjtu auth login --service {site}。", 3)
    with auth.Session(role, state.select(payload, site)) as session, ExitStack() as renewal:
        owner = None
        gateway = None

        def renew_site(*, gateway_expired=False):
            nonlocal session, version, payload, owner, gateway
            if profile and owner is None:
                owner = renewal.enter_context(store.login_lock(profile, wait=store.LOGIN_WAIT))
                current = latest()
                if current[0] != version:
                    if operation in WRITES_AND_HANDOFFS:
                        state.changed()
                    # A concurrent login may already have repaired this exact site.
                    version, _, payload = current
                    session = renewal.enter_context(auth.Session(role, state.select(payload, site)))
                    gateway = auth.verified_gateway(session)
                    gateway_expired = session.network == "webvpn" and gateway is None
                    if not gateway_expired and site in session.sites and auth._verified(session, site):
                        return
            if not gateway_expired:
                try:
                    auth.authorize(session, site)
                    return
                except CampusError as exc:
                    if exc.code != "AUTH_EXPIRED":
                        raise
            if not profile or operation in WRITES_AND_HANDOFFS:
                raise expired()
            if not gateway_expired and gateway is None and session.network == "webvpn":
                gateway = auth.verified_gateway(session)
            version, _, payload = auth.recover(
                profile, site, session.network, (version, role, payload), owner, gateway=gateway
            )
            session = renewal.enter_context(auth.Session(role, state.select(payload, site)))

        renewed = False
        if site == "library" and session.network == "webvpn":
            try:
                auth.verify_library_gateway(session, profile)
                gateway = session.snapshot()
            except CampusError as exc:
                if (exc.code != "AUTH_EXPIRED" or not profile or operation in WRITES_AND_HANDOFFS
                        or not store.provider(profile)):
                    raise
                renew_site(gateway_expired=True)
                renewed = True
        try:
            if not renewed and site not in session.sites:
                renew_site()
                renewed = True
            try:
                result = query(session)
            except CampusError as exc:
                if renewed or exc.code != "AUTH_EXPIRED" or operation in WRITES_AND_HANDOFFS:
                    raise
                renew_site()
                result = query(session)
        except (requests.ConnectionError, requests.Timeout):
            if site == "library" and session.network == "direct" and operation not in WRITES_AND_HANDOFFS:
                raise CampusError(
                    "NETWORK_ERROR",
                    "图书馆直连失败。请检查校园网，或在个人终端运行 "
                    + auth.library_vpn_command(args.profile) + " 后重试。",
                    4,
                ) from None
            raise
        except CampusError as exc:
            if exc.code == "AUTH_EXPIRED":
                option = f" --profile={profile}" if profile else ""
                raise CampusError("AUTH_EXPIRED", f"本站需要本人重新验证，请使用原账号运行 xjtu auth login{option} --service {site} --network {session.network}。", 3) from None
            raise

        original = state.select(payload, site)
        snapshot = session.snapshot()
        dirty = any(original.get(k) != v for k,v in snapshot.items())
        if dirty or (payload.get("scoped") and not getattr(args, "cache_only",False)):
            updated = state.updated(payload, session, site)
            if not dirty and payload.get("scoped") and all(payload.get(k)==updated.get(k) for k in ("term","term_date","identity")):
                store.touch(version,site,updated["checked"][site])
            elif updated != payload and not store.save(role, updated, previous=version, profile=profile, owner=owner):
                if getattr(args, "write_started", False) or getattr(args, "waiting_for_record", False):
                    raise CampusError("ACTION_UNVERIFIED", "办理期间会话改变，请先核对结果。", 4)
                if not profile or owner:
                    state.changed()
                # Never replace a newer login with incidental cookie updates from a reader.
                latest()
        return result


def run(operation, args, saved=None):
    # Keep the conservative error contract for legacy one-shot confirmations.
    direct = operation in WRITES_AND_HANDOFFS and getattr(args, "confirm", False)
    try:
        if operation == "login":
            return auth.login(args)
        if operation == "calendar" or (operation == "classrooms" and args.source == "public"):
            return public_query(operation, args)
        return fetch(operation, args, saved)
    except requests.exceptions.JSONDecodeError:
        raise CampusError("UPSTREAM_FORMAT", "校园站点未返回预期的 JSON。", 4) from None
    except requests.HTTPError as exc:
        if exc.response is not None and exc.response.status_code == 401:
            raise expired() from None
        if exc.response is not None and 500 <= exc.response.status_code < 600:
            target = urlsplit(exc.response.url)
            if target.hostname == auth.FITNESS_HOST:
                stage = FITNESS_STAGES.get(target.path, "服务")
                raise CampusError(
                    "FITNESS_UNAVAILABLE",
                    f"校方体测{stage}暂时不可用（HTTP {exc.response.status_code}），请稍后再试，无需重复登录。", 4,
                ) from None
        if (direct or getattr(args, "waiting_for_record", False)) and exc.response is not None and exc.response.status_code >= 500:
            raise CampusError("ACTION_UNVERIFIED", "学校服务异常，请先核对办理记录再重试。", 4) from None
        raise CampusError("UPSTREAM_ERROR", "校园站点返回 HTTP 错误。", 4) from None
    except VenueBookingTimeError as exc:
        raise CampusError("VENUE_BOOKING_TIME", str(exc), 4) from None
    except VenueAPIError:
        raise CampusError("UPSTREAM_ERROR", "体育场馆系统返回了无法识别的提示页，请在校方场馆页面查看通知。", 4) from None
    except QMSError:
        raise CampusError("UPSTREAM_ERROR", "学校评教系统未接受操作，请核对问卷要求和登录状态。", 4) from None
    except requests.RequestException:
        if direct or getattr(args, "waiting_for_record", False):
            raise CampusError("ACTION_UNVERIFIED", "连接中断，请先核对学校记录，再决定是否重试。", 4) from None
        raise CampusError("NETWORK_ERROR", "校园站点连接失败，请检查校园网或校方 VPN。", 4) from None
    except ServerError as exc:
        if str(exc.code) == "401":
            raise expired() from None
        raise CampusError("UPSTREAM_ERROR", "校园站点未接受请求，请检查身份、验证信息和服务状态。", 4) from None
    except (ValueError, TypeError, IndexError, KeyError, AttributeError, ParserError):
        raise CampusError("UPSTREAM_FORMAT", "校园站点返回的数据格式与已核实的接口不符。", 4) from None
