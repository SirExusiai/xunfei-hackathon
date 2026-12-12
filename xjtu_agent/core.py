from datetime import date, datetime, timedelta, timezone

from .upstream.schedule.xjtu_time import getClassEndTime, getClassStartTime, isSummerTime

CST = timezone(timedelta(hours=8))


class CampusError(Exception):
    def __init__(self, code, message, exit_code):
        super().__init__(message)
        self.code = code
        self.exit_code = exit_code
        self.guidance = {}

    def as_dict(self):
        return dict(code=self.code, message=str(self), **self.guidance)


def invalid(message):
    return CampusError("INVALID_ARGUMENT", message, 2)


def expired():
    return CampusError("AUTH_EXPIRED", "登录状态已失效或本站需要重新验证，请在个人终端运行 xjtu auth login。", 3)


def unavailable(message):
    return CampusError("UNSUPPORTED", message, 5)


def clock():
    return datetime.now(CST).replace(microsecond=0)


def parse_date(value):
    try:
        result = date.fromisoformat(value)
        if result.isoformat() == value:
            return result
    except (TypeError, ValueError):
        pass
    raise invalid("日期请使用 YYYY-MM-DD 格式。")


def lesson(day, course, location, first, last):
    summer = isSummerTime(day)
    return dict(date=day.isoformat(), course=course, location=location,
                start_section=first, end_section=last,
                start=getClassStartTime(first, summer).strftime("%H:%M"),
                end=getClassEndTime(last, summer).strftime("%H:%M"))


def days(start, end):
    for offset in range((end - start).days + 1):
        yield start + timedelta(days=offset)


def local_timestamp(value):
    if not value:
        return None
    instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=CST)
    return instant.astimezone(CST).isoformat(timespec="seconds")
