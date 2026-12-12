"""评教仅模拟提交，课表和离线规划均使用虚构数据。"""
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from demo.run import build_plan
from test_extensions import ExtensionCase
from test_live import LIVE
from xjtu_agent.cli import main
from xjtu_agent import store


class Planning(ExtensionCase):
    def test_adjusted_schedule_overlap(self):
        path = self.root / "changes.json"
        path.write_text(json.dumps([
            dict(action="add", date="2026-12-14", course="补课", location="A", start_section=2, end_section=3),
            dict(action="add", date="2026-12-14", course="后续", location="B", start_section=4, end_section=5)
        ]))
        cmd = ["--mock", "schedule", "week", "--date", "2026-12-14", "--changes-file", str(path)]
        result = self.invoke(cmd)
        self.assertEqual(len(result["data"]), 7)
        self.assertEqual(result["meta"]["conflicts"], [
            dict(date="2026-12-14", courses=["高等数学", "补课"], start_section=2, end_section=2)])
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
            self.assertEqual(main(cmd), 0)
        self.assertIn("课表冲突", err.getvalue())
        self.assertIn("--venue-id", self.invoke("--mock venues slots --venue-id 0".split(), 2)["error"]["message"])

    def test_missing_times_and_one_hour_shortfall(self):
        plan, gaps, uncertain = build_plan(date(2026, 12, 14),
            [dict(date="2026-12-14", start="08:00", end="09:40", course="数学")],
            [dict(date="2026-12-15", start=None, end=None, course="物理")],
            [dict(status="pending", title="实验", due_at="2026-12-14T12:00:00+08:00"),
             dict(status="pending", title="报告", due_at=None),
             dict(status="pending", title="作业", due_at="2026-12-19T12:00:00+08:00")])
        self.assertEqual(gaps, [("完成「实验」", 1)])
        self.assertEqual(len(uncertain), 2)
        self.assertEqual(plan[1][1], [])
        self.assertEqual(sum(len(slots) for _, slots in plan), 3)


@unittest.skipUnless(LIVE, "需要真实适配器依赖")
class Evaluation(ExtensionCase):
    def test_qms_choice_ranks_and_numeric_scores(self):
        from xjtu_agent.core import CampusError
        from xjtu_agent.upstream.qms import QMSAutoJudge
        judge = QMSAutoJudge(session=None)
        # XJTUToolBox test/qms/test_judge.py uses best=1, good=2, bad=3.
        choices = [dict(id=name, options=dict(score=rank))
                   for name, rank in [("bad", 3), ("best", 1), ("good", 2)]]
        questions = [
            dict(id="single", type="SINGLE_SELECTION", choices=choices),
            dict(id="matrix", type="MATRIX", choices=choices,
                 sub_questions=[dict(id="a"), dict(id="b")]),
            dict(id="score", type="SCORING", options=dict(min_range=1, max_range=20)),
        ]
        detail = dict(labelSurvey=[dict(survey=dict(id="s", questions=questions))])
        for percent, choice, rank, score in [(100, "best", 1, 20), (50, "good", 2, 10), (0, "bad", 3, 1)]:
            with self.subTest(percent=percent):
                review = []
                single, matrix, numeric = judge.build_more_survey_answers(
                    detail, percent, "", review=review)[0]["answers"]
                self.assertEqual((single["answer"], single["score"]), (choice, rank))
                self.assertEqual([(row["answer"], row["score"]) for row in matrix["answer"]],
                                 [(choice, rank)] * 2)
                self.assertEqual(matrix["score"], 2 * rank)
                self.assertEqual(numeric["score"], score)
                self.assertEqual([row["choice"] for row in review[:3]], [choice] * 3)
        for percent in (25, 75):
            with self.assertRaises(CampusError) as caught:
                judge.build_more_survey_answers(detail, percent, "")
            self.assertEqual(caught.exception.code, "UNSUPPORTED")

    def test_choice_score_and_recheck(self):
        from xjtu_agent import auth
        from xjtu_agent.upstream.qms import QMSAutoJudge
        with auth.Session("undergrad", {"sites": ["qms"], "ua": "fixture"}) as session:
            store.save("undergrad", session.snapshot())
        q = SimpleNamespace(response_id="r", finished=False, course_name="数学", BPJS="教师")
        choices = [dict(id=str(i), text=text, options=dict(score=i)) for i, text in [(0, "差"), (100, "好")]]
        question = dict(id="1", type="SINGLE_SELECTION", header={"text": {"zh_cn": "教学"}}, choices=choices)
        detail = dict(response={"id": "r"}, labelSurvey=[dict(survey=dict(id="s", questions=[question]))])
        self.enterContext(patch.object(QMSAutoJudge, "get_questionnaires", return_value=([q], [])))
        self.enterContext(patch.object(QMSAutoJudge, "_get_response_detail", return_value=detail))
        send = self.enterContext(patch.object(QMSAutoJudge, "submit_prepared"))
        cmd = "evaluations preview r --percent 100 --comment ok".split()
        submit = ["evaluations", "submit", *cmd[2:], "--confirm"]
        data = self.invoke(cmd)["data"]
        self.assertEqual(data["answers"][0]["answers"][0]["score"], 100)
        self.assertEqual(data["review"][0]["choice"], "好")
        self.assertEqual(data["review"][0]["question"], "教学")
        choices.reverse()
        self.assertEqual(self.invoke(submit, 3)["error"]["code"], "PREVIEW_CHANGED")
        question.update(type="MATRIX", sub_questions=[dict(id="sub", text="准备")])
        data = self.invoke(cmd)["data"]
        self.assertEqual(data["review"][0]["score"], 100)
        self.assertIn("准备", data["review"][0]["question"])
        choices[0]["text"] = {"zh_cn": "满意"}
        choices[1]["text"] = {"zh_cn": "不满意"}
        self.assertEqual(self.invoke(cmd)["data"]["review"][0]["choice"], "满意")
        choices[1]["text"] = {"zh_cn": "优秀"}
        self.assertEqual(self.invoke(submit, 5)["error"]["code"], "UNSUPPORTED")
        choices[1]["text"] = {"zh_cn": "不满意"}
        for value in (None, 0, "NaN"):
            choices[0]["options"]["score"] = value
            self.assertEqual(self.invoke(submit, 5)["error"]["code"], "UNSUPPORTED")
        send.assert_not_called()
