"""按本地别名及网络隔离会话。每个别名保留一项默认网络，按版本保护并发写回。"""

import json
import os
from contextlib import closing, contextmanager
import time
from pathlib import Path
import sqlite3
import stat
import uuid

from .core import CampusError, invalid


class SessionRecordError(CampusError):
    """一条已选中的会话无法解密或网络不匹配，其他记录仍可独立读取。"""

    def __init__(self, message):
        super().__init__("STATE_ERROR", message, 6)


def directory():
    if custom := os.environ.get("XJTU_STATE_DIR"):
        return Path(custom)
    if os.name == "nt":
        return Path(os.environ["LOCALAPPDATA"]) / "XJTUAgent"
    return Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "xjtu-agent"


def _connect(filename, timeout=5):
    root = directory()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name != "nt" and root.stat().st_mode & 0o077:
        raise CampusError("STATE_ERROR", "会话专用目录需要仅当前用户可访问（0700）。", 6)
    path = root / filename
    if os.name != "nt":
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        path.chmod(0o600)
    return sqlite3.connect(path, timeout=timeout)


VERSION_INTERVAL = 7 * 86400


def version_check_due():
    """每个已有状态目录每七天提示一次。多进程共享时间戳，不读取认证库。"""
    try:
        # 不为公开查询创建状态目录。标记文件只保存时间戳，关闭即释放锁。
        path = directory() / ".xjtu-version-check"
        if path.is_symlink():
            return False

        def open_marker(name, flags):
            return os.open(name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0), 0o600)

        with open(path, "a+b", buffering=0, opener=open_marker) as mark:
            info = os.fstat(mark.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                return False
            if os.name != "nt" and info.st_uid != os.getuid():
                return False
            mark.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(mark.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(mark.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            stamp = mark.read(32)
            if stamp and (not stamp.isdigit() or len(stamp) == 32):
                return False
            now = int(time.time())
            if stamp and 0 <= now - int(stamp) < VERSION_INTERVAL:
                return False
            mark.truncate(0)
            mark.write(str(now).encode("ascii"))
            return True
    except OSError:
        # 权限不足、目录不存在或锁竞争不能影响已完成的校园查询。
        return False


def _process_alive(pid, expires):
    """Only fall back to the lease deadline if the OS cannot inspect the owner."""
    try:
        if os.name == "nt":
            # os.kill(pid, 0) terminates a process on Windows. Only request wait access.
            from _winapi import CloseHandle, OpenProcess, SYNCHRONIZE, WAIT_OBJECT_0, WaitForSingleObject

            try:
                handle = OpenProcess(SYNCHRONIZE, False, pid)
            except OSError as exc:
                if exc.winerror == 87:  # ERROR_INVALID_PARAMETER: PID no longer exists.
                    return False
                raise
            try:
                return WaitForSingleObject(handle, 0) != WAIT_OBJECT_0
            finally:
                CloseHandle(handle)
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return expires > time.time()


# Allow one QR scan (120 seconds) plus the final server round trips.
LOGIN_WAIT = 150


@contextmanager
def login_lock(profile, *, wait=0):
    owner = uuid.uuid4().hex
    deadline = time.monotonic() + wait
    while True:
        with closing(database()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT pid,expires FROM leases WHERE name=?", (profile,)).fetchone()
            if not row or not _process_alive(*row):
                db.execute(
                    "INSERT OR REPLACE INTO leases VALUES(?,?,?,?)", (profile, owner, os.getpid(), time.time() + 600)
                )
                break
        # Never sleep inside a transaction or wait for our own nested lock.
        remaining = deadline - time.monotonic()
        if remaining <= 0 or row[0] == os.getpid():
            raise CampusError("LOGIN_IN_PROGRESS", "该别名正在登录或退出，请稍后再试。", 3)
        time.sleep(min(0.1, remaining))
    try:
        yield owner
    finally:
        with closing(database()) as db, db:
            db.execute("DELETE FROM leases WHERE name=? AND owner=?", (profile, owner))


def database():
    conn = _connect("session.sqlite3")
    try:
        conn.execute("PRAGMA secure_delete=ON")
        conn.execute("PRAGMA foreign_keys=ON")
        if conn.execute("PRAGMA user_version").fetchone()[0] != 4:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                # 多个 CLI 同时首次启动时，持锁后再次检查版本。
                version = conn.execute("PRAGMA user_version").fetchone()[0]
                if version in (0, 2):
                    _migrate(conn)
                if version in (0, 2, 3):
                    if version == 3:
                        # v3 已按账号和网络分开存放会话。只检查结构，读取时再逐条解密和校验。
                        for table, required in (
                            ("profiles", {"name", "role", "active", "network"}),
                            ("sessions", {"name", "network", "version", "payload"}),
                        ):
                            columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
                            if not required <= columns:
                                raise CampusError("STATE_ERROR", "本地会话库结构不完整，未执行升级。", 6)
                    conn.execute(
                        "CREATE TABLE leases(name TEXT PRIMARY KEY, owner TEXT, pid INTEGER, expires REAL)"
                    )
                    conn.execute(
                        "CREATE TABLE providers(name TEXT PRIMARY KEY REFERENCES profiles(name) ON DELETE CASCADE, config BLOB)"
                    )
                    conn.execute(
                        "CREATE TABLE cache(name TEXT REFERENCES profiles(name) ON DELETE CASCADE, network TEXT, key TEXT, stamp REAL, value BLOB, PRIMARY KEY(name,network,key))"
                    )
                    conn.execute("PRAGMA user_version=4")
                elif version != 4:
                    raise CampusError("STATE_ERROR", "无法识别本地会话数据库版本。", 6)
        return conn
    except BaseException:
        conn.close()
        raise


def _migrate(conn):
    """在同一事务中升级旧版单账号/多账号数据库，保留原版本号及加密载荷。"""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "profiles" in tables:
        conn.execute("ALTER TABLE profiles RENAME TO old_profiles")
    conn.execute("""CREATE TABLE profiles (
        name TEXT PRIMARY KEY, role TEXT NOT NULL, active INTEGER NOT NULL,
        network TEXT NOT NULL CHECK(network IN ('direct','webvpn')))""")
    conn.execute("""CREATE TABLE sessions (
        name TEXT NOT NULL REFERENCES profiles(name) ON DELETE CASCADE,
        network TEXT NOT NULL CHECK(network IN ('direct','webvpn')),
        version TEXT UNIQUE NOT NULL, payload BLOB NOT NULL, PRIMARY KEY(name,network))""")
    if "profiles" in tables or "session" in tables:
        query = (
            "SELECT name,role,active,version,payload FROM old_profiles"
            if "profiles" in tables
            else "SELECT 'default',role,1,version,payload FROM session"
        )
        for name, role, active, version, blob in conn.execute(query):
            network = _decode(blob).get("network", "direct")
            conn.execute("INSERT INTO profiles VALUES (?,?,?,?)", (name, role, active, network))
            conn.execute("INSERT INTO sessions VALUES (?,?,?,?)", (name, network, version, blob))
        conn.execute("DROP TABLE old_profiles" if "profiles" in tables else "DROP TABLE session")
    conn.execute("CREATE UNIQUE INDEX single_active ON profiles(active) WHERE active=1")
    conn.execute("PRAGMA user_version=3")


def protect(data):
    blob = json.dumps(data, ensure_ascii=True).encode()
    if os.name == "nt":
        import win32crypt

        return win32crypt.CryptProtectData(blob, "XJTU Agent CLI", None, None, None, 1)
    return blob


def unprotect(blob):
    if os.name == "nt":
        import win32crypt

        _, blob = win32crypt.CryptUnprotectData(blob, None, None, None, 1)
    return json.loads(blob)


def _decode(blob, *, network=None):
    try:
        data = unprotect(blob)
        if not isinstance(data, dict) or data.get("network", "direct") not in ("direct", "webvpn"):
            raise ValueError
    except ImportError:
        raise
    except Exception:
        raise SessionRecordError("无法读取会话，请使用当前系统账户重新登录。") from None
    if network is not None and data.get("network", "direct") != network:
        label = "WebVPN" if network == "webvpn" else "直连"
        raise SessionRecordError(f"本地{label}会话的网络标记不匹配，已停止使用该记录。请核对账号和网络。")
    return data


def read(*, metadata=False, profile=None, network=None):
    return selected_session(profile, network, metadata=metadata)[1]


def selected_session(profile, network, *, metadata=False):
    """用一次查询确定具体别名和会话，避免切换账号后读取另一人的数据。"""
    if not (directory() / "session.sqlite3").exists():
        return profile, None
    columns = "s.version,p.role" if metadata else "s.version,p.role,s.payload,s.network"
    with closing(database()) as conn:
        row = conn.execute(
            f"""SELECT p.name,{columns} FROM profiles p LEFT JOIN sessions s
                ON s.name=p.name AND s.network=COALESCE(?,p.network)
                WHERE p.name=? OR (? IS NULL AND p.active=1)""",
            (network, profile, profile),
        ).fetchone()
    if not row:
        return profile, None
    if row[1] is None:
        return row[0], None
    if metadata:
        return row[0], row[1:3]
    return row[0], (row[1], row[2], _decode(row[3], network=row[4]))


def wait_for_login(profile):
    """Wait only when a process is already preparing the first local session."""
    if not (directory() / "session.sqlite3").exists():
        return False
    with closing(database()) as conn:
        pending = conn.execute("SELECT 1 FROM leases WHERE name=?", (profile,)).fetchone()
    if pending:
        with login_lock(profile, wait=LOGIN_WAIT):
            return True
    return False


def save(role, data, previous=None, profile="default", *, owner=None, provider=None, activate=True):
    # Keep the first version across renewals without altering legacy payloads on read.
    if previous and "generation" not in data:
        data = dict(data, generation=previous)
    blob = protect(data)
    network = data.get("network", "direct")
    version = uuid.uuid4().hex
    with closing(database()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if (
            owner
            and not conn.execute("SELECT 1 FROM leases WHERE name=? AND owner=?", (profile, owner)).fetchone()
        ):
            raise CampusError("SESSION_CHANGED", "登录锁已过期，请重新核验。", 3)
        if previous and not owner:
            # A regular reader must not invalidate an in-flight login's version.
            lease = conn.execute(
                "SELECT pid,expires FROM leases JOIN sessions USING(name) WHERE version=?", (previous,)
            ).fetchone()
            if lease and _process_alive(*lease):
                return False
        if previous is None:
            # Login during a read must not replace the user's default account or network.
            activate = activate or not conn.execute("SELECT 1 FROM profiles WHERE active=1").fetchone()
            if activate:
                conn.execute("UPDATE profiles SET active=0 WHERE active=1")
            if not conn.execute(
                """INSERT INTO profiles VALUES (?,?,?,?)
                    ON CONFLICT(name) DO UPDATE SET
                      active=CASE WHEN excluded.active THEN 1 ELSE profiles.active END,
                      network=CASE WHEN excluded.active THEN excluded.network ELSE profiles.network END
                    WHERE profiles.role=excluded.role""",
                (profile, role, int(activate), network),
            ).rowcount:
                raise invalid("该别名已绑定其他身份，请为新身份使用不同别名。")
            conn.execute("INSERT OR REPLACE INTO sessions VALUES (?,?,?,?)", (profile, network, version, blob))
        else:
            return bool(
                conn.execute(
                    "UPDATE sessions SET version=?,payload=? WHERE version=? AND network=?",
                    (version, blob, previous, network),
                ).rowcount
            )
        conn.execute("DELETE FROM cache WHERE name=? AND network=?", (profile, network))
        if provider:
            conn.execute("INSERT OR REPLACE INTO providers VALUES (?,?)", (profile, protect(provider)))
        return True


def accounts():
    if not (directory() / "session.sqlite3").exists():
        return []
    with closing(database()) as conn:
        return [
            dict(
                profile=name,
                role=role,
                active=bool(active),
                network=network,
                networks=sorted(networks.split(",")),
            )
            for name, role, active, network, networks in conn.execute("""SELECT p.name,p.role,p.active,p.network,group_concat(s.network)
                    FROM profiles p JOIN sessions s ON p.name=s.name GROUP BY p.name ORDER BY p.name""")
        ]


def account(profile=None):
    return next((a for a in accounts() if (a["active"] if profile is None else a["profile"] == profile)), None)


def use(name, network=None):
    if not (directory() / "session.sqlite3").exists():
        raise CampusError("PROFILE_NOT_FOUND", "没有该别名或指定网络的登录会话。", 3)
    with closing(database()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """SELECT s.network,s.payload FROM profiles p JOIN sessions s ON p.name=s.name
               WHERE p.name=? AND s.network=COALESCE(?,p.network)""",
            (name, network),
        ).fetchone()
        if not row:
            raise CampusError("PROFILE_NOT_FOUND", "没有该别名或指定网络的登录会话。", 3)
        selected, payload = row
        _decode(payload, network=selected)
        conn.execute("UPDATE profiles SET active=0 WHERE active=1")
        conn.execute("UPDATE profiles SET active=1,network=? WHERE name=?", (selected, name))
    return dict(profile=name, active=True, network=selected)


def provider(profile):
    with closing(database()) as db:
        row = db.execute("SELECT config FROM providers WHERE name=?", (profile,)).fetchone()
        return unprotect(row[0]) if row else None


def pause(profile):
    config = provider(profile)
    if config:
        with closing(database()) as db, db:
            db.execute(
                "UPDATE providers SET config=? WHERE name=?", (protect(dict(config, paused=True)), profile)
            )


def forget(profile):
    from .credentials import remove

    config = provider(profile)
    try:
        remove(config)
    except CampusError:
        pause(profile)
        raise
    with closing(database()) as db, db:
        db.execute("DELETE FROM providers WHERE name=?", (profile,))


def cached(profile, network, version, key, ttl, loader, args):
    if not getattr(args, "refresh", False):
        with closing(database()) as db:
            row = db.execute(
                """SELECT c.stamp,c.value FROM cache c JOIN sessions s USING(name,network)
                                WHERE c.name=? AND c.network=? AND c.key=? AND s.version=?""",
                (profile, network, key, version),
            ).fetchone()
        if row and 0 <= time.time() - row[0] < ttl:
            args.cache_only = getattr(args, "cache_only", True)
            args.cache_age = max(getattr(args, "cache_age", 0), int(time.time() - row[0]))
            return unprotect(row[1])
    args.cache_only = False
    result = loader()
    with closing(database()) as db, db:
        db.execute(
            """INSERT OR REPLACE INTO cache SELECT name,network,?,?,? FROM sessions
                      WHERE name=? AND network=? AND version=?""",
            (key, time.time(), protect(result), profile, network, version),
        )
    return result


def logout(profile=None, network=None, service=None):
    if profile is None:
        profile = (account() or {}).get("profile")
    if profile is None or not (directory() / "session.sqlite3").exists():
        return
    with login_lock(profile) as owner:
        if service:
            from .session_state import drop

            saved = read(profile=profile, network=network)
            if saved:
                version, role, data = saved
                if not save(role, drop(data, service), previous=version, profile=profile, owner=owner):
                    raise CampusError("SESSION_CHANGED", "会话已变更，请重新核验。", 3)
                with closing(database()) as db, db:
                    db.execute(
                        "DELETE FROM cache WHERE name=? AND network=?", (profile, data.get("network", "direct"))
                    )
            return
        if network is None or (account(profile) or {}).get("networks") == [network]:
            try:
                forget(profile)
            except CampusError:
                _delete(profile, network)
                raise CampusError(
                    "KEYRING_UNAVAILABLE", "本地会话已退出，系统钥匙串中的 xjtu-agent-cli 凭据未能删除。", 6
                ) from None
        _delete(profile, network)


def _delete(profile, network):
    with closing(database()) as conn, conn:
        conn.execute("DELETE FROM cache WHERE name=? AND (? IS NULL OR network=?)", (profile, network, network))
        if network is not None:
            conn.execute("DELETE FROM sessions WHERE name=? AND network=?", (profile, network))
            remaining = conn.execute("SELECT network FROM sessions WHERE name=?", (profile,)).fetchone()
            if remaining:
                conn.execute("UPDATE profiles SET network=? WHERE name=?", (remaining[0], profile))
                return
        conn.execute("DELETE FROM profiles WHERE name=?", (profile,))


def touch(version, site, stamp):
    """Read-only checks must not invalidate other readers' session versions."""
    with closing(database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT payload,network FROM sessions WHERE version=?", (version,)).fetchone()
        if row:
            data = _decode(row[0], network=row[1])
            data.setdefault("checked", {})[site] = stamp
            db.execute("UPDATE sessions SET payload=? WHERE version=?", (protect(data), version))


def clear_learning(profile, network):
    """Keep pending evaluation confirmations intact."""
    with closing(database()) as db, db:
        return db.execute(
            """DELETE FROM cache WHERE name=? AND (? IS NULL OR network=?)
               AND (key IN ('courses', 'courses:v2', 'courses:v3') OR key LIKE 'tasks:%')""",
            (profile, network, network),
        ).rowcount


PREVIEW_TTL = 600


def preview_guard(profile, network, identity, detail, data, submit, *, operation="evaluate",
                  preview_id=None, mock=False, version=None):
    """Bind a single-use confirmation to a snapshot, without storing its contents."""
    from hashlib import sha256

    key = "preview:" + operation
    if operation == "evaluate":
        key += ":" + sha256(str(data["id"]).encode()).hexdigest()
    raw = json.dumps([profile, network, identity, operation, detail, data], sort_keys=True).encode()
    digest = sha256(raw).hexdigest()
    nonce = uuid.uuid4().hex if not submit else preview_id

    changed = False

    def check(record):
        nonlocal changed
        if not submit:
            return [time.time(), nonce, digest]
        # Backward-compatible, explicitly confirmed single command. Never downgrade
        # an outstanding preview, an ID-bearing confirmation or a questionnaire.
        if not record and preview_id is None and operation not in {"evaluate", "homework_submit"}:
            return None
        implicit = operation == "evaluate" and preview_id is None
        if not record or (not implicit and record[1] != preview_id):
            raise CampusError("PREVIEW_CHANGED", "请用当前预览编号确认，缺少有效预览时请重新预览。", 3)
        # A matching ID is consumed even when the target changed. Raise only
        # after committing the deletion so a stale answer cannot be replayed.
        changed = not 0 <= time.time() - record[0] <= PREVIEW_TTL or record[2] != digest
        return None

    if mock:
        from .demo_actions import state
        state(key + ":" + network, None, update=check, profile=profile)
    else:
        with closing(database()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if version and not db.execute(
                "SELECT 1 FROM sessions WHERE name=? AND network=? AND version=?", (profile, network, version)
            ).fetchone():
                raise CampusError("SESSION_CHANGED", "会话已变更，请重新核对账号并预览。", 3)
            params = (profile, network, key)
            if not submit:
                db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?,?,?)",
                           (*params, time.time(), json.dumps([nonce, digest]).encode()))
            else:
                row = db.execute("SELECT stamp,value FROM cache WHERE name=? AND network=? AND key=?", params).fetchone()
                check([row[0], *json.loads(row[1])] if row else None)
                db.execute("DELETE FROM cache WHERE name=? AND network=? AND key=?", params)
    if changed:
        raise CampusError("PREVIEW_CHANGED", "预览已过期或内容变化，请重新预览并由本人确认。", 3)
    return nonce
