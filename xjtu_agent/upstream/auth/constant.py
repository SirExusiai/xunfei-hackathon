# Adapted from XJTUToolBox, 2026-12-11. See THIRD_PARTY.md (GPL-3.0).
# 一些西安交通大学常用网页的登录地址
# 直接使用 requests 对这些地址发起 get 请求即可跳转到统一身份认证登录页面。
# 这些网址可以用在 NewLogin 类构造函数的那个 "url" 参数中。

# 新教务系统的登录地址
JWXT_LOGIN_URL = "https://jwxt.xjtu.edu.cn/jwapp/sys/homeapp/index.do"
# webvpn 登录地址
WEBVPN_LOGIN_URL = "https://webvpn.xjtu.edu.cn/login?cas_login=true"
# 思源学堂（新版）登录地址
LMS_LOGIN_URL = "https://lms.xjtu.edu.cn"
# 本科生考勤系统登录地址
# 新版考勤系统（电子考勤管理平台）只提供统一认证入口，普通访问与 WebVPN 访问使用同一个地址，
# 两者仅在是否通过 webvpn.xjtu.edu.cn 转发上有区别。
ATTENDANCE_URL = "https://bk-kq.xjtu.edu.cn/sa/auth/cas/login/student-pc"
ATTENDANCE_WEBVPN_URL = "https://bk-kq.xjtu.edu.cn/sa/auth/cas/login/student-pc"
# 研究生考勤登录地址
POSTGRADUATE_ATTENDANCE_URL = "https://yjs-kq.xjtu.edu.cn/sa/auth/cas/login/student-pc"
POSTGRADUATE_ATTENDANCE_WEBVPN_URL = "https://yjs-kq.xjtu.edu.cn/sa/auth/cas/login/student-pc"


GMIS_LOGIN_URL = "https://org.xjtu.edu.cn/openplatform/oauth/authorize?appId=1036&state=abcd1234&redirectUri=http://gmis.xjtu.edu.cn/pyxx/sso/login&responseType=code&scope=user_info"

# 校园卡
CAMPUS_CARD_LOGIN_URL = (
    "https://ncard.xjtu.edu.cn/berserker-base/redirect?type=login&loginFrom=h5&synAccessSource=h5"
)

# 一卡通 / 图书馆座位等 H5 接口会校验 UA，桌面 Chrome 会被直接拒绝。
MOBILE_BROWSER_UA = (
    "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"
)

# 体测
FITNESS_LOGIN_URL = (
    "https://tyxylp.xjtu.edu.cn/bdlp_h5_fitness_test/public/index.php/index/login/xjtuLogin"
)
# 图书馆座位
LIBRARY_LOGIN_URL = "http://rg.lib.xjtu.edu.cn:8086/seat/"
