"""用学校可见的学生作业表单提交文件，认证状态只保留在临时浏览器上下文。"""
from pathlib import Path
import re
import shutil
import sys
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


def _playwright():
    try:
        from playwright.sync_api import sync_playwright, Error
    except ImportError:
        raise CampusError("DEPENDENCY_MISSING", '请使用带浏览器驱动的发行包，或为 Python 版安装 .[browser]。', 6) from None
    return sync_playwright, Error


def _launch(pw, *, headless=False):
    """Only try alternatives before opening a page or passing any cookies."""
    from playwright.sync_api import Error

    channels = ["msedge", "chrome"] if sys.platform == "win32" else ["chrome", "msedge"]
    options = [(channel, dict(channel=channel)) for channel in channels]
    if sys.platform == "linux":
        for path in ("/usr/bin/chromium", "/usr/bin/chromium-browser"):
            if Path(path).is_file():
                options.append(("chromium", dict(executable_path=path)))
    options.append(("chromium", {}))
    for name, config in options:
        try:
            return name, pw.chromium.launch(headless=headless, timeout=15000, **config)
        except Error:
            continue
    raise CampusError("BROWSER_ERROR", "无法启动浏览器。请安装 Edge、Chrome 或 Chromium，也可用 --open 手动交付。", 4)


def check_browser():
    """用离线表单走与真实提交相同的选文件、保存和关闭对话框流程。"""
    sync_playwright, Error = _playwright()
    try:
        with TemporaryDirectory(prefix="xjtu-browser-check-") as directory, sync_playwright() as pw:
            name, browser = _launch(pw, headless=True)
            ctx = browser.new_context(offline=True, service_workers="block")
            page = ctx.new_page()
            page.set_default_timeout(5000)
            page.set_content("""<button onclick="document.querySelector('dialog').showModal()">提交作业</button>
                <dialog role="dialog"><input type="file"
                onchange="document.querySelector('span').textContent=this.files[0].name"><span></span>
                <button onclick="document.body.dataset.done='saved';document.querySelector('dialog').close()">保存</button>
                </dialog>""")
            fixture = Path(directory) / "示例.txt"
            fixture.write_text("offline fixture", encoding="utf-8")
            _fill_form(page, "about:blank", [fixture])
            if page.locator("body").get_attribute("data-done") != "saved":
                raise CampusError("BROWSER_ERROR", "离线文件提交检查未通过。", 4)
            browser.close()
            return dict(browser=name, offline=True, file_upload=True)
    except (Error, OSError, CampusError) as exc:
        if isinstance(exc, CampusError) and exc.code == "BROWSER_ERROR":
            raise
        raise CampusError("BROWSER_ERROR", "浏览器未通过离线表单检查。请检查安装或用 --open 手动交付。", 4) from None


def _fill_form(page, url, files):
    from playwright.sync_api import Error

    trigger = page.get_by_text(re.compile(r"^(提交作业|去交作业|交付作业)$")).filter(visible=True)
    if trigger.count() != 1:
        raise CampusError("INTERACTION_REQUIRED", "未找到唯一的交作业入口，请用 --open 完成交付。", 3)
    trigger.click()
    dialog = page.locator('[role="dialog"]:visible, .modal-dialog:visible').filter(
        has=page.locator('input[type="file"]'))
    dialog.first.wait_for()
    files_input = dialog.locator('input[type="file"]')
    if dialog.count() != 1 or files_input.count() != 1 or page.url.rstrip("/") != url.rstrip("/"):
        raise CampusError("INTERACTION_REQUIRED", "页面发生变化或附件控件不唯一，请用 --open 完成交付。", 3)
    try:
        files_input.set_input_files([str(p) for p in files])
        for file in files:
            dialog.get_by_text(file.name, exact=True).first.wait_for()
        save = dialog.get_by_role("button", name=re.compile(r"^(保存|提交作业|提交|确定)$"))
        if save.count() != 1 or page.url.rstrip("/") != url.rstrip("/"):
            raise CampusError("ACTION_UNVERIFIED", "已选择文件，页面状态发生变化，请先核对提交记录。", 4)
        save.click()
        dialog.wait_for(state="hidden")
    except Error:
        raise CampusError("ACTION_UNVERIFIED", "页面未确认交付，请先查看学校的提交记录。", 4) from None


def _submit(session, files, url, title):
    sync_playwright, Error = _playwright()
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
            _, browser = _launch(pw)
            ctx = browser.new_context(user_agent=session.headers["User-Agent"])
            ctx.add_cookies(cookies)
            page = ctx.new_page()
            page.set_default_timeout(20000)
            page.goto(url, wait_until="domcontentloaded")
            page.get_by_text(title, exact=True).first.wait_for()
            if page.url.rstrip("/") != url.rstrip("/"):
                raise CampusError("INTERACTION_REQUIRED", "浏览器未进入目标活动，请用 --open 在学校页面办理。", 3)
            _fill_form(page, url, files)
            writing = True
            browser.close()
    except Error:
        if writing:
            raise CampusError("ACTION_UNVERIFIED", "页面未确认交付，请先查看学校的提交记录。", 4) from None
        raise CampusError("BROWSER_ERROR", "无法完成网页步骤，请检查 Chromium 安装或用 --open 在官方页面办理。", 4) from None
