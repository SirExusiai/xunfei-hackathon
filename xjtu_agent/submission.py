"""用学校可见的学生作业表单提交文件，认证状态只保留在临时浏览器上下文。"""
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from .actions import file_info
from .core import CampusError, invalid


def submit_files(session, args, url, title):
    files = [Path(p).resolve() for p in args.file]
    if any(not p.is_file() for p in files):
        raise invalid("所选作业文件不存在或不是常规文件。")
    if not hasattr(args, "file_info"):
        return _submit(session, files, url, title)
    # Keep the exact bytes reviewed by the user stable while the page is loading.
    with TemporaryDirectory(prefix="xjtu-submission-") as directory:
        copies = []
        for i, source in enumerate(files):
            copy = Path(directory) / str(i) / source.name
            copy.parent.mkdir()
            shutil.copyfile(source, copy)
            copies.append(copy)
        if [file_info(p) for p in copies] != args.file_info:
            raise CampusError("PREVIEW_CHANGED", "待交文件内容已变化，请重新预览。", 3)
        return _submit(session, copies, url, title)


def _submit(session, files, url, title):
    try:
        from playwright.sync_api import sync_playwright, Error
    except ImportError:
        raise CampusError("DEPENDENCY_MISSING", '网页交作业需要安装 .[browser] 并执行 python -m playwright install chromium。', 6) from None
    host = urlsplit(url).hostname
    cookies = []
    for cookie in session.cookies:
        domain = cookie.domain.lstrip(".")
        if cookie.is_expired() or not (host == domain or host.endswith("." + domain)):
            continue
        cookies.append(dict(name=cookie.name, value=cookie.value, domain=host, path=cookie.path or "/",
                            secure=cookie.secure, httpOnly=cookie.has_nonstandard_attr("HttpOnly")))
    writing = False
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=False)
            ctx = browser.new_context(user_agent=session.headers["User-Agent"])
            ctx.add_cookies(cookies)
            page = ctx.new_page()
            page.set_default_timeout(20000)
            page.goto(url, wait_until="domcontentloaded")
            page.get_by_text(title, exact=True).first.wait_for()
            if page.url.rstrip("/") != url.rstrip("/"):
                raise CampusError("INTERACTION_REQUIRED", "浏览器未进入目标活动，请用 --open 在学校页面办理。", 3)
            trigger = page.get_by_text(re.compile(r"^(提交作业|去交作业|交付作业)$")).filter(visible=True)
            if trigger.count() != 1:
                raise CampusError("INTERACTION_REQUIRED", "未找到唯一的交作业入口，请用 --open 完成交付。", 3)
            trigger.click()
            dialog = page.locator('[role="dialog"]:visible, .modal-dialog:visible').filter(
                has=page.locator('input[type="file"]')).last
            dialog.wait_for()
            files_input = dialog.locator('input[type="file"]')
            if files_input.count() != 1:
                raise CampusError("INTERACTION_REQUIRED", "无法识别唯一的附件上传控件，请用 --open 在学校页面办理。", 3)
            writing = True
            files_input.set_input_files([str(p) for p in files])
            for file in files:
                dialog.get_by_text(file.name, exact=True).first.wait_for()
            save = dialog.get_by_role("button", name=re.compile(r"^(保存|提交作业|提交|确定)$"))
            if save.count() != 1 or page.url.rstrip("/") != url.rstrip("/"):
                raise CampusError("INTERACTION_REQUIRED", "无法识别唯一的提交按钮，请用 --open 完成交付。", 3)
            save.click()
            dialog.wait_for(state="hidden")
            browser.close()
    except CampusError:
        if writing:
            raise CampusError("ACTION_UNVERIFIED", "已选择文件，页面未确认交付，请先核对提交记录。", 4) from None
        raise
    except Error:
        if writing:
            raise CampusError("ACTION_UNVERIFIED", "页面未确认交付，请先查看学校的提交记录。", 4) from None
        raise CampusError("BROWSER_ERROR", "无法完成网页步骤，请检查 Chromium 安装或用 --open 在官方页面办理。", 4) from None
