# Adapted from XJTUToolBox, 2026-12-11. See THIRD_PARTY.md (GPL-3.0).
import requests

from .util import JWXTUtil


class EmptyRoom:
    """
    封装教务系统中上空闲教室查询的相关接口
    """
    def __init__(self, session: requests.Session):
        """
        创建一个空闲教室查询对象。此类封装了一系列空闲教室相关的请求接口。
        """
        self.session = session

        # 空闲教室只在“学生”身份下可用，在“移动应用学生”身份下不可用，因此切换身份
        self._utils = JWXTUtil(session)
        self._utils.setRoleToStudent()

    def getCampusCode(self):
        """
        获得校区名称->代码的对应关系
        :return: dict，键为校区名称，值为对应的代码
        """
        response = self.session.post("https://jwxt.xjtu.edu.cn/jwapp/code/83a986fc-e677-400e-99a4-c7bb39c2ca35.do",
                                     headers={
                                         "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                                         "Referer": "https://jwxt.xjtu.edu.cn/jwapp/sys/kxjas/*default/index.do"
                                     })
        data = response.json()
        diction = {}
        for one in data["datas"]["code"]["rows"]:
            diction[one["name"]] = one["id"]
        return diction

    def getBuildingCode(self):
        """
        获得教学楼名称->代码的对应关系
        :return: dict，键为教学楼名称，值为对应的代码
        """
        response = self.session.post("https://jwxt.xjtu.edu.cn/jwapp/code/551fbcc3-cf07-4566-af1e-fc7ce272ddc1.do",
                                     headers={
                                         "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                                         "Referer": "https://jwxt.xjtu.edu.cn/jwapp/sys/kxjas/*default/index.do"
                                     })
        data = response.json()
        diction = {}
        for one in data["datas"]["code"]["rows"]:
            diction[one["name"]] = one["id"]
        return diction

    def getEmptyRoom(self, campusCode, buildingCode, date, startTime, endTime):
        """
        查询某个校区某栋教学楼在某天某个时间段内的空闲教室
        :param campusCode: 校区代码
        :param buildingCode: 教学楼代码
        :param date: 日期，格式为 YYYY-MM-DD
        :param startTime: 开始课程节次，1-11
        :param endTime: 结束课程节次，1-11
        :return: 空闲教室列表，示例如下：
        [{"name": "主楼D-302", "buildingName": "主楼D" ,"type": "答疑教室", "capacity": 4, "exam_capacity": 0, "campusName": "兴庆校区"},
        其中 capacity 表示教室的座位数，exam_capacity 表示考试时的座位数
        """
        response = self.session.post(
            "https://jwxt.xjtu.edu.cn/jwapp/sys/kxjas/modules/kxjscx/cxkxjs.do",
            data={
                "XXXQDM": campusCode,
                "JXLDM": buildingCode,
                "KXRQ": date,
                "KSJC": startTime,
                "JSJC": endTime,
                "pageSize": 500,
                "pageNumber": 1
            }
        )
        data = response.json()
        result = []
        for one in data['datas']['cxkxjs']['rows']:
            # 所有没有“类型”参数的教室都是接口想象出来的
            # 天知道这些教室为什么存在于系统里
            if one["JASLXDM"] is None:
                continue
            # 2026 年寒假时系统里多了一些测试教室；这些教室具有类型参数，但名称里含有“测试”二字
            # 过滤掉这些教室
            if "测试专用" in one["JASMC"]:
                continue
            result.append({
                "name": one["JASMC"],
                "buildingName": one["JXLDM_DISPLAY"],
                "type": one["JASLXDM_DISPLAY"],
                "capacity": one["SKZWS"],
                "exam_capacity": one["KSZWS"],
                "campusName": one["XXXQDM_DISPLAY"]
            })
        return result
