"""Local LMS download progress. Only the final result goes to stdout."""

from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import threading
import time
import uuid

from . import store
from .core import CampusError


DATABASE = "transfers.sqlite3"
HEARTBEAT = 5
STALE = 20
STAGES = {
    "preparing": "正在准备下载", "scanning": "正在核对课程资料",
    "checking": "正在校验已下载文件", "connecting": "正在连接文件服务器",
    "downloading": "正在下载", "retrying": "传输中断，准备重试当前文件",
    "packing": "正在写入 ZIP", "finalizing": "正在保存文件",
}


def _key(output):
    path = Path(output)
    canonical = os.path.normcase(str(path.parent.resolve() / path.name))
    return hashlib.sha256(os.fsencode(canonical)).hexdigest()


def _active(pid, stamp):
    return bool(pid and store._process_alive(pid, stamp + 120))


def _amount(count):
    for unit in ("B", "KiB", "MiB"):
        if count < 1024:
            return f"{count:g} B" if unit == "B" else f"{count:.2f} {unit}"
        count /= 1024
    return f"{count:.2f} GiB"


def describe(data):
    state = data["state"]
    if state == "unknown":
        return "没有本次下载的进度记录，不能据此判断是否下载成功。"
    if state == "missing":
        return "曾完成下载，但原目标文件已不在该位置。"
    if state == "unresponsive":
        return "下载进程仍在，但进度更新已中断，请检查原任务，不要重复启动。"
    if state == "interrupted":
        return "原下载进程已经退出，未收到完成确认。"
    parts = [STAGES[data["stage"]]]
    if data["stage"] == "scanning":
        parts.append(f"已检查 {data['activities_checked']} 项活动")
    if data["files_total"] is not None:
        parts.append(f"已完成 {data['files_done']}/{data['files_total']} 个文件")
    if data["bytes_done"] or data["bytes_total"] is not None:
        amount = _amount(data["bytes_done"])
        if data["bytes_total"] is not None:
            amount += " / " + _amount(data["bytes_total"])
        parts.append(amount)
    if state == "waiting":
        parts.append(f"已 {data['idle_seconds']} 秒无新进度")
    elif state == "running" and data["stage"] == "downloading":
        parts.append(_amount(data["speed_bps"]) + "/s")
    if state in {"failed", "cancelled", "completed"}:
        parts[0] = {"failed": "下载失败", "cancelled": "下载已取消", "completed": "下载已完成"}[state]
    return "，".join(parts)


