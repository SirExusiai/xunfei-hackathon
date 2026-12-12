# Adapted from XJTUToolBox, 2026-12-11. See THIRD_PARTY.md (GPL-3.0).
from __future__ import annotations

from typing import Any, Mapping, Optional, List

from urllib.parse import parse_qs, quote, urlparse
from requests import Session

from .models import LMSActivityBrief, LMSGrade, LMSInstructor, LMSCourseSummary, LMSReplayVideo, LMSReplayError, LMSReplayVideosResponse


class LMSUtil:
    """
    思源学堂 API 封装。

    所有调用接口和上方定义的数据结构具有如下约定：
    1. 和 Python 语义一致，所有数据结构中标记为 Optional 的字段在服务器返回缺失时会被标注为 None。
    2. 如果服务器返回结果缺少了一个必需（没有被标为 Optional）的字段：
     - 如果接口返回一个数据结构的列表，那么返回列表中不会包含这个数据
     - 如果接口返回类型为 Optional[xxx]，那么会返回 None
     - 其他情况下会抛出 ValueError 异常，表示服务器返回了一个不符合预期格式的结果
    """

    BASE_URL = "https://lms.xjtu.edu.cn"

    RMS_BASE_URL = "https://rms-v5.xjtu.edu.cn"

    def __init__(self, session: Session):
        """
        创建一个 LMSUtil 实例。
        传入的 `session` 应使用 `app.sessions.lms_session.LMSSession`
        或其他已经完成思源学堂登录认证的 `requests.Session`。
        """
        self.session = session
        self._lesson_player_token_cache = {}
        self._lesson_player_rms_token_cache = {}

    def get_my_courses(self) -> list[LMSCourseSummary]:
        """获取课程列表原始结构：`{\"courses\": [...]}`。

        :raises: JSONDecodeError: 无法解析响应中的 JSON 数据
        :raises: ValueError: 响应数据格式不符合预期，例如缺少 "courses" 字段或 "courses" 不是列表
        :raises: requests.HTTPError: HTTP 请求失败，例如返回非 200 状态码
        """
        data = self._post_json(f"{self.BASE_URL}/api/my-courses")
        if not isinstance(data, dict):
            raise ValueError("Unexpected response from /api/my-courses: expected object.")

        courses = data["courses"]
        if not isinstance(courses, list):
            raise ValueError("Unexpected response from /api/my-courses: 'courses' is not a list.")

        return [self._extract_course_summary(one) for one in courses]

    def get_course_activities(self, course_id: int) -> list[LMSActivityBrief]:
        """获取课程活动列表。这里返回的内容是活动的简要信息，只包含在 LMSActivityBrief 中定义的字段。"""
        data = self._get_json(f"{self.BASE_URL}/api/courses/{course_id}/activities")
        if not isinstance(data, dict):
            raise ValueError(f"Unexpected response from /api/courses/{course_id}/activities: expected object.")

        activities = data["activities"]
        if not isinstance(activities, list):
            raise ValueError(
                f"Unexpected response from /api/courses/{course_id}/activities: 'activities' is not a list."
            )

        extracted_activities = [self._extract_activity_brief(one) for one in activities if isinstance(one, dict)]
        return extracted_activities

    def get_homework_detail(self, activity_id: int) -> dict:
        """查询原始作业详情。CLI 只投影截止时间及提交状态。"""
        data = self._get_json(f"{self.BASE_URL}/api/activities/{activity_id}")
        if not isinstance(data, dict) or data["type"] != "homework":
            raise ValueError("思源学堂作业详情格式有误")
        return data

    def get_group_submissions(self, activity_id: int, group_id: int) -> list:
        """沿用 _get_submission_list 中已确认的小组提交路径。"""
        data = self._get_json(f"{self.BASE_URL}/api/activities/{activity_id}/groups/{group_id}/submission_list")
        if not isinstance(data, dict) or not isinstance(data.get("list"), list):
            raise ValueError("思源学堂小组提交记录格式有误")
        return data["list"]

    @staticmethod
    def _extract_course_summary(course: Mapping[str, Any]) -> LMSCourseSummary:
        # 2026-12-12: 缺少学期的可见课程仍可能有作业。仅要求可用的课程 ID 和名称。
        if (not isinstance(course, Mapping) or not str(course.get("id")).isdecimal()
                or not isinstance(course.get("name"), str) or not course["name"].strip()):
            raise ValueError("思源学堂课程缺少有效的 ID 或名称")
        instructors_raw = course.get("instructors") or []
        # 教师的信息
        instructors: List[LMSInstructor] = []
        for one in instructors_raw:
            if not isinstance(one, Mapping):
                continue
            try:
                instructor = LMSInstructor(
                    id=int(one["id"]),
                    name=one["name"],
                    avatar_big_url=one.get("avatar_big_url"),
                )
                instructors.append(instructor)
            except (KeyError, TypeError, ValueError):
                continue

        academic_year = course.get("academic_year")
        semester = course.get("semester")
        department = course.get("department") or {}
        course_attributes = course.get("course_attributes")

        # 课程针对的年级信息。注意有些课程可能没有这个字段，我们用 None 表示缺失。
        grade: Optional[LMSGrade] = course.get("grade", None)
        if grade is not None:
            try:
                grade: LMSGrade = {
                    "id": int(grade["id"]),
                    "name": grade["name"],
                }
            except (KeyError, TypeError, ValueError):
                grade = None

        try:
            result: LMSCourseSummary = {
                "id": int(course["id"]),
                "name": course["name"],
                "course_code": course.get("course_code"),
                "course_type": course.get("course_type"),
                "credit": course.get("credit"),
                "compulsory": course.get("compulsory"),
                "start_date": course.get("start_date"),
                "end_date": course.get("end_date"),
                "subject_code": course.get("subject_code"),
                "grade": grade,
                "academic_year": {
                    "id": academic_year["id"],
                    "code": academic_year["code"],
                    "name": academic_year["name"],
                    "sort": academic_year.get("sort"),
                } if isinstance(academic_year, Mapping) and academic_year.keys() >= {"id", "code", "name"} else None,
                "semester": {
                    "id": semester.get("id"),
                    "code": semester["code"],
                    "name": semester.get("name"),
                    "real_name": semester.get("real_name"),
                    "sort": semester.get("sort"),
                } if isinstance(semester, Mapping) and semester.get("code") else None,
                "department": {
                    "id": department.get("id"),
                    "name": department.get("name"),
                    "code": department.get("code"),
                },
                "instructors": instructors,
                "klass": course.get("klass"),
                "is_mute": bool(course.get("is_mute")),
                "org_id": course.get("org_id"),
                "study_completeness": course.get("study_completeness"),
                "course_attributes": {
                    "published": course_attributes["published"],
                    "student_count": course_attributes["student_count"],
                    "teaching_class_name": course_attributes.get("teaching_class_name"),
                } if isinstance(course_attributes, Mapping) and course_attributes.keys() >= {"published", "student_count"} else None,
            }

        except KeyError:
            raise ValueError("思源学堂课程摘要格式有误") from None

        return result

    @staticmethod
    def _extract_activity_brief(activity: Mapping[str, Any]) -> LMSActivityBrief:
        """
        从返回的活动列表中的单个活动数据中提取出 LMSActivityBrief 的简要信息。
        """

        result: LMSActivityBrief = {
            "id": activity.get("id"),
            "course_id": activity.get("course_id"),
            "type": activity.get("type"),
            "title": activity.get("title"),
            "module_id": activity.get("module_id"),
            "start_time": activity.get("start_time"),
            "end_time": activity.get("end_time"),
            "submit_by_group": activity.get("submit_by_group"),
            "published": activity.get("published"),
            "created_at": activity.get("created_at"),
            "updated_at": activity.get("updated_at"),
        }

        return result

    def _get_json(self, url: str, **kwargs: Any) -> dict[str, Any] | list[Any]:
        """
        请求某个网址，返回其响应的 JSON 内容。如果响应状态码不是 2xx，将抛出 `requests.HTTPError`。如果响应不是有效的 JSON，将抛出 `json.JSONDecodeError`。
        """
        response = self.session.get(url, **kwargs)
        response.raise_for_status()
        return response.json()

    def _post_json(self, url: str, **kwargs: Any) -> dict[str, Any] | list[Any]:
        """
        请求某个网址，返回其响应的 JSON 内容。与 `_get_json` 类似，但使用 POST 方法。
        """
        response = self.session.post(url, **kwargs)
        response.raise_for_status()
        return response.json()


    def _get_lesson_player_url_response(
        self,
        lesson_activity_id: int,
        *,
        from_page: str = "course",
        timeout: float | tuple[float, float] | None = None,
    ) -> str:
        data = self._get_json(
            f"{self.BASE_URL}/api/lessons/{lesson_activity_id}/player-url",
            params={"from_page": from_page},
            timeout=timeout,
        )
        if not isinstance(data, dict):
            raise ValueError(f"Unexpected response from /api/lessons/{lesson_activity_id}/player-url: expected object.")
        return data.get("url")

    def _get_lesson_player_url(
        self,
        lesson_activity_id: int,
        *,
        from_page: str = "course",
        timeout: float | tuple[float, float] | None = None,
    ) -> str:
        player_url = self._get_lesson_player_url_response(lesson_activity_id, from_page=from_page, timeout=timeout)
        if isinstance(player_url, str) and player_url:
            return player_url
        raise ValueError(f"Missing player url for lesson activity {lesson_activity_id}.")

    def _get_lesson_player_token(
        self,
        lesson_activity_id: int,
        *,
        from_page: str = "course",
        timeout: float | tuple[float, float] | None = None,
    ) -> str:
        cached = self._lesson_player_token_cache.get(lesson_activity_id)
        if cached:
            return cached

        player_url = self._get_lesson_player_url(lesson_activity_id, from_page=from_page, timeout=timeout)
        token = self._extract_url_query_param(player_url, "token")
        if not token:
            raise ValueError(f"Missing token in player url for lesson activity {lesson_activity_id}.")
        self._lesson_player_token_cache[lesson_activity_id] = token
        return token

    def _exchange_embed_token(
        self,
        player_token: str,
        *,
        timeout: float | tuple[float, float] | None = None,
    ) -> str:
        data = self._get_json(
            f"{self.RMS_BASE_URL}/api/v1/auth/embed-token",
            params={"token": player_token},
            timeout=timeout,
        )
        if not isinstance(data, dict):
            raise ValueError("Unexpected response from /api/v1/auth/embed-token: expected object.")

        error = data.get("error")
        if isinstance(error, Mapping):
            code = error.get("code")
            if isinstance(code, int) and code != 0:
                raise ValueError(f"embed-token exchange failed: code={code}, message={error.get('message')!r}")

        rms_token = data.get("data")
        if isinstance(rms_token, str) and rms_token:
            return rms_token
        raise ValueError("Missing rms token from /api/v1/auth/embed-token response.")

    def _get_lesson_player_rms_token(
        self,
        lesson_activity_id: int,
        *,
        from_page: str = "course",
        timeout: float | tuple[float, float] | None = None,
    ) -> str:
        cached = self._lesson_player_rms_token_cache.get(lesson_activity_id)
        if cached:
            return cached

        player_token = self._get_lesson_player_token(lesson_activity_id, from_page=from_page, timeout=timeout)
        rms_token = self._exchange_embed_token(player_token, timeout=timeout)
        self._lesson_player_rms_token_cache[lesson_activity_id] = rms_token
        return rms_token

    def _get_replay_videos(
        self,
        replay_code: str | int,
        *,
        lesson_activity_id: int | None = None,
        token: str | None = None,
        timeout: float | tuple[float, float] | None = None,
    ) -> LMSReplayVideosResponse:
        """获取回放视频信息。"""
        normalized_replay_code = self._normalize_replay_code(replay_code)
        if normalized_replay_code is None:
            raise ValueError("Missing replay code for replay video request.")

        auth_token = token
        if auth_token is None and lesson_activity_id is not None:
            auth_token = self._get_lesson_player_rms_token(lesson_activity_id, timeout=timeout)

        request_kwargs: dict[str, Any] = {}
        if auth_token:
            request_kwargs["headers"] = {"Authorization": f"Bearer {auth_token}"}
        if timeout is not None:
            request_kwargs["timeout"] = timeout

        data = self._get_json(
            f"{self.RMS_BASE_URL}/api/embed/lesson-activities/captures/{quote(normalized_replay_code, safe='')}",
            params={
                "lesson_activity_id": lesson_activity_id,
            },
            **request_kwargs,
        )
        if not isinstance(data, dict):
            raise ValueError("Unexpected replay videos response: expected object.")
        return self._extract_replay_videos(data)

    @staticmethod
    def _normalize_replay_code(value: Any) -> Optional[str]:
        """将回放标识规范化为字符串，便于比较、缓存与接口请求。"""
        if isinstance(value, int):
            return str(value)
        if isinstance(value, str):
            text = value.strip()
            return text or None
        return None

    @staticmethod
    def _extract_replay_video(video: Mapping[str, Any]) -> LMSReplayVideo:
        try:
            result: LMSReplayVideo = \
                {
                    "id": video["id"],
                    "label": video["label"],
                    "mute": video["mute"],
                    "is_best_audio": video["is_best_audio"],
                    "play_type": video["play_type"],
                    "download_url": video["download_url"],
                    "file_key": video["file_key"],
                    "play_url": video["play_url"],
                    "size": video["size"],
                }
        except KeyError:
            raise ValueError(f"Missing required replay video fields in: {video!r}")

        return result

    def _extract_replay_videos(self, replay_videos_data: Mapping[str, Any]) -> LMSReplayVideosResponse:
        error_obj: Mapping[str, Any] | None = None
        top_error = replay_videos_data.get("error")
        if isinstance(top_error, Mapping):
            error_obj = top_error
        else:
            data_obj = replay_videos_data.get("data")
            if isinstance(data_obj, Mapping):
                nested_error = data_obj.get("error")
                if isinstance(nested_error, Mapping):
                    error_obj = nested_error

        if error_obj is not None:
            # 出现错误，此时汇报错误信息并返回空视频列表。
            code_raw = error_obj.get("code")
            code: Optional[int] = self._coerce_int(code_raw)

            if code is not None and code != 0:
                error: LMSReplayError = {
                    "code": code,
                    "message": error_obj.get("message", ""),
                    "status": error_obj.get("status", ""),
                    "details": error_obj.get("details", {}),
                }
                result: LMSReplayVideosResponse = \
                {
                    "error": error,
                    "lesson_videos": []
                }
                return result

        lesson_videos_raw = replay_videos_data.get("lesson_videos", [])
        if not isinstance(lesson_videos_raw, list):
            lesson_videos_raw = []

        if not lesson_videos_raw:
            data = replay_videos_data.get("data")
            if isinstance(data, Mapping):
                nested = data.get("lesson_videos", [])
                if isinstance(nested, list):
                    lesson_videos_raw = nested

        lesson_videos = [self._extract_replay_video(one) for one in lesson_videos_raw if isinstance(one, Mapping)]
        result: LMSReplayVideosResponse = {"lesson_videos": lesson_videos, "error": None}
        return result

    @staticmethod
    def _coerce_int(value: Any) -> int | None:
        """
        尝试将一个值转换为整数。如果值已经是整数类型，直接返回；如果值是一个只包含数字的字符串，则转换为整数后返回；否则返回 None。
        """
        if isinstance(value, int):
            return value
        if isinstance(value, str) and value.isdigit():
            return int(value)
        return None

    @staticmethod
    def _extract_url_query_param(url: str, key: str) -> str | None:
        if not url:
            return None
        try:
            values = parse_qs(urlparse(url).query).get(key, [])
        except Exception:
            return None
        if not values:
            return None
        first = values[0]
        if isinstance(first, str) and first:
            return first
        return None
    
    def get_recordings(self, lesson_id: int):
        detail = self._get_json(f"{self.BASE_URL}/api/activities/{lesson_id}")
        if detail.get("published") is not True or detail.get("type") != "lesson":
            return None
        props = (detail.get("lesson_resource") or {}).get("properties") or {}
        external = (detail.get("data") or {}).get("external_live_detail") or {}
        code = detail.get("replay_code") or props.get("replay_code") or external.get("replay_id")
        if not code:
            return []
        payload = self._get_replay_videos(code, lesson_activity_id=lesson_id)
        if payload["error"]:
            from ..auth.util import ServerError
            raise ServerError(payload["error"]["code"], "回放站点未接受请求。")
        return payload["lesson_videos"]
