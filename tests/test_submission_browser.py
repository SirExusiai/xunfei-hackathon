"""可选的无校园网络浏览器回归，覆盖附件选择、最终保存与不明确表单。"""
from importlib.util import find_spec
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_extensions import ExtensionCase
from test_live import LIVE
from xjtu_agent.core import CampusError


@unittest.skipUnless(LIVE and find_spec("playwright") and os.environ.get("XJTU_BROWSER_TEST_CHANNEL"),
                     "需指定本机的 Playwright 测试浏览器频道")
class BrowserSubmission(ExtensionCase):
    def test_school_form_and_ambiguous_upload(self):
        from playwright.sync_api import Browser, BrowserType
        from xjtu_agent.auth import Session
        from xjtu_agent.actions import file_info
        from xjtu_agent.submission import submit_files

        target = "https://lms.xjtu.edu.cn/course/12/learning-activity#/21"
        file = self.root / "report.txt"
        file.write_text("fixture only", encoding="utf-8")
        files = SimpleNamespace(file=[str(file)], file_info=[file_info(file)])
        channel = os.environ["XJTU_BROWSER_TEST_CHANNEL"]
        page_html = """<meta charset="UTF-8"><h1>实验一</h1>
        <button onclick="document.querySelector('dialog').showModal()">提交作业</button>
        <dialog role="dialog"><input type="file" onchange="document.querySelector('span').textContent=this.files[0].name">
        <span></span><button onclick="console.log('saved:' + document.querySelector('input').files[0].name);
        document.querySelector('dialog').close()">保存</button></dialog>"""
        messages = []
        launch, new_context = BrowserType.launch, Browser.new_context
        def offline(browser, **kw):
            context = new_context(browser, offline=True, service_workers="block", **kw)
            context.route("**/*", lambda route: route.fulfill(status=200, content_type="text/html; charset=utf-8", body=page_html))
            context.on("page", lambda page: page.on("console", lambda msg: messages.append(msg.text)))
            return context
        with patch.object(BrowserType, "launch", lambda engine, **kw: launch(engine, headless=True, channel=channel)), patch.object(Browser, "new_context", offline):
            with Session("undergrad", {"sites":["lms"], "ua":"fixture"}) as session:
                submit_files(session, files, target, "实验一")
                self.assertIn("saved:report.txt", messages)
                messages.clear()
                page_html = page_html.replace("<span>", '<input type="file"><span>')
                with self.assertRaises(CampusError) as failed:
                    submit_files(session, files, target, "实验一")
                self.assertEqual(failed.exception.code, "INTERACTION_REQUIRED")
                self.assertEqual(messages, [])