def status(output):
    """Do not load the account database, probe a URL, or trust an existing ZIP as a receipt."""
    if not (store.directory() / DATABASE).is_file():
        return {"state": "unknown"}
    with closing(store._connect(DATABASE)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='downloads'").fetchone():
            return {"state": "unknown"}
        row = db.execute("SELECT pid, stamp, counters FROM downloads WHERE target=?", (_key(output),)).fetchone()
    if not row:
        return {"state": "unknown"}
    pid, stamp, counters = row
    data = json.loads(counters)
    age = max(0, int(time.time() - stamp))
    if pid:
        if not _active(pid, stamp):
            data["state"] = "interrupted"
        elif age >= STALE:
            data["state"] = "unresponsive"
    elif data["state"] == "completed" and not Path(output).is_file():
        data["state"] = "missing"
    data["updated_seconds_ago"] = age
    return data


class Transfer:
    def __init__(self, args):
        self.target = _key(args.output) if not getattr(args, "dry_run", False) else None
        self.owner = uuid.uuid4().hex
        self.read_timeout = args.read_timeout
        self.started = self.changed = self.file_started = time.monotonic()
        self.lock = threading.Lock()
        self.data = dict(stage="preparing", files_done=0, files_total=None, activities_checked=0,
                         bytes_done=0, bytes_total=None, current_bytes=0, retries=0)
        self.saved = 0

    def update(self, stage, **fields):
        with self.lock:
            self.data.update(stage=stage, **fields)
            self.changed = time.monotonic()

    def begin_file(self, size):
        with self.lock:
            if self.data["files_total"] is None:
                self.data.update(files_total=1, bytes_total=size)
            self.data.update(stage="connecting", current_bytes=0, bytes_done=self.saved)
            self.file_started = self.changed = time.monotonic()

    def start_scan(self):
        # A renewed CAS session can restart the same plan.
        with self.lock:
            self.saved = 0
            self.data.update(stage="scanning", files_done=0, files_total=None, bytes_done=0,
                             bytes_total=None, current_bytes=0, activities_checked=0)
            self.changed = time.monotonic()

    def received(self, count):
        with self.lock:
            self.data["stage"] = "downloading"
            self.data["current_bytes"] += count
            self.data["bytes_done"] = self.saved + self.data["current_bytes"]
            self.changed = time.monotonic()

    def complete_file(self, size):
        with self.lock:
            self.saved += size
            self.data.update(files_done=self.data["files_done"] + 1, bytes_done=self.saved, current_bytes=0)
            self.changed = time.monotonic()

    def snapshot(self, state=None):
        with self.lock:
            now = time.monotonic()
            idle = int(now - self.changed)
            speed = int(self.data["current_bytes"] / max(0.1, now - self.file_started))
            return dict(self.data, state=state or ("waiting" if idle >= 10 else "running"),
                        elapsed_seconds=int(now - self.started), idle_seconds=idle,
                        speed_bps=speed if self.data["stage"] == "downloading" and idle < 10 else 0)

    def claim(self):
        if self.target is None:
            return
        with closing(store._connect(DATABASE)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS downloads(
                target TEXT PRIMARY KEY, owner TEXT, pid INTEGER, stamp REAL, counters TEXT)""")
            row = db.execute("SELECT pid, stamp FROM downloads WHERE target=?", (self.target,)).fetchone()
            if row and _active(*row):
                raise CampusError("DOWNLOAD_IN_PROGRESS", "同一目标正在下载，请用 lms progress --output 原路径 查看进度。", 6)
            for key, pid, stamp in db.execute("SELECT target,pid,stamp FROM downloads WHERE stamp<?",
                                              (time.time() - 86400,)).fetchall():
                if not _active(pid, stamp):
                    db.execute("DELETE FROM downloads WHERE target=?", (key,))
            db.execute("INSERT OR REPLACE INTO downloads VALUES (?,?,?,?,?)",
                       (self.target, self.owner, os.getpid(), time.time(), json.dumps(self.snapshot())))

    def publish(self, data, *, final=False):
        if self.target is None:
            return
        try:
            with closing(store._connect(DATABASE, timeout=1)) as db, db:
                db.execute("""UPDATE downloads SET pid=?, stamp=?, counters=?
                              WHERE target=? AND owner=? AND pid<>0""",
                           (0 if final else os.getpid(), time.time(), json.dumps(data), self.target, self.owner))
        except (OSError, sqlite3.Error, CampusError):
            # A delayed heartbeat must never invalidate a file that was already published.
            pass

    def heartbeat(self, stop):
        while not stop.wait(HEARTBEAT):
            data = self.snapshot()
            self.publish(data)
            try:
                print(describe(data), file=sys.stderr, flush=True)
            except (OSError, ValueError):
                pass  # The agent may have detached its stderr pipe.


@contextmanager
def monitor(args):
    if args.output and not getattr(args, "dry_run", False):
        if os.path.lexists(args.output):
            raise CampusError("FILE_EXISTS", "目标文件已存在，请选择新的文件名。", 6)
        if not Path(args.output).parent.is_dir():
            raise CampusError("STATE_ERROR", "下载目标的上级目录不存在或无法访问。", 6)
    tracker = Transfer(args)
    tracker.claim()
    stop = threading.Event()
    worker = threading.Thread(target=tracker.heartbeat, args=(stop,), daemon=True)
    worker.start()
    state = "failed"
    failure = {}
    try:
        yield tracker
        state = "completed"
    except KeyboardInterrupt:
        state = "cancelled"
        raise
    except CampusError as exc:
        failure["error_code"] = exc.code
        if exc.guidance.get("reason") in {"CONNECT_TIMEOUT", "READ_TIMEOUT", "CONNECTION_INTERRUPTED", "METADATA_TIMEOUT"}:
            failure["reason"] = exc.guidance["reason"]
        if exc.exit_code == 130:
            state = "cancelled"
        if exc.code == "NETWORK_ERROR":
            exc.guidance.update(progress=tracker.snapshot("failed"), resume_enabled=bool(getattr(args, "resume", False)))
        raise
    finally:
        stop.set()
        worker.join(timeout=1.2)
        tracker.publish(dict(tracker.snapshot(state), **failure), final=True)


def download_file(session, url, path, size, limit, tracker):
    """Retry only idempotent file GETs. Never append an unverified partial response."""
    import requests
    from urllib3.exceptions import HTTPError, ProtocolError, ReadTimeoutError
    from urllib3.response import HTTPResponse
    from .exports import save_file

    def read(response):
        # iter_content can wait for a full block even when the server is sending data.
        # read1 reports short reads as soon as they arrive on recent urllib3 versions.
        raw = getattr(response, "raw", None)
        if isinstance(raw, HTTPResponse) and hasattr(raw, "read1") and not response._content_consumed:
            try:
                while block := raw.read1(65536, decode_content=True):
                    yield block
            except (ProtocolError, ReadTimeoutError) as exc:
                raise requests.ConnectionError(exc) from None
            except HTTPError:
                raise requests.RequestException() from None
        else:
            yield from response.iter_content(8192)

    def chunks(response):
        for block in read(response):
            if block:
                yield block
                if tracker:
                    tracker.received(len(block))

    timeout = tracker.read_timeout if tracker else 60
    size = int(size) if str(size).isdecimal() else None
    for attempt in range(2):
        if tracker:
            tracker.begin_file(size)
        try:
            with session.get(url, stream=True, timeout=(8, timeout)) as response:
                response.raise_for_status()
                return save_file(path, chunks(response), expected_size=size, max_bytes=limit)
        except (requests.exceptions.SSLError, requests.exceptions.ProxyError):
            raise
        except (requests.Timeout, requests.ConnectionError, requests.exceptions.ChunkedEncodingError) as exc:
            if attempt:
                # requests wraps a streaming read timeout inside ConnectionError.
                if isinstance(exc, requests.ConnectTimeout):
                    reason, message = "CONNECT_TIMEOUT", "连接文件服务器超时。"
                elif isinstance(exc, requests.Timeout) or any(isinstance(a, ReadTimeoutError) for a in exc.args):
                    reason, message = "READ_TIMEOUT", f"连续 {timeout} 秒未收到文件数据。"
                else:
                    reason, message = "CONNECTION_INTERRUPTED", "文件传输中断。"
                error = CampusError("NETWORK_ERROR", message + "当前文件已重试一次，下载已停止。", 4)
                error.guidance.update(reason=reason, attempts=2)
                raise error from None
            if tracker:
                tracker.update("retrying", retries=tracker.data["retries"] + 1)
                tracker.publish(tracker.snapshot())
            time.sleep(1)
