# Adapted from XJTUToolBox, 2026-12-11. See THIRD_PARTY.md (GPL-3.0).
def parse_weeks_string(weeks_str: str) -> list[int]:
    """
    解析研究生课表中的周数字符串，支持如下形式：
    - "第1-4，6-16周"
    - "第1-12周"
    - 逗号（, 或 ，）/分号/顿号/空白分隔的多个片段，单个数字或区间，均可解析
    :param weeks_str: 原始周数字符串
    :return: 升序且去重后的周数列表
    """
    if not weeks_str:
        return []
    s = str(weeks_str).strip()
    # 去掉固定的前后缀
    s = s.replace('第', '').replace('周', '')
    # 统一分隔符为逗号
    for sep in ('，', '、', ';', '；', ' '):
        s = s.replace(sep, ',')
    parts = [p for p in s.split(',') if p]
    weeks = set()
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if '-' in p:
            try:
                start_str, end_str = p.split('-', 1)
                start = int(start_str)
                end = int(end_str)
                if start > end:
                    start, end = end, start
                weeks.update(range(start, end + 1))
            except ValueError:
                # 非法片段，忽略
                continue
        else:
            try:
                weeks.add(int(p))
            except ValueError:
                continue
    return sorted(weeks)
