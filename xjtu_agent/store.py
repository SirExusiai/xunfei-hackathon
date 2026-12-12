"""按本地别名及网络隔离会话。每个别名保留一项默认网络，按版本保护并发写回。"""
import json
import os
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path
import sqlite3
import uuid

from .core import CampusError, invalid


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


@contextmanager
def login_lock(profile):
    """独立的 SQLite 写锁。无需在会话数据库上长时间持锁，进程退出时系统释放锁。"""
    digest = sha256(profile.encode("utf-8")).hexdigest()
    with closing(_connect(f"login-{digest}.sqlite3", timeout=0)) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise
            raise CampusError("LOGIN_IN_PROGRESS", "该别名正在登录或退出，请等待完成后再查询登录状态。", 3) from None
        yield


def database():
    conn = _connect("session.sqlite3")
    try:
        conn.execute("PRAGMA secure_delete=ON")
        conn.execute("PRAGMA foreign_keys=ON")
        if conn.execute("PRAGMA user_version").fetchone()[0] != 3:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                # 多个 CLI 同时首次启动时，持锁后再次检查版本。
                version = conn.execute("PRAGMA user_version").fetchone()[0]
                if version in (0, 2):
                    _migrate(conn)
                elif version != 3:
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
        query = ("SELECT name,role,active,version,payload FROM old_profiles" if "profiles" in tables
                 else "SELECT 'default',role,1,version,payload FROM session")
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


def _decode(blob):
    try:
        data = unprotect(blob)
        if not isinstance(data, dict) or data.get("network", "direct") not in ("direct", "webvpn"):
            raise ValueError
        return data
    except ImportError:
        raise
    except Exception:
        raise CampusError("STATE_ERROR", "无法读取会话，请使用当前系统账户重新登录。", 6) from None


def read(*, metadata=False, profile=None, network=None):
    if not (directory() / "session.sqlite3").exists():
        return None
    columns = "s.version,p.role" if metadata else "s.version,p.role,s.payload,s.network"
    with closing(database()) as conn:
        row = conn.execute(f"""SELECT {columns} FROM profiles p JOIN sessions s ON s.name=p.name
            WHERE (p.name=? OR (? IS NULL AND p.active=1)) AND s.network=COALESCE(?,p.network)""",
            (profile, profile, network)).fetchone()
    if not row or metadata:
        return row
    data = _decode(row[2])
    if data.get("network", "direct") != row[3]:
        raise CampusError("STATE_ERROR", "会话网络与存储记录不匹配，请核对本地账号。", 6)
    return row[0], row[1], data


def save(role, data, previous=None, profile="default"):
    blob = protect(data)
    network = data.get("network", "direct")
    version = uuid.uuid4().hex
    with closing(database()) as conn, conn:
        if previous is None:
            conn.execute("UPDATE profiles SET active=0 WHERE active=1")
            if not conn.execute("""INSERT INTO profiles VALUES (?,?,1,?)
                    ON CONFLICT(name) DO UPDATE SET active=1, network=excluded.network
                    WHERE profiles.role=excluded.role""", (profile, role, network)).rowcount:
                raise invalid("该别名已绑定其他身份，请为新身份使用不同别名。")
            conn.execute("INSERT OR REPLACE INTO sessions VALUES (?,?,?,?)", (profile, network, version, blob))
        else:
            conn.execute("UPDATE sessions SET version=?,payload=? WHERE version=? AND network=?",
                         (version, blob, previous, network))


def accounts():
    if not (directory() / "session.sqlite3").exists():
        return []
    with closing(database()) as conn:
        return [dict(profile=name, role=role, active=bool(active), network=network,
                     networks=sorted(networks.split(","))) for name, role, active, network, networks in
                conn.execute("""SELECT p.name,p.role,p.active,p.network,group_concat(s.network)
                    FROM profiles p JOIN sessions s ON p.name=s.name GROUP BY p.name ORDER BY p.name""")]


def account(profile=None):
    return next((a for a in accounts() if (a["active"] if profile is None else a["profile"] == profile)), None)


def use(name, network=None):
    with closing(database()) as conn, conn:
        conn.execute("UPDATE profiles SET active=0 WHERE active=1")
        if not conn.execute("""UPDATE profiles SET active=1,network=COALESCE(?,network)
                WHERE name=? AND (? IS NULL OR EXISTS(SELECT 1 FROM sessions WHERE name=? AND network=?))""",
                (network, name, network, name, network)).rowcount:
            raise CampusError("PROFILE_NOT_FOUND", "没有该别名或指定网络的登录会话。", 3)
        selected = conn.execute("SELECT network FROM profiles WHERE name=?", (name,)).fetchone()[0]
    return dict(profile=name, active=True, network=selected)


def logout(profile=None, network=None):
    if profile is None:
        profile = (account() or {}).get("profile")
    if profile is None or not (directory() / "session.sqlite3").exists():
        return
    with login_lock(profile), closing(database()) as conn, conn:
        if network is not None:
            conn.execute("DELETE FROM sessions WHERE name=? AND network=?", (profile, network))
            remaining = conn.execute("SELECT network FROM sessions WHERE name=?", (profile,)).fetchone()
            if remaining:
                conn.execute("UPDATE profiles SET network=? WHERE name=?", (remaining[0], profile))
                return
        conn.execute("DELETE FROM profiles WHERE name=?", (profile,))
