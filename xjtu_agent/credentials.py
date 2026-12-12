"""Explicit, local credential providers. Never discover files from cwd."""

import hashlib
import os
from pathlib import Path
import re
import stat
import uuid

from .core import CampusError, invalid


def fingerprint(value):
    return hashlib.sha256(str(value).strip().encode()).hexdigest()


def read_file(path, fix=False):
    try:
        path = Path(path).expanduser().absolute()
        if path.is_symlink() or not path.is_file():
            raise OSError
        with os.fdopen(os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)), encoding="utf-8-sig") as f:
            info = os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 65536 or info.st_nlink != 1:
                raise OSError
            if os.name != "nt":
                if info.st_uid != os.getuid():
                    raise OSError
                if info.st_mode & 0o077:
                    if not fix:
                        raise CampusError("STATE_ERROR", "凭据文件须为 0600，请核对后加 --fix-permissions。", 6)
                    os.fchmod(f.fileno(), 0o600)
            values = {}
            for line in f:
                match = re.fullmatch(r"(?i)\s*(account|password)(?:\s*=\s*|\s+)(.+)", line.rstrip("\r\n"))
                if match:
                    key, value = match.groups()
                    if key.lower() in values:
                        raise invalid("凭据文件中存在重复项。")
                    values[key.lower()] = value
            return values["account"], values["password"]
    except (OSError, UnicodeError, KeyError):
        raise CampusError(
            "STATE_ERROR", "无法读取凭据文件，请检查所有者、权限、account 和 password。", 6
        ) from None


def vault(action, ref, *args):
    try:
        import keyring

        backend = keyring.get_keyring()
        if type(backend).__module__ not in {
            "keyring.backends.Windows",
            "keyring.backends.macOS",
            "keyring.backends.SecretService",
            "keyring.backends.kwallet",
        }:
            raise ValueError
        return getattr(backend, action + "_password")("xjtu-agent-cli", ref, *args)
    except Exception:
        raise CampusError(
            "KEYRING_UNAVAILABLE", "系统钥匙串不可用，请安装 .[remember] 并解锁，或显式使用 --env-file。", 6
        ) from None


def binding(pair, path):
    import json

    ref = str(Path(path).expanduser().absolute()) if path else uuid.uuid4().hex
    if not path:
        vault("set", ref, json.dumps(pair))
    return dict(kind="file" if path else "keyring", ref=ref, account=fingerprint(pair[0]))


def remove(config):
    if config and config["kind"] == "keyring":
        vault("delete", config["ref"])


def load(config):
    import json

    if config["kind"] == "file":
        pair = read_file(config["ref"])
    else:
        try:
            pair = json.loads(vault("get", config["ref"]) or "")
        except ValueError:
            raise CampusError("STATE_ERROR", "请重新绑定系统凭据。", 6) from None
    if fingerprint(pair[0]) != config["account"]:
        raise CampusError("ACCOUNT_MISMATCH", "凭据文件的账号已变更，请使用独立别名登录。", 3)
    return pair
