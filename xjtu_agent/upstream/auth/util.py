# Adapted from XJTUToolBox, 2026-12-11. See THIRD_PARTY.md (GPL-3.0).
# 2026-12-13: defer loading browser data until a session needs a new user agent.
from functools import lru_cache
import hashlib
import platform
import time
import uuid

import requests


def get_timestamp() -> int:
    return int(round(time.time() * 1000))


@lru_cache(maxsize=3)
def _user_agents(os_name=None):
    from fake_useragent import UserAgent

    if not os_name:
        return UserAgent(platforms=['desktop'])
    return UserAgent(os=[os_name], browsers=['Chrome', 'Firefox', 'Edge'])


def get_session(fit_system=False) -> requests.Session:
    """
    获得一个修改了 UA 的 requests.Session 对象

    "使用 requests 自带的 UA 发起请求可能导致连接拒绝、连接中断、HTTP 502、抑郁、头疼、甚至死亡"
    :param fit_system: 是否根据当前操作系统生成一个该系统上浏览器的 UA。如果是，只会生成当前操作系统上浏览器的 UA；如果否，则会从所有桌面浏览器中随机选择一个。
    这样做的好处是可以让同一设备上生成的 UA 较为固定
    :return: requests.Session
    """
    session = requests.Session()
    if fit_system:
        ua_data = generate_user_agent()
    else:
        ua_data = _user_agents().random
    session.headers.update({"User-Agent": ua_data})
    return session


class ServerError(Exception):
    """
    西安交大服务器的接口返回了相关错误。
    如果服务器直接拒绝连接或者连接超时，会发生 requests 中的 HTTPError。
    此错误用于表示网络通信成功完成，但是西交服务器在业务中返回了错误码的错误。
    """
    def __init__(self, code: int, message: str):
        self.code = code
        self.message = message

    def __str__(self):
        return f"ServerError: {self.code} {self.message}"

    @classmethod
    def from_json(cls, json_data):
        """
        从 JSON 对象中初始化错误信息。此方法为了便捷提供。
        :param json_data: 必须是一个字典，且包含 code 和 message 两个键。
        code 键的值表示错误码，message 键的值表示错误信息。
        :return:
        """
        return cls(json_data["code"], json_data["message"])


def _visitor_id_hash():
    # 收集系统特征信息
    system_info = {
        'platform': platform.platform(),
        'machine': platform.machine(),
        'processor': platform.processor(),
        'python_version': platform.python_version(),
        'mac_address': ':'.join(['{:02x}'.format((uuid.getnode() >> ele) & 0xff) for ele in range(0, 8 * 6, 8)][::-1])
    }

    # 将系统信息转换为字符串
    fingerprint_string = '|'.join([f"{k}:{v}" for k, v in sorted(system_info.items())])

    # 生成 SHA-256 哈希
    hash_object = hashlib.sha256(fingerprint_string.encode())
    fingerprint_hash = hash_object.hexdigest()

    return fingerprint_hash


def old_fp_visitor_id():
    """
    旧的（算是错误的）生成设备指纹 ID 的方法，保留以备不时之需
    正确方法是取 32 位作为 ID，但之前只取了 16 位；现在改为默认取 32 位。
    """
    return _visitor_id_hash()[:16]


def generate_fp_visitor_id():
    """
    生成类似 FingerprintJS 的设备指纹ID
    通过收集系统信息生成一个相对稳定机器标识符，用于新的登录系统参数
    代码仅使用获得的系统信息生成一个 SHA-256 哈希值，然后传输哈希值作为标识符，不会存储或直接传输系统信息。
    """
    return _visitor_id_hash()[:32]


def generate_random_visitor_id():
    """
    生成一个完全随机的 visitorId，长度为 32 位十六进制字符串。
    适用于不需要稳定设备指纹的场景，每次调用都会生成一个新的 ID。
    """
    return uuid.uuid4().hex


def generate_user_agent() -> str:
    """
    根据当前的操作系统，随机生成一个该系统上浏览器的 UA
    """
    os_name = platform.system()
    if os_name == 'Darwin':
        os_name = "Mac OS X"

    return _user_agents(os_name).random
