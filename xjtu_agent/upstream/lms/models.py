# Adapted from XJTUToolBox, 2026-12-11. See THIRD_PARTY.md (GPL-3.0).
# 此文件存储了与思源学堂服务器交互时需要的各个返回结果/请求体的类型定义
# 所有调用接口和上方定义的数据结构具有如下约定：
#     1. 和 Python 语义一致，所有数据结构中标记为 Optional 的字段在服务器返回缺失时会被标注为 None。
#     2. 如果服务器返回结果缺少了一个必需（没有被标为 Optional）的字段：
#      - 如果接口返回一个数据结构的列表，那么返回列表中不会包含这个数据
#      - 如果接口返回类型为 Optional[xxx]，那么会返回 None
#      - 其他情况下会抛出 ValueError 异常，表示服务器返回了一个不符合预期格式的结果
from __future__ import annotations

from typing import Any, TypedDict, Optional


class LMSDepartment(TypedDict):
    """
    学生所属的学院信息
    """
    # 学院的 id，无规律
    id: Optional[int]
    # 学院名称，如“电子与信息学部”
    name: Optional[str]
    # 未知含义
    code: Optional[str]


class LMSAcademicYear(TypedDict):
    """
    思源学堂上获取到的，课程所属学年的信息
    """
    id: int
    code: str
    name: str
    sort: Optional[int]


class LMSSemester(TypedDict):
    """
    思源学堂上获取到的，课程所属学期的信息
    """
    id: Optional[int]
    code: str
    name: Optional[str]
    real_name: Optional[str]
    sort: Optional[int]


class LMSGrade(TypedDict):
    """
    课程针对的年级信息
    """
    id: int
    # 年级名称，如“2021级”
    name: str


class LMSInstructor(TypedDict):
    """
    课程教师的信息
    """
    id: int
    name: str
    avatar_big_url: Optional[str]


class LMSCourseAttributes(TypedDict):
    """
    课程的一些属性信息，包含课程是否发布、学生数量、教学班级名称等
    """
    published: bool
    student_count: int
    teaching_class_name: Optional[str]


class LMSCourseSummary(TypedDict):
    """
    课程的基本信息摘要
    """
    # 课程的 ID
    id: int
    # 课程的名称
    name: str
    # 课程代码，比如 SOFT510711
    course_code: Optional[str]
    # 课程的学科代码
    subject_code: Optional[str]
    # 课程类型数字；暂时不确定是什么含义
    course_type: Optional[int]
    # 课程的学分
    credit: Optional[str]
    # 课程是否必修
    compulsory: Optional[bool]
    # 课程针对的年级
    grade: Optional[LMSGrade]
    # 课程的教学班级名称
    klass: Optional[str]
    # 不知道什么意思
    is_mute: bool
    # 课程开始的日期
    start_date: Optional[str]
    # 课程结束的日期
    end_date: Optional[str]
    # 不知道什么意思
    org_id: Optional[int]
    # 不知道什么意思，似乎没有意义，全是 null
    study_completeness: Any
    # 学年信息
    academic_year: Optional[LMSAcademicYear]
    # 学期信息
    semester: Optional[LMSSemester]
    # 开课单位信息
    department: LMSDepartment
    # 教师信息
    instructors: list[LMSInstructor]
    # 学生数量等杂项信息
    course_attributes: Optional[LMSCourseAttributes]


class LMSActivityBrief(TypedDict):
    """
    活动的简要信息，仅包含从活动列表接口返回的字段。
    由 _extract_activity_brief 填充。
    """
    id: Optional[int]
    course_id: Optional[int]
    type: Optional[str]
    title: Optional[str]
    module_id: Optional[int]
    start_time: Optional[str]
    end_time: Optional[str]
    submit_by_group: Optional[bool]
    published: Optional[bool]
    created_at: Optional[str]
    updated_at: Optional[str]


class LMSReplayError(TypedDict):
    """
    获取回放信息时可能出现的错误信息结构
    """
    code: int
    message: str
    status: str
    details: dict[str, Any]

class LMSReplayVideosResponse(TypedDict):
    """
    获取回放视频时，获得的数据结构
    """
    lesson_videos: list["LMSReplayVideo"]
    error: Optional[LMSReplayError]

class LMSReplayVideo(TypedDict):
    """
    用于表示一个回放视频的信息结构
    """
    # 视频的 ID，可能是一个数字字符串
    id: int
    # 标签，包含两种："INSTRUCTOR" 和 "ENCODER"，分别是包含教师的大角度视频和教室电脑内录视频
    label: str
    # 是否默认静音播放
    mute: bool
    # 是否是最好的音频。在网站上，INSTRUCTOR 和 ENCODER 视频通常都伴有音频流；is_best_audio 标记了哪个视频的音频更好，会被默认播放
    # is_best_audio=true 的视频通常 mute=false。反之同理
    is_best_audio: bool
    # 视频的 MIME 类型，如 "video/mp4"
    play_type: str
    # 视频的下载地址
    download_url: str
    # 视频的在线播放地址
    play_url: str
    # 似乎是一个用于请求视频播放地址的 key，但具体用途不清楚
    file_key: str
    # 视频的大小，单位为字节
    size: int
