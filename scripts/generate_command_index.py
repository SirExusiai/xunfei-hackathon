"""开发时用 python -m scripts.generate_command_index 更新随 Skill 分发的命令索引。"""

from pathlib import Path

from xjtu_agent.cli import build_parser
from xjtu_agent.command_schema import describe

DESTINATION = Path(__file__).resolve().parents[1] / "skills/xjtu-campus/references/index.md"


def commands(node):
    if "commands" not in node:
        yield node
    else:
        for child in node["commands"]:
            yield from commands(child)


def parameter(item):
    name = item["name"]
    if item["positional"]:
        text = f"<{name}>"
    elif item["type"] == "boolean":
        text = name
    else:
        choices = item["choices"]
        value = "|".join(map(str, choices)) if choices else item.get("format", "整数" if item["type"] == "integer" else "值")
        text = f"{name} <{value}>"
    if item["repeatable"]:
        text += "…"
    return text if item["required"] else f"[{text}]"


def render():
    parser = build_parser()
    root = describe(parser, [])
    lines = [
        "# 离线命令索引",
        "",
        f"对应 XJTU Agent CLI `{root['cli_version']}`。已知命令直接执行，无需先运行 schema。",
        "以下用法省略了全局选项。方括号为可选参数，尖括号为占位符，竖线分隔可选值，省略号表示可重复。",
        "条件必填、互斥选项和办理前的确认步骤见[命令参考](commands.md)与 [SKILL.md](../SKILL.md)。",
        "组合查询先检查失败项。课表、考勤或图书馆直连失败时，按[补查步骤](commands.md#按失败项补查)尝试 WebVPN，缺登录时主动询问是否方便扫码。",
        "",
        "全局选项 `" + " ".join(map(parameter, root["global_options"])) + "`。另可按用户要求运行 `xjtu --version` 或 `xjtu --help`。",
    ]
    groups = {}
    for entry in commands(root):
        path = entry["path"]
        heading = path[0] if len(path) > 1 else "顶层命令"
        detail = describe(parser, path)
        call = " ".join(["xjtu", *path, *map(parameter, detail["parameters"])])
        groups.setdefault(heading, []).append(f"- `{call}`　{entry['description']}")
    for heading, entries in groups.items():
        lines += ["", f"## {heading}", "", *entries]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    DESTINATION.write_text(render(), encoding="utf-8", newline="\n")
