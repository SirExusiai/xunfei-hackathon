"""Canonical LMS terms and short-lived, per-account query caches."""

import re
import requests
from .upstream.auth.util import ServerError
from . import store
from .core import invalid, clock, CampusError


def term_code(course):
    match = re.fullmatch(r"(\d{4})-([1-3])", str((course.get("semester") or {}).get("code")))
    if match:
        year, part = match.groups()
        return f"{year}-{int(year) + 1}-{part}"


def current(today):
    year = today.year - int(today.month < 8)
    return f"{year}-{year + 1}-{1 if today.month >= 8 or today.month == 1 else 2}"


def cached(session, args, key, ttl, loader):
    if not getattr(session, "cache_context", None):
        return loader()
    return store.cached(*session.cache_context, key, ttl, loader, args)


def courses(session, args, api):
    def load():
        return [dict(id=r["id"], course=r["name"], term=term_code(r),
                     start_date=r.get("start_date"), end_date=r.get("end_date")) for r in api.get_my_courses()]

    # v2 可能已丢弃缺少学期的课程，不能用于判定完整性。
    rows = cached(session, args, "courses:v3", 21600, load)
    term = getattr(args, "term", None)
    if not term:
        return rows
    if term == "current":
        term = getattr(session, "academic_term", None)
        if term and re.fullmatch(r"[0-9]{4}-[0-9]{4}-[1-3]", str(term)):
            args.term_basis = "campus"
        else:
            term = current(clock().date())
            args.term_basis = "calendar_estimate"
    args.selected_term = term
    missing = [r["id"] for r in rows if r["term"] is None]
    args.unmapped_courses = len(missing)
    if missing:
        args.unmapped_course_ids = missing
    if rows and args.unmapped_courses == len(rows):
        raise CampusError("UPSTREAM_FORMAT", "没有可识别的学期，请用 xjtu lms courses 和 xjtu lms assignments list 取消学期筛选补查。", 4)
    return [r for r in rows if r["term"] == term]


def assignments(session, args, api, detail):
    selected = courses(session, args, api)
    if args.course_id is not None:
        selected = [r for r in selected if r["id"] == args.course_id]
        if not selected:
            if getattr(args, "unmapped_courses", 0):
                raise invalid("未在所选学期找到该课程，部分课程学期未知。请去掉 --term 后按课程编号补查。")
            raise invalid("指定课程不在本人的查询范围内，请查看 lms courses。")
    rows = []
    for course in selected:
        try:
            rows.extend(cached(session, args, f"tasks:{course['id']}", 600, lambda: detail(course)))
        except (requests.RequestException, ValueError, KeyError, ServerError, CampusError) as exc:
            if not getattr(args, "partial", False):
                raise
            if isinstance(exc, CampusError) and exc.exit_code != 4 or str(getattr(exc, "code", "")) == "401":
                raise
            args.failed_courses.append(course["id"])
    return rows
