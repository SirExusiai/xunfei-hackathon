# Adapted from XJTUToolBox, 2026-12-12. See THIRD_PARTY.md (GPL-3.0).
from Crypto.Cipher import AES
from binascii import hexlify

key_ = b'wrdvpnisthebest!'
iv_ = b'wrdvpnisthebest!'
institution = 'webvpn.xjtu.edu.cn'  # Change the hostname here like 'webvpn.xxx.edu.cn'


def getCiphertext(plaintext, key=key_, cfb_iv=iv_, size=128):
    """From plaintext hostname to ciphertext"""
    message = plaintext.encode('utf-8')

    cfb_cipher_encrypt = AES.new(key, AES.MODE_CFB, cfb_iv, segment_size=size)  # Must include segment_size
    mid = cfb_cipher_encrypt.encrypt(message)

    return hexlify(mid).decode()


def getVPNUrl(url):
    """将常规的 url 加密为 webvpn 使用的 url"""
    # 这里必须指定最多分割一次，防止 url 中包含多个 ://（比如西交登录系统的 returnUrl 里头就有 http:// 这种
    parts = url.split('://', maxsplit=1)
    pro = parts[0]
    add = parts[1]

    hosts = add.split('/')
    domain = hosts[0].split(':')[0]
    port = '-' + hosts[0].split(':')[1] if ":" in hosts[0] else ''
    cph = getCiphertext(domain)
    fold = '/'.join(hosts[1:])

    key = hexlify(iv_).decode('utf-8')

    return 'https://' + institution + '/' + pro + port + '/' + key + cph + '/' + fold
