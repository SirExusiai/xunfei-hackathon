# Adapted from XJTUToolBox, updated 2026-12-13. See THIRD_PARTY.md (GPL-3.0).
from __future__ import annotations

import copy
import math
from dataclasses import dataclass
from datetime import date
from typing import Any

import requests
from ..core import expired, unavailable

QMS_BASE_URL = "https://qms.xjtu.edu.cn"
QMS_TASKS_URL = f"{QMS_BASE_URL}/quality-client/my/tasks"
QMS_BUSINESS_CODE = "student-evaluation"

# Match complete option labels only. For example, 不满意 must never match 满意.
_POSITIVE_LABELS = {"好", "很好", "非常好", "优", "优秀", "满意", "非常满意"}
_NEGATIVE_LABELS = {"差", "很差", "非常差", "不合格", "不及格", "不满意", "非常不满意"}


class QMSError(RuntimeError):
    """QMS 接口返回错误或登录态失效时抛出。"""


def localized(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        if isinstance(value.get("text"), dict):
            value = value["text"]
        for key in ("zh_cn", "zh-CN", "zh", "en_us", "en-US", "en"):
            text = value.get(key)
            if isinstance(text, str) and text.strip():
                return text.strip()
    return ""


@dataclass
class QMSQuestionnaire:
    task_id: int
    plan_instance_id: int
    plan_title: str
    course_id: int
    course_name: str
    course_code: str
    teaching_class_code: str
    open_department: str
    lecturers: list[str]
    response_id: str
    status: str
    task: dict[str, Any]
    course: dict[str, Any]
    response: dict[str, Any]

    @property
    def finished(self) -> bool:
        return str(self.status).upper() != "DRAFT"

    @property
    def KCM(self) -> str:
        return self.course_name

    @property
    def BPJS(self) -> str:
        # 外层 lecturers 是整门课的名单；被评教师存放在当前答卷的 target 中。
        value: Any = self.response
        for key in ("target", "attributes", "course", "lecturers"):
            if not isinstance(value, dict):
                return ""
            value = value.get(key)
        if not isinstance(value, list):
            return ""
        names: list[str] = []
        for lecturer in value:
            name = lecturer.get("name") if isinstance(lecturer, dict) else None
            if isinstance(name, str) and name.strip() and name.strip() not in names:
                names.append(name.strip())
        return "、".join(names)

    @property
    def WJMC(self) -> str:
        return self.plan_title

    @property
    def KCMC(self) -> str:
        return self.course_name

    @property
    def JSXM(self) -> str:
        return self.BPJS

    @property
    def JXBID(self) -> str:
        return self.teaching_class_code or str(self.course_id)

    @property
    def BPR(self) -> str:
        return self.response_id

    @property
    def display_title(self) -> str:
        return f"{self.course_name} {self.BPJS or '未知教师'}"

    @property
    def deadline(self) -> date | None:
        value = self.course.get("evaluation_end_at")
        if not isinstance(value, str):
            return None
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None

    @property
    def display_description(self) -> str:
        details = [self.plan_title]
        if self.course_code:
            details.append(self.course_code)
        if self.open_department:
            details.append(self.open_department)
        return " · ".join(part for part in details if part)


class QMSAutoJudge:
    """西安交通大学 QMS（畅评 TronGauge）学生评教接口封装。"""

    def __init__(self, session: Any):
        self.session = session

    @staticmethod
    def _error_message(response: requests.Response) -> str:
        try:
            data = response.json()
        except ValueError:
            text = response.text.strip()
            return text[:300] if text else f"服务器返回 HTTP {response.status_code}"
        violations = data.get("violations")
        if isinstance(violations, list) and violations:
            messages = []
            for item in violations:
                if isinstance(item, dict):
                    field = item.get("field") or ""
                    message = item.get("message") or ""
                    messages.append(f"{field}: {message}" if field else str(message))
            if messages:
                return "；".join(messages)
        return str(data.get("message") or data.get("error") or f"服务器返回 HTTP {response.status_code}")

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Referer": QMS_TASKS_URL,
            "X-Requested-With": "XMLHttpRequest",
        }
        custom_headers = kwargs.pop("headers", None)
        if custom_headers:
            headers.update({str(k): str(v) for k, v in custom_headers.items()})
        kwargs.setdefault("timeout", 60)
        response = self.session.request(method, f"{QMS_BASE_URL}{path}", headers=headers, **kwargs)
        content_type = (response.headers.get("Content-Type") or "").lower()
        if response.status_code in (301, 302, 303, 307, 308) or "text/html" in content_type:
            raise expired()
        if response.status_code >= 400:
            raise QMSError(self._error_message(response))
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError as exc:
            raise QMSError("QMS 返回了无法解析的数据") from exc

    @staticmethod
    def _plan_from_task(task: dict[str, Any]) -> dict[str, Any]:
        plan_instance = task.get("plan_instance") or {}
        return plan_instance.get("plan") or task.get("plan") or {}

    @staticmethod
    def _is_student_evaluation_task(task: dict[str, Any]) -> bool:
        plan = QMSAutoJudge._plan_from_task(task)
        return plan.get("business_code") == QMS_BUSINESS_CODE

    def get_tasks(self) -> list[dict[str, Any]]:
        result = self._request("GET", "/api/quality/my/tasks", params={"planStatus": "IN_PROGRESS"})
        tasks = result.get("data") if isinstance(result, dict) else None
        if not isinstance(tasks, list):
            raise QMSError("QMS 任务列表格式异常")
        return [task for task in tasks if isinstance(task, dict) and self._is_student_evaluation_task(task)]

    def _get_grouped_courses(self, task_id: int, status: str) -> list[dict[str, Any]]:
        result = self._request(
            "GET",
            f"/api/quality/tasks/{task_id}/{QMS_BUSINESS_CODE}/grouped-courses",
            params={"status": status, "page": 0, "size": 1000, "tableMode": "CARD"},
        )
        data = result.get("data") if isinstance(result, dict) else None
        if not isinstance(data, list):
            raise QMSError("QMS 课程列表格式异常")
        return [course for course in data if isinstance(course, dict)]

    def get_questionnaires(self) -> tuple[list[QMSQuestionnaire], list[QMSQuestionnaire]]:
        """返回 (未完成, 已完成) 的课程评教列表。"""
        unfinished: list[QMSQuestionnaire] = []
        finished: list[QMSQuestionnaire] = []
        seen: set[str] = set()
        for task in self.get_tasks():
            plan = self._plan_from_task(task)
            plan_instance = task.get("plan_instance") or {}
            plan_title = localized(plan.get("primary_name"))
            task_id = int(task.get("id"))
            plan_instance_id = int(plan_instance.get("id") or 0)
            before_count = len(unfinished) + len(finished)
            task_errors: list[QMSError] = []
            for status in ("DRAFT", "ENABLED"):
                try:
                    courses = self._get_grouped_courses(task_id, status)
                except QMSError as exc:
                    task_errors.append(exc)
                    continue
                for course in courses:
                    lecturers = [str(name) for name in (course.get("lecturers") or []) if str(name).strip()]
                    for survey_entry in course.get("surveys") or []:
                        if not isinstance(survey_entry, dict):
                            continue
                        response = survey_entry.get("response") or {}
                        response_id = response.get("id") or survey_entry.get("response_id")
                        if not response_id or str(response_id) in seen:
                            continue
                        seen.add(str(response_id))
                        item = QMSQuestionnaire(
                            task_id=task_id,
                            plan_instance_id=plan_instance_id,
                            plan_title=plan_title,
                            course_id=int(course.get("course_id") or 0),
                            course_name=str(course.get("course_name") or course.get("primary_plan_course_name") or ""),
                            course_code=str(course.get("course_code") or ""),
                            teaching_class_code=str(course.get("teaching_class_code") or ""),
                            open_department=str(course.get("open_department") or ""),
                            lecturers=lecturers,
                            response_id=str(response_id),
                            status=str(response.get("status") or status),
                            task=task,
                            course=course,
                            response=response,
                        )
                        (finished if item.finished else unfinished).append(item)
            if task_errors and len(unfinished) + len(finished) == before_count:
                raise task_errors[0]
        unfinished.sort(key=lambda item: (item.course_name, item.BPJS))
        finished.sort(key=lambda item: (item.course_name, item.BPJS))
        return unfinished, finished

    def _get_response_detail(self, questionnaire: QMSQuestionnaire) -> dict[str, Any]:
        result = self._request("GET", f"/api/quality/responses/{questionnaire.response_id}")
        data = result.get("data") if isinstance(result, dict) else None
        if not isinstance(data, dict) or not isinstance(data.get("response"), dict):
            raise QMSError("无法读取 QMS 问卷详情")
        return data

    @staticmethod
    def _clamp_percent(percent: Any) -> float:
        try:
            value = float(percent)
        except (TypeError, ValueError):
            value = 100.0
        return max(0.0, min(100.0, value))

    @staticmethod
    def _round_score(value: float, decimal_places: Any) -> float | int:
        try:
            places = max(0, min(6, int(decimal_places)))
        except (TypeError, ValueError):
            places = 0
        rounded = round(float(value), places)
        return int(rounded) if places == 0 else rounded

    def _scoring_value(self, question: dict[str, Any], percent: float) -> float | int:
        options = question.get("options") or {}
        try:
            minimum = float(options.get("min_range", 0))
            maximum = float(options.get("max_range", 100))
        except (TypeError, ValueError):
            raise unavailable("评分范围不明确，请本人在学校页面填写。") from None
        if not math.isfinite(maximum - minimum) or maximum <= minimum:
            raise unavailable("评分范围不明确，请本人在学校页面填写。")
        value = minimum + (maximum - minimum) * (percent / 100.0)
        return self._round_score(value, options.get("decimal_places", 0))

    @staticmethod
    def _scored_choice(question, percent):
        choices = question.get("choices") or []
        try:
            ids = [str(choice["id"]) for choice in choices]
            raw = [choice["options"]["score"] for choice in choices]
            scores = [float(score) for score in raw]
        except (TypeError, ValueError, KeyError, OverflowError):
            raise unavailable("选项缺少明确分值，请本人在学校页面选择。") from None
        if (len(scores) < 2 or len(set(scores)) != len(scores) or len(set(ids)) != len(ids)
                or any(not c["id"] for c in choices) or any(isinstance(v, bool) for v in raw)
                or not all(map(math.isfinite, scores)) or not math.isfinite(max(scores) - min(scores))):
            raise unavailable("无法按分值唯一确定选项，请本人在学校页面选择。")
        # QMS single/matrix choices use ranks (1 = best), unlike SCORING.
        # Only override this direction when both endpoints explicitly agree.
        low, high = min(scores), max(scores)
        low_label = localized(choices[scores.index(low)].get("text")).strip()
        high_label = localized(choices[scores.index(high)].get("text")).strip()
        worst, best = high, low
        if low_label in _NEGATIVE_LABELS or high_label in _POSITIVE_LABELS:
            if low_label not in _NEGATIVE_LABELS or high_label not in _POSITIVE_LABELS:
                raise unavailable("选项文字与评分方向不明确，请本人在学校页面选择。")
            worst, best = low, high
        target = worst + (best - worst) * (percent / 100)
        distance = [abs(score - target) for score in scores]
        if distance.count(min(distance)) > 1:
            raise unavailable("目标分值位于两个选项正中，请调整比例或本人在学校页面选择。")
        return choices[distance.index(min(distance))]

    @staticmethod
    def _subjective_text(question: dict[str, Any], comment: str) -> str:
        options = question.get("options") or {}
        try:
            minimum = max(0, int(options.get("input_min_length") or 0))
        except (TypeError, ValueError):
            minimum = 0
        text = comment.strip()
        if len(text) < minimum:
            raise QMSError(f"评语至少需 {minimum} 字")
        return text

    def _build_answer(self, question: dict[str, Any], percent: float, comment: str) -> dict[str, Any] | None:
        qid = str(question.get("id") or "")
        qtype = str(question.get("type") or "")
        options = question.get("options") or {}
        if qtype == "TEXT_TITLE":
            return None
        if not qid or any(not sub.get("id") for sub in question.get("sub_questions") or []):
            raise unavailable("问卷题号不完整，请本人在学校页面核对。")
        base: dict[str, Any] = {
            "answer": [],
            "question_id": qid,
            "question_type": qtype,
            "score": None,
            "star": None,
            "input_answers": [],
        }
        if qtype == "SCORING":
            sub_questions = question.get("sub_questions") or []
            if sub_questions:
                value = self._scoring_value(question, percent)
                base["answer"] = [
                    {
                        "answer": [],
                        "question_id": str(sub.get("id") or ""),
                        "question_type": "SCORING",
                        "score": value,
                    }
                    for sub in sub_questions
                ]
            else:
                base["score"] = self._scoring_value(question, percent)
            return base
        if qtype == "MATRIX":
            choice = self._scored_choice(question, percent)
            if not question.get("sub_questions"):
                raise unavailable("矩阵题缺少子题，请本人在学校页面核对。")
            choice_score = choice["options"]["score"]
            child_answers = []
            total = 0.0
            for sub in question.get("sub_questions") or []:
                sub_id = sub.get("id")
                child_answers.append(
                    {
                        "answer": choice.get("id"),
                        "question_id": str(sub_id),
                        "question_type": "SINGLE_SELECTION",
                        "score": choice_score,
                    }
                )
                total += float(choice_score)
            base["answer"] = child_answers
            base["score"] = total
            return base
        if qtype in ("SHORT_ANSWER", "FILL_BLANK"):
            base["answer"] = self._subjective_text(question, comment)
            if qtype == "SHORT_ANSWER":
                base["preset_replies"] = []
            return base
        if qtype == "MULTI_SELECTION":
            raise unavailable("无法用单个评分比例推断多选题，请本人在学校页面选择。")
        if qtype == "SINGLE_SELECTION":
            choice = self._scored_choice(question, percent)
            choice_id = choice.get("id")
            base["answer"] = choice_id
            choice_options = choice.get("options") or {}
            base["score"] = choice_options.get("score")
            if choice_options.get("star"):
                base["star"] = choice_options.get("starCount") or choice_options.get("star_count")
            if (options.get("inputtedEnabled") or options.get("inputted_enabled")) and choice_options.get("inputEnabled"):
                base["input_answers"] = [{"choiceId": choice_id, "inputText": ""}]
            return base
        if qtype == "EVALUATION":
            raise QMSError("QMS 出现了暂不支持的评价题型：EVALUATION")
        raise QMSError("当前题型无法生成完整的拟答内容。")

    @staticmethod
    def _review(question, answer):
        title = localized(question.get("header")) or localized(question.get("title"))
        choices = {c["id"]: localized(c.get("text")) for c in question.get("choices") or []}
        children = question.get("sub_questions") or []
        rows = zip(children, answer["answer"], strict=True) if children else [(None, answer)]
        for sub, row in rows:
            text = title
            if sub:
                text = " / ".join(filter(None, [text, localized(sub.get("text")) or str(sub["id"])]))
            item = dict(question=text or row["question_id"], score=row["score"])
            if row["question_type"] == "SINGLE_SELECTION":
                item["choice"] = choices[row["answer"]] or str(row["answer"])
            elif isinstance(row["answer"], str):
                item["comment"] = row["answer"]
            yield item

    def build_more_survey_answers(self, detail: dict[str, Any], percent: Any, comment: str, *, review=None) -> list[dict[str, Any]]:
        percent_value = self._clamp_percent(percent)
        label_surveys = detail.get("labelSurvey") or detail.get("label_survey") or []
        if not isinstance(label_surveys, list):
            raise QMSError("QMS 问卷结构异常：缺少 labelSurvey")
        result: list[dict[str, Any]] = []
        for label in label_surveys:
            survey = label.get("survey") if isinstance(label, dict) else None
            if not isinstance(survey, dict) or not survey.get("id"):
                raise unavailable("问卷信息不完整，请本人在学校页面核对。")
            survey_id = survey["id"]
            answers = []
            for question in survey.get("questions") or []:
                if not isinstance(question, dict):
                    raise unavailable("题目信息不完整，请本人在学校页面核对。")
                answer = self._build_answer(question, percent_value, comment)
                if answer is not None:
                    answers.append(answer)
                    if review is not None:
                        review.extend(self._review(question, answer))
            if not answers:
                raise unavailable("未找到可填写的题目，请本人在学校页面核对。")
            result.append({"answers": answers, "survey_id": survey_id})
        if not result:
            raise QMSError("QMS 问卷结构异常：没有可填写的问卷")
        return result

    def submit_prepared(self, questionnaire, detail, answers):
        payload = dict(response=copy.deepcopy(detail["response"]),
                       extension_data={"lecturers": None, "slots": [], "is_new_response": False},
                       video_info=None, more_survey_answers=answers, status="ENABLED")
        self._request("PUT", f"/api/quality/more-survey/responses/{questionnaire.response_id}",
                      json=payload, allow_redirects=False)
