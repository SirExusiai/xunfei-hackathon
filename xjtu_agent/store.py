"""按本地别名隔离会话，使用版本号保护并发查询和切换操作。"""
import json
import os
from contextlib import closing
from pathlib import Path
import sqlite3
import uuid

from .core import CampusError


def directory():
    if custom := os.environ.get("XJTU_STATE_DIR"):
        return Path(custom)
    if os.name == "nt":
        return Path(os.environ["LOCALAPPDATA"]) / "XJTUAgent"
    return Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "xjtu-agent"


def database():
    root = directory()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name != "nt" and root.stat().st_mode & 0o077:
        raise CampusError("STATE_ERROR", "会话专用目录需要仅当前用户可访问（0700）。", 6)
    path = root / "session.sqlite3"
    if os.name != "nt":
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        path.chmod(0o600)
    conn = sqlite3.connect(path, timeout=5)
    conn.execute("PRAGMA secure_delete=ON")
    if conn.execute("PRAGMA user_version").fetchone()[0] == 0:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("CREATE TABLE IF NOT EXISTS profiles (name TEXT PRIMARY KEY, version TEXT UNIQUE, role TEXT, payload BLOB, active INTEGER NOT NULL)")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS single_active ON profiles(active) WHERE active=1")
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='session'").fetchone():
                conn.execute("INSERT INTO profiles SELECT 'default',version,role,payload,1 FROM session")
                conn.execute("DROP TABLE session")
            conn.execute("PRAGMA user_version=2")
    return conn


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


def read(*, metadata=False, profile=None):
    if not (directory() / "session.sqlite3").exists():
        return None
    columns = "version,role" if metadata else "version,role,payload"
    with closing(database()) as conn:
        if profile is None:
            row = conn.execute(f"SELECT {columns} FROM profiles WHERE active=1").fetchone()
        else:
            row = conn.execute(f"SELECT {columns} FROM profiles WHERE name=?", (profile,)).fetchone()
    if not row or metadata:
        return row
    try:
        return row[0], row[1], unprotect(row[2])
    except ImportError:
        raise
    except Exception:
        raise CampusError("STATE_ERROR", "无法读取会话，请使用当前系统账户重新登录。", 6) from None


def save(role, data, previous=None, profile="default"):
    blob = protect(data)
    version = uuid.uuid4().hex
    with closing(database()) as conn, conn:
        if previous is None:
            conn.execute("UPDATE profiles SET active=0 WHERE active=1")
            conn.execute("INSERT OR REPLACE INTO profiles VALUES (?,?,?,?,1)", (profile, version, role, blob))
        else:
            conn.execute("UPDATE profiles SET version=?,payload=? WHERE version=?", (version, blob, previous))


def accounts():
    if not (directory() / "session.sqlite3").exists():
        return []
    with closing(database()) as conn:
        return [dict(profile=name, role=role, active=bool(active)) for name, role, active in
                conn.execute("SELECT name,role,active FROM profiles ORDER BY name")]


def use(name):
    with closing(database()) as conn, conn:
        conn.execute("UPDATE profiles SET active=0 WHERE active=1")
        if not conn.execute("UPDATE profiles SET active=1 WHERE name=?", (name,)).rowcount:
            raise CampusError("PROFILE_NOT_FOUND", "没有该别名的登录会话。", 3)
    return dict(profile=name, active=True)


def logout(profile=None):
    if (directory() / "session.sqlite3").exists():
        with closing(database()) as conn, conn:
            if profile is None:
                conn.execute("DELETE FROM profiles WHERE active=1")
            else:
                conn.execute("DELETE FROM profiles WHERE name=?", (profile,))
