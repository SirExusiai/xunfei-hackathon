"""将本人核实的单次课程变更叠加到指定日期范围。"""
import json
from pathlib import Path

from .core import invalid, lesson, parse_date


def apply(rows, filename, start, end):
    try:
        changes = json.loads(Path(filename).read_text(encoding="utf-8-sig"))
    except (ValueError, OSError):
        raise invalid("无法读取 UTF-8 调停课 JSON 文件。") from None
    if not isinstance(changes, list):
        raise invalid("调停课文件应为数组。")
    rows = list(rows)
    for change in changes:
        if not isinstance(change, dict) or change.get("action") not in {"cancel", "add"}:
            raise invalid("每条变更需要 action=cancel 或 add。移课使用一条取消和一条新增。")
        day = parse_date(change.get("date"))
        course = change.get("course")
        first, last = change.get("start_section"), change.get("end_section")
        if not isinstance(course, str) or not course.strip() or type(first) is not int or not 1 <= first <= 11:
            raise invalid("每条变更需要课程全名和有效的起始节次。")
        if change["action"] == "add" and (type(last) is not int or not first <= last <= 11 or not isinstance(change.get("location"), str)):
            raise invalid("补课需要地点和起止节次。")
        if not start <= day <= end:
            continue
        matches = [r for r in rows if r["date"] == day.isoformat() and r["course"] == course and r["start_section"] == first]
        if change["action"] == "cancel":
            if len(matches) != 1:
                raise invalid("取消的课次与查询结果无法唯一匹配，请核对日期、课程和起始节次。")
            rows.remove(matches[0])
        elif not matches:
            rows.append(lesson(day, course, change["location"], first, last))
        else:
            raise invalid("新增课次已存在。")
    return sorted(rows, key=lambda r: (r["date"], r["start_section"], r["course"]))


def conflicts(rows):
    """在全部增删完成后，按日期和节次对已排序的课表检查交集。"""
    active = []
    result = []
    for row in rows:
        active = [r for r in active if r["date"] == row["date"] and r["end_section"] >= row["start_section"]]
        for other in active:
            result.append(dict(date=row["date"], courses=[other["course"], row["course"]],
                               start_section=row["start_section"], end_section=min(other["end_section"], row["end_section"])))
        active.append(row)
    return result
